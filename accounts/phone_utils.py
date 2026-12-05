
import phonenumbers
from django.core.exceptions import ValidationError
from phonenumbers import NumberParseException, PhoneNumberFormat


def normalize_mobile_number(value):
    """
    Validate an international mobile number and return it in E.164 format.

    Examples:
        +91 98765 43210 -> +919876543210
        +44 7911 123456 -> +447911123456

    A country code is required. No default country is assumed.
    """

    if value is None:
        return None

    raw_number = str(value).strip()

    if not raw_number:
        return None

    if not raw_number.startswith("+"):
        raise ValidationError(
            "Enter the mobile number with its international country code."
        )

    try:
        parsed_number = phonenumbers.parse(raw_number, None)
    except NumberParseException:
        raise ValidationError(
            "Enter a valid international mobile number."
        )

    if not phonenumbers.is_valid_number(parsed_number):
        raise ValidationError(
            "Enter a valid international mobile number."
        )

    if parsed_number.extension:
        raise ValidationError(
            "Mobile numbers must not contain an extension."
        )

    number_type = phonenumbers.number_type(parsed_number)

    allowed_types = (
        phonenumbers.PhoneNumberType.MOBILE,
        phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE,
    )

    if number_type not in allowed_types:
        raise ValidationError(
            "Enter a mobile number, not a landline number."
        )

    return phonenumbers.format_number(
        parsed_number,
        PhoneNumberFormat.E164,
    )
