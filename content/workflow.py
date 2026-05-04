from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from content.models import ContentEntry, ContentRevision, ContentStatus
from content.services import log_event
from content.validation import validate_entry_data


class WorkflowError(Exception):
    pass


class ConcurrencyError(WorkflowError):
    pass


def _check_version(entry, expected_version):
    if expected_version is not None and entry.workflow_version != expected_version:
        raise ConcurrencyError(
            f"Entry changed since version {expected_version}; "
            f"current version is {entry.workflow_version}."
        )


def _schema_context(entry):
    from content.block_schema import collect_block_schema_context

    content_type = entry.content_type
    fields = list(
        content_type.fields.filter(is_deleted=False).order_by("order", "id")
    )
    return {
        "content_type_id": content_type.id,
        "content_type_slug": content_type.slug,
        "schema_version": content_type.schema_version,
        "fields": [
            {
                "key": field.key,
                "label": field.label,
                "type": field.field_type,
                "order": field.order,
                "required": field.required,
                "has_default": field.has_default,
                "default_value": field.default_value,
                "settings": field.settings,
            }
            for field in fields
        ],
        "blocks": collect_block_schema_context(
            content_type.organization,
            fields,
        ),
    }


def _create_revision(
    entry,
    *,
    actor,
    title,
    content,
    data,
    change_message,
    schema_context=None,
):
    latest = entry.revisions.aggregate(number=Max("number"))["number"] or 0
    revision = ContentRevision.objects.create(
        entry=entry,
        number=latest + 1,
        title=title,
        content=content,
        data=data,
        schema_context=schema_context or _schema_context(entry),
        author=actor,
        change_message=change_message,
    )
    from media_library.models import UsageContext
    from media_library.usage import sync_revision_usage

    sync_revision_usage(revision, UsageContext.DRAFT)
    return revision


def _ensure_draft_revision(entry, actor):
    if entry.current_draft_revision_id:
        return entry.current_draft_revision
    revision = _create_revision(
        entry,
        actor=actor,
        title=entry.title,
        content=entry.content,
        data=entry.data,
        change_message="Initial revision",
    )
    entry.current_draft_revision = revision
    return revision


def _audit(entry, actor, action, revision=None, metadata=None):
    details = {"workflow_version": entry.workflow_version}
    if revision is not None:
        details["revision_id"] = revision.id
        details["revision_number"] = revision.number
    details.update(metadata or {})
    log_event(
        actor=actor,
        organization=entry.organization,
        action=action,
        resource_type="content_entry",
        resource_id=entry.id,
        metadata=details,
    )


@transaction.atomic
def create_content_entry(*, actor, change_message="Initial draft", **values):
    entry = ContentEntry.objects.create(author=actor, **values)
    revision = _create_revision(
        entry,
        actor=actor,
        title=entry.title,
        content=entry.content,
        data=entry.data,
        change_message=change_message,
    )
    entry.current_draft_revision = revision
    entry.workflow_version = 1
    entry.save(update_fields=["current_draft_revision", "workflow_version"])
    _audit(entry, actor, "content_draft_created", revision)
    return entry


@transaction.atomic
def update_draft(
    entry_id,
    *,
    actor,
    expected_version=None,
    title=None,
    content=None,
    data=None,
    change_message="",
):
    entry = ContentEntry.objects.select_for_update().select_related(
        "content_type", "organization", "current_draft_revision"
    ).get(pk=entry_id)
    _check_version(entry, expected_version)

    title = entry.title if title is None else title
    content = entry.content if content is None else content
    data = entry.data if data is None else data
    try:
        data = validate_entry_data(entry.content_type, data, entry=entry)
    except ValidationError as exc:
        raise WorkflowError(str(exc)) from exc

    revision = _create_revision(
        entry,
        actor=actor,
        title=title,
        content=content,
        data=data,
        change_message=change_message,
    )
    entry.title = title
    entry.content = content
    entry.data = data
    entry.author = actor
    entry.current_draft_revision = revision
    entry.scheduled_for = None
    entry.workflow_version += 1
    if entry.published_revision_id is None:
        entry.status = ContentStatus.DRAFT
    entry.save()
    _audit(entry, actor, "content_draft_updated", revision)
    return entry, revision


@transaction.atomic
def publish(entry_id, *, actor, expected_version=None):
    entry = ContentEntry.objects.select_for_update().select_related(
        "content_type", "organization", "current_draft_revision"
    ).get(pk=entry_id)
    _check_version(entry, expected_version)
    revision = _ensure_draft_revision(entry, actor)
    if entry.published_revision_id == revision.id:
        raise WorkflowError("The current draft is already published.")

    entry.published_revision = revision
    entry.status = ContentStatus.PUBLISHED
    entry.published_at = timezone.now()
    entry.scheduled_for = None
    entry.workflow_version += 1
    entry.save()
    from media_library.models import UsageContext
    from media_library.usage import sync_revision_usage

    sync_revision_usage(revision, UsageContext.PUBLISHED)
    _audit(entry, actor, "content_published", revision)
    return entry


@transaction.atomic
def unpublish(entry_id, *, actor, expected_version=None):
    entry = ContentEntry.objects.select_for_update().select_related(
        "organization", "content_type"
    ).get(pk=entry_id)
    _check_version(entry, expected_version)
    if entry.published_revision_id is None:
        raise WorkflowError("Content is not published.")

    previous_revision_id = entry.published_revision_id
    entry.published_revision = None
    entry.status = ContentStatus.DRAFT
    entry.published_at = None
    entry.scheduled_for = None
    entry.workflow_version += 1
    entry.save()
    from media_library.models import UsageContext
    from media_library.usage import clear_entry_usage

    clear_entry_usage(entry, UsageContext.PUBLISHED)
    _audit(
        entry,
        actor,
        "content_unpublished",
        metadata={"previous_revision_id": previous_revision_id},
    )
    return entry


@transaction.atomic
def schedule(entry_id, *, actor, publish_at, expected_version=None):
    entry = ContentEntry.objects.select_for_update().select_related(
        "organization", "content_type", "current_draft_revision"
    ).get(pk=entry_id)
    _check_version(entry, expected_version)
    revision = _ensure_draft_revision(entry, actor)
    if publish_at <= timezone.now():
        raise WorkflowError("Scheduled publish time must be in the future.")
    if entry.published_revision_id == revision.id:
        raise WorkflowError("The current draft is already published.")

    entry.scheduled_for = publish_at
    entry.workflow_version += 1
    entry.save()
    _audit(
        entry,
        actor,
        "content_publish_scheduled",
        revision,
        {"scheduled_for": publish_at.isoformat()},
    )
    return entry


@transaction.atomic
def cancel_schedule(entry_id, *, actor, expected_version=None):
    entry = ContentEntry.objects.select_for_update().select_related(
        "organization", "content_type"
    ).get(pk=entry_id)
    _check_version(entry, expected_version)
    if entry.scheduled_for is None:
        raise WorkflowError("Content is not scheduled.")

    previous_time = entry.scheduled_for
    entry.scheduled_for = None
    entry.workflow_version += 1
    entry.save()
    _audit(
        entry,
        actor,
        "content_publish_cancelled",
        metadata={"scheduled_for": previous_time.isoformat()},
    )
    return entry


@transaction.atomic
def publish_scheduled(entry_id, *, now=None):
    entry = ContentEntry.objects.select_for_update().select_related(
        "organization", "content_type", "current_draft_revision"
    ).get(pk=entry_id)
    now = now or timezone.now()
    if entry.scheduled_for is None or entry.scheduled_for > now:
        raise WorkflowError("Content is not due for publishing.")

    revision = _ensure_draft_revision(entry, actor=None)
    entry.published_revision = revision
    entry.status = ContentStatus.PUBLISHED
    entry.published_at = now
    entry.scheduled_for = None
    entry.workflow_version += 1
    entry.save()
    from media_library.models import UsageContext
    from media_library.usage import sync_revision_usage

    sync_revision_usage(revision, UsageContext.PUBLISHED)
    _audit(entry, None, "content_published", revision, {"scheduled": True})
    return entry


@transaction.atomic
def restore_as_draft(
    entry_id,
    revision_id,
    *,
    actor,
    expected_version=None,
    change_message="Restored revision",
):
    entry = ContentEntry.objects.select_for_update().select_related(
        "organization", "content_type"
    ).get(pk=entry_id)
    _check_version(entry, expected_version)
    source = entry.revisions.get(pk=revision_id)
    try:
        restored_data = validate_entry_data(
            entry.content_type,
            source.data,
            entry=entry,
        )
    except ValidationError as exc:
        raise WorkflowError(
            "The selected revision is incompatible with the current schema."
        ) from exc

    revision = _create_revision(
        entry,
        actor=actor,
        title=source.title,
        content=source.content,
        data=restored_data,
        schema_context=source.schema_context,
        change_message=change_message,
    )
    entry.title = revision.title
    entry.content = revision.content
    entry.data = revision.data
    entry.author = actor
    entry.current_draft_revision = revision
    entry.scheduled_for = None
    entry.workflow_version += 1
    if entry.published_revision_id is None:
        entry.status = ContentStatus.DRAFT
    entry.save()
    _audit(
        entry,
        actor,
        "content_revision_restored",
        revision,
        {"source_revision_id": source.id},
    )
    return entry, revision
