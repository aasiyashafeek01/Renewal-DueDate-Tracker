from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction

from .models import AuditLog, Category, RenewalItem


REQUIRED_COLUMNS = [
    'item_name',
    'category',
    'due_date',
]

OPTIONAL_COLUMNS = [
    'reference_number',
    'issue_date',
    'issuing_authority',
    'description',
    'owner_name',
    'owner_email',
    'renewal_cost',
    'currency',
]

ALL_COLUMNS = REQUIRED_COLUMNS + OPTIONAL_COLUMNS

MAX_IMPORT_ROWS = 1000


def _parse_date(value):
    if value in (None, ''):
        return None

    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    if isinstance(value, str):
        for date_format in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
            try:
                return datetime.strptime(value.strip(), date_format).date()
            except ValueError:
                continue

    raise ValueError('Use YYYY-MM-DD or DD-MM-YYYY for dates.')


def _parse_cost(value):
    if value in (None, ''):
        return None

    try:
        cost = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError('Enter a valid renewal cost.')

    if not cost.is_finite():
        raise ValueError('Enter a valid renewal cost.')

    if cost < 0:
        raise ValueError('Renewal cost cannot be negative.')

    if cost > Decimal('9999999999.99'):
        raise ValueError('Renewal cost exceeds the allowed limit.')

    if cost.as_tuple().exponent < -2:
        raise ValueError('Renewal cost can have at most 2 decimal places.')

    return cost


def validate_excel_file(uploaded_file, organization):
    """
    Read and validate an uploaded Excel workbook.

    Returns:
        valid_rows: list of validated item dictionaries
        errors: list of error messages or row-specific error dictionaries
    """
    from openpyxl import load_workbook

    valid_rows = []
    errors = []

    try:
        workbook = load_workbook(
            uploaded_file,
            read_only=True,
            data_only=True,
        )
    except Exception:
        return [], ['The uploaded file is not a valid Excel workbook.']

    try:
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)

        header_row = next(rows, None)

        if not header_row:
            return [], ['The Excel sheet is empty.']

        # Ignore blank header cells while preserving their column positions.
        column_indexes = {}

        for index, value in enumerate(header_row):
            if value is None or not str(value).strip():
                continue

            header = str(value).strip().lower()

            if header in column_indexes:
                return [], [f'Duplicate column name found: {header}.']

            column_indexes[header] = index

        missing_columns = [
            column for column in REQUIRED_COLUMNS
            if column not in column_indexes
        ]

        if missing_columns:
            return [], [
                'Missing required columns: '
                + ', '.join(missing_columns)
            ]

        # Only categories belonging to this organization are accepted.
        categories = {
            category.name.strip().casefold(): category
            for category in Category.objects.filter(
                organization=organization,
                is_active=True,
            )
        }

        imported_row_count = 0

        for row_number, row in enumerate(rows, start=2):
            if not row or all(value is None for value in row):
                continue

            imported_row_count += 1

            if imported_row_count > MAX_IMPORT_ROWS:
                return [], [
                    f'Excel file cannot contain more than '
                    f'{MAX_IMPORT_ROWS} item rows.'
                ]

            data = {
                column: (
                    row[index]
                    if index < len(row)
                    else None
                )
                for column, index in column_indexes.items()
                if column in ALL_COLUMNS
            }

            row_errors = []

            item_name = str(data.get('item_name') or '').strip()
            category_name = str(data.get('category') or '').strip()

            if not item_name:
                row_errors.append('Item name is required.')
            elif len(item_name) > 200:
                row_errors.append('Item name cannot exceed 200 characters.')

            category = categories.get(category_name.casefold())

            if not category:
                row_errors.append(
                    f'Category "{category_name}" does not exist '
                    'or is inactive in this organization.'
                )

            try:
                due_date = _parse_date(data.get('due_date'))
                if due_date is None:
                    row_errors.append('Due date is required.')
            except ValueError as exc:
                due_date = None
                row_errors.append(str(exc))

            try:
                issue_date = _parse_date(data.get('issue_date'))
            except ValueError as exc:
                issue_date = None
                row_errors.append(f'Issue date: {exc}')

            if issue_date and due_date and issue_date > due_date:
                row_errors.append(
                    'Issue date cannot be later than the due date.'
                )

            try:
                renewal_cost = _parse_cost(data.get('renewal_cost'))
            except ValueError as exc:
                renewal_cost = None
                row_errors.append(str(exc))

            owner_email = str(
                data.get('owner_email') or ''
            ).strip().lower()

            if owner_email:
                try:
                    validate_email(owner_email)
                except ValidationError:
                    row_errors.append('Enter a valid owner email address.')

            text_fields = {
                'reference_number': 100,
                'issuing_authority': 200,
                'owner_name': 150,
            }

            for field, max_length in text_fields.items():
                value = str(data.get(field) or '').strip()

                if len(value) > max_length:
                    row_errors.append(
                        f'{field.replace("_", " ").title()} '
                        f'cannot exceed {max_length} characters.'
                    )

            currency = str(
                data.get('currency') or 'INR'
            ).strip().upper()

            if (
                len(currency) != 3
                or not currency.isascii()
                or not currency.isalpha()
            ):
                row_errors.append(
                    'Currency must contain exactly 3 alphabetic characters.'
                )

            if row_errors:
                errors.append({
                    'row': row_number,
                    'messages': row_errors,
                })
                continue

            valid_rows.append({
                'item_name': item_name,
                'category_id': category.id,
                'reference_number': str(
                    data.get('reference_number') or ''
                ).strip(),
                'issue_date': issue_date,
                'due_date': due_date,
                'issuing_authority': str(
                    data.get('issuing_authority') or ''
                ).strip(),
                'description': str(
                    data.get('description') or ''
                ).strip(),
                'owner_name': str(
                    data.get('owner_name') or ''
                ).strip(),
                'owner_email': owner_email,
                'renewal_cost': renewal_cost,
                'currency': currency,
            })

    finally:
        workbook.close()

    return valid_rows, errors


@transaction.atomic
def import_renewal_items(valid_rows, organization, user):
    """
    Create validated renewal items and their audit logs.
    """
    imported_count = 0

    for row in valid_rows:
        category = Category.objects.get(
            pk=row['category_id'],
            organization=organization,
            is_active=True,
        )

        item = RenewalItem(
            organization=organization,
            category=category,
            created_by=user,
            **{
                key: value
                for key, value in row.items()
                if key != 'category_id'
            },
        )

        item.full_clean()
        item.save()

        AuditLog.record(
            organization=organization,
            user=user,
            action='create',
            model_name='RenewalItem',
            record_id=item.id,
            new_values=item.to_snapshot_dict(),
            description=f'Imported renewal item: {item.item_name}',
        )

        imported_count += 1

    return imported_count