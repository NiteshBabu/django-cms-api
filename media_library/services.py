import hashlib
import io
from pathlib import PurePath

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from django.utils.text import get_valid_filename
from PIL import Image, ImageOps, UnidentifiedImageError

from content.services import log_event

from .models import (
    Media,
    MediaKind,
    MediaMetadata,
    MediaProcessingJob,
    MediaVariant,
    ProcessingStatus,
)

MIME_SIGNATURES = (
    ("image/jpeg", lambda data: data.startswith(b"\xff\xd8\xff")),
    ("image/png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
    ("image/gif", lambda data: data.startswith((b"GIF87a", b"GIF89a"))),
    (
        "image/webp",
        lambda data: len(data) >= 12
        and data.startswith(b"RIFF")
        and data[8:12] == b"WEBP",
    ),
    ("application/pdf", lambda data: data.startswith(b"%PDF-")),
)

EXTENSIONS = {
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
    "image/gif": {".gif"},
    "image/webp": {".webp"},
    "application/pdf": {".pdf"},
}


def _read_upload(upload):
    maximum = settings.MEDIA_MAX_UPLOAD_SIZE
    buffer = io.BytesIO()
    size = 0
    for chunk in upload.chunks():
        size += len(chunk)
        if size > maximum:
            raise ValidationError(
                f"File exceeds the maximum upload size of {maximum} bytes."
            )
        buffer.write(chunk)
    if size == 0:
        raise ValidationError("Empty files are not allowed.")
    return buffer.getvalue()


def _safe_filename(name):
    if not name or "\x00" in name or PurePath(name.replace("\\", "/")).name != name:
        raise ValidationError("Filename must not contain paths or control characters.")
    normalized = get_valid_filename(name)
    if not normalized or len(normalized) > 255:
        raise ValidationError("Filename is invalid or too long.")
    return normalized


def _detect_mime(data):
    for mime_type, matches in MIME_SIGNATURES:
        if matches(data):
            return mime_type
    raise ValidationError("File content is not a supported media type.")


def _validate_content(data, mime_type):
    if mime_type not in settings.MEDIA_ALLOWED_TYPES:
        raise ValidationError(f"Uploads of '{mime_type}' are not allowed.")
    if mime_type.startswith("image/"):
        previous_pixel_limit = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = None
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.width * image.height > settings.MEDIA_MAX_IMAGE_PIXELS:
                    raise ValidationError(
                        "The image exceeds the configured pixel limit."
                    )
                image.verify()
        except (UnidentifiedImageError, OSError) as exc:
            raise ValidationError("The image is corrupt or unsafe.") from exc
        finally:
            Image.MAX_IMAGE_PIXELS = previous_pixel_limit
    elif mime_type == "application/pdf" and b"%%EOF" not in data[-2048:]:
        raise ValidationError("The PDF is incomplete or corrupt.")


def validate_media_upload(upload):
    filename = _safe_filename(upload.name)
    data = _read_upload(upload)
    mime_type = _detect_mime(data)
    extension = PurePath(filename).suffix.lower()
    if extension not in EXTENSIONS[mime_type]:
        raise ValidationError(
            f"Filename extension does not match detected type '{mime_type}'."
        )
    _validate_content(data, mime_type)
    return filename, data, mime_type, hashlib.sha256(data).hexdigest()


@transaction.atomic
def create_media(*, organization, uploaded_by, upload, folder=None, **metadata):
    filename, data, mime_type, checksum = validate_media_upload(upload)
    if folder is not None and folder.organization_id != organization.id:
        raise ValidationError("Media folder must belong to the same organization.")
    if Media.objects.filter(organization=organization, checksum=checksum).exists():
        raise ValidationError("This file has already been uploaded.")

    media = Media(
        organization=organization,
        folder=folder,
        uploaded_by=uploaded_by,
        original_filename=filename,
        mime_type=mime_type,
        kind=(
            MediaKind.IMAGE
            if mime_type.startswith("image/")
            else MediaKind.DOCUMENT
        ),
        size=len(data),
        checksum=checksum,
        title=metadata.get("title", ""),
        alt_text=metadata.get("alt_text", ""),
        caption=metadata.get("caption", ""),
    )
    media.file.save(filename, ContentFile(data), save=False)
    try:
        media.full_clean()
        media.save()
    except Exception:
        default_storage.delete(media.file.name)
        raise
    MediaMetadata.objects.create(media=media)
    MediaProcessingJob.objects.create(media=media)
    log_event(
        actor=uploaded_by,
        organization=organization,
        action="media_uploaded",
        resource_type="media",
        resource_id=media.id,
        metadata={"checksum": checksum, "size": media.size},
    )
    return media


@transaction.atomic
def queue_media_processing(media, *, force=False):
    job, _ = MediaProcessingJob.objects.select_for_update().get_or_create(media=media)
    if force or job.status == MediaProcessingJob.Status.FAILED:
        job.status = MediaProcessingJob.Status.QUEUED
        job.last_error = ""
        job.completed_at = None
        job.save(update_fields=["status", "last_error", "completed_at", "updated_at"])
        Media.objects.filter(pk=media.pk).update(
            status=ProcessingStatus.PENDING,
            processing_error="",
        )
    return job


def process_media_job(job_id):
    with transaction.atomic():
        job = MediaProcessingJob.objects.select_for_update().select_related(
            "media"
        ).get(pk=job_id)
        if (
            job.status == MediaProcessingJob.Status.COMPLETED
            and job.media.status == ProcessingStatus.READY
        ):
            return job.media
        if job.status == MediaProcessingJob.Status.RUNNING:
            return job.media
        job.status = MediaProcessingJob.Status.RUNNING
        job.attempts += 1
        job.started_at = timezone.now()
        job.save(update_fields=["status", "attempts", "started_at", "updated_at"])
        Media.objects.filter(pk=job.media_id).update(status=ProcessingStatus.PROCESSING)

    try:
        _process_media(job.media)
    except Exception as exc:
        with transaction.atomic():
            job = MediaProcessingJob.objects.select_for_update().get(pk=job_id)
            job.status = MediaProcessingJob.Status.FAILED
            job.last_error = str(exc)
            job.save(update_fields=["status", "last_error", "updated_at"])
            Media.objects.filter(pk=job.media_id).update(
                status=ProcessingStatus.FAILED,
                processing_error=str(exc),
            )
        raise

    with transaction.atomic():
        job = MediaProcessingJob.objects.select_for_update().get(pk=job_id)
        job.status = MediaProcessingJob.Status.COMPLETED
        job.last_error = ""
        job.completed_at = timezone.now()
        job.save(
            update_fields=[
                "status",
                "last_error",
                "completed_at",
                "updated_at",
            ]
        )
        Media.objects.filter(pk=job.media_id).update(
            status=ProcessingStatus.READY,
            processing_error="",
        )
    job.media.refresh_from_db()
    return job.media


def _process_media(media):
    if media.kind != MediaKind.IMAGE:
        MediaMetadata.objects.update_or_create(
            media=media,
            defaults={"format": "PDF" if media.mime_type == "application/pdf" else ""},
        )
        return

    with media.file.open("rb") as source:
        data = source.read()
    Image.MAX_IMAGE_PIXELS = settings.MEDIA_MAX_IMAGE_PIXELS
    with Image.open(io.BytesIO(data)) as source_image:
        source_image.load()
        image = ImageOps.exif_transpose(source_image)
        MediaMetadata.objects.update_or_create(
            media=media,
            defaults={
                "width": image.width,
                "height": image.height,
                "format": source_image.format or "",
                "color_mode": image.mode,
                "details": {
                    "animated": bool(
                        getattr(source_image, "is_animated", False)
                    )
                },
            },
        )
        for name, dimensions in settings.MEDIA_IMAGE_VARIANTS.items():
            _create_image_variant(media, image, name, dimensions)


def _create_image_variant(media, source, name, dimensions):
    image = source.copy()
    image.thumbnail(dimensions, Image.Resampling.LANCZOS)
    if image.mode not in {"RGB", "RGBA"}:
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    output = io.BytesIO()
    image.save(output, format="WEBP", quality=82, method=4)
    data = output.getvalue()
    checksum = hashlib.sha256(data).hexdigest()
    existing = MediaVariant.objects.filter(media=media, name=name).first()
    if existing and existing.checksum == checksum:
        return existing
    if existing:
        existing.file.delete(save=False)
        existing.delete_permanently()
    variant = MediaVariant(
        media=media,
        name=name,
        mime_type="image/webp",
        width=image.width,
        height=image.height,
        size=len(data),
        checksum=checksum,
    )
    variant.file.save(f"{name}.webp", ContentFile(data), save=False)
    variant.save()
    return variant
