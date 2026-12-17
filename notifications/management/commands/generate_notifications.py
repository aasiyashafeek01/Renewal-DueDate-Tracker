
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from notifications.services import (
    generate_notification_queue,
    generate_immediate_notification_queue,
    process_notification_queue,
)


class Command(BaseCommand):
    help = "Generate and process scheduled renewal notifications."

    def handle(self, *args, **options):
        now = timezone.now()

        try:
            daily = generate_notification_queue(
                frequency="daily",
                now=now,
            )
            weekly = generate_notification_queue(
                frequency="weekly",
                now=now,
            )
            monthly = generate_notification_queue(
                frequency="monthly",
                now=now,
            )
            immediate = generate_immediate_notification_queue(now=now)

            result = process_notification_queue(now=now)

        except Exception as exc:
            raise CommandError(
                f"Notification generation failed: {exc}"
            ) from exc

        self.stdout.write(
            self.style.SUCCESS(
                "Notification workflow completed."
            )
        )

        self.stdout.write(f"Daily queues: {daily}")
        self.stdout.write(f"Weekly queues: {weekly}")
        self.stdout.write(f"Monthly queues: {monthly}")
        self.stdout.write(f"Immediate queues: {immediate}")
        self.stdout.write(f"Delivery results: {result}")
