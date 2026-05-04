from uuid import UUID

from django.core.exceptions import ValidationError

from .models import Media, MediaUsageReference, UsageContext


def field_organization_id(field, entry=None):
    if entry is not None:
        return entry.organization_id
    if hasattr(field, "content_type"):
        return field.content_type.organization_id
    return field.block_definition.organization_id


def resolve_media_reference(value, field, *, entry=None):
    organization_id = field_organization_id(field, entry)
    queryset = Media.objects.filter(organization_id=organization_id)
    try:
        if isinstance(value, int) and not isinstance(value, bool):
            media = queryset.get(pk=value)
        else:
            media = queryset.get(public_id=UUID(str(value)))
    except (Media.DoesNotExist, TypeError, ValueError, AttributeError) as exc:
        raise ValidationError(
            "Media does not exist in this organization.",
            code="invalid_media_reference",
        ) from exc
    return str(media.public_id)


def sync_revision_usage(revision, context):
    if context not in UsageContext.values:
        raise ValueError(f"Unknown media usage context '{context}'.")
    MediaUsageReference.objects.filter(
        entry=revision.entry,
        context=context,
    ).delete()
    references = collect_revision_references(revision)
    media_by_id = {
        str(media.public_id): media
        for media in Media.objects.filter(
            organization=revision.entry.organization,
            public_id__in=[reference[0] for reference in references],
        )
    }
    MediaUsageReference.objects.bulk_create(
        [
            MediaUsageReference(
                media=media_by_id[public_id],
                organization=revision.entry.organization,
                entry=revision.entry,
                revision=revision,
                context=context,
                field_path=path,
            )
            for public_id, path in references
            if public_id in media_by_id
        ],
        ignore_conflicts=True,
    )


def clear_entry_usage(entry, context):
    MediaUsageReference.objects.filter(entry=entry, context=context).delete()


def collect_revision_references(revision):
    schema = revision.schema_context or {}
    block_schemas = {
        (definition["key"], definition["version"]): definition
        for definition in schema.get("blocks", [])
    }
    references = []
    _collect_fields(
        revision.data,
        schema.get("fields", []),
        "data",
        block_schemas,
        references,
    )
    return references


def _collect_fields(data, fields, path, block_schemas, references):
    if not isinstance(data, dict):
        return
    for field in fields:
        key = field["key"]
        if key not in data or data[key] is None:
            continue
        field_path = f"{path}.{key}"
        if field["type"] == "media_reference":
            references.append((str(data[key]), field_path))
        elif field["type"] == "blocks":
            _collect_blocks(data[key], field_path, block_schemas, references)


def _collect_blocks(blocks, path, block_schemas, references):
    if not isinstance(blocks, list):
        return
    for index, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        definition = block_schemas.get((block.get("type"), block.get("version")))
        if definition is None:
            continue
        _collect_fields(
            block.get("value"),
            definition.get("fields", []),
            f"{path}[{index}].value",
            block_schemas,
            references,
        )
