from django.core.management.base import BaseCommand
from django.utils import timezone

from content.models import ContentEntry
from content.workflow import WorkflowError, publish_scheduled


class Command(BaseCommand):
    help = "Publish content entries whose scheduled time has arrived."

    def handle(self, *args, **options):
        now = timezone.now()
        entry_ids = ContentEntry.objects.filter(
            scheduled_for__isnull=False,
            scheduled_for__lte=now,
        ).values_list("id", flat=True)

        published_count = 0
        for entry_id in entry_ids.iterator():
            try:
                publish_scheduled(entry_id, now=now)
            except (ContentEntry.DoesNotExist, WorkflowError):
                continue
            published_count += 1

        self.stdout.write(
            self.style.SUCCESS(f"Published {published_count} scheduled entries.")
        )
