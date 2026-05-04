from django.core.management.base import BaseCommand

from media_library.models import MediaProcessingJob
from media_library.services import process_media_job


class Command(BaseCommand):
    help = "Process queued media metadata and image-variant jobs."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=25)
        parser.add_argument("--retry-failed", action="store_true")

    def handle(self, *args, **options):
        statuses = [MediaProcessingJob.Status.QUEUED]
        if options["retry_failed"]:
            statuses.append(MediaProcessingJob.Status.FAILED)
        jobs = list(
            MediaProcessingJob.objects.filter(status__in=statuses)
            .order_by("created_at")
            .values_list("id", flat=True)[: options["limit"]]
        )
        completed = 0
        failed = 0
        for job_id in jobs:
            if options["retry_failed"]:
                job = MediaProcessingJob.objects.get(pk=job_id)
                if job.status == MediaProcessingJob.Status.FAILED:
                    job.status = MediaProcessingJob.Status.QUEUED
                    job.save(update_fields=["status", "updated_at"])
            try:
                process_media_job(job_id)
            except Exception as exc:  # noqa: BLE001 - worker must continue
                failed += 1
                self.stderr.write(f"Job {job_id} failed: {exc}")
            else:
                completed += 1
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {len(jobs)} media jobs: "
                f"{completed} completed, {failed} failed."
            )
        )
