from django.db import migrations
from django.utils import timezone


def restore_renewed_statuses(apps, schema_editor):
    RenewalItem = apps.get_model('tracker', 'RenewalItem')
    RenewalHistory = apps.get_model('tracker', 'RenewalHistory')

    db_alias = schema_editor.connection.alias
    today = timezone.localdate()

    renewed_items = RenewalItem.objects.using(db_alias).filter(
        status='renewed'
    )

    for item in renewed_items.iterator():
        history = (
            RenewalHistory.objects.using(db_alias)
            .filter(original_item_id=item.pk, action='renew')
            .order_by('-renewed_at')
            .first()
        )

        if history and history.previous_status in ('active', 'expired'):
            restored_status = history.previous_status
        else:
            restored_status = (
                'expired' if item.due_date < today else 'active'
            )

        RenewalItem.objects.using(db_alias).filter(pk=item.pk).update(
            status=restored_status
        )


class Migration(migrations.Migration):
    dependencies = [
        ('tracker', '0004_renewalitem_owner'),
    ]

    operations = [
        migrations.RunPython(
            restore_renewed_statuses,
            migrations.RunPython.noop,
        ),
    ]