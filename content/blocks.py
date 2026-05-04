import copy
import uuid
from itertools import chain

from django.conf import settings
from django.core.exceptions import ValidationError


class BlockMigrationRegistry:
    def __init__(self):
        self._migrations = {}

    def register(self, type_key, from_version, to_version, migration):
        key = (type_key, from_version, to_version)
        if key in self._migrations:
            raise ValueError(f"Block migration {key!r} is already registered.")
        self._migrations[key] = migration

    def migrate(self, instance, target_version):
        source_version = instance.get("version")
        key = (instance.get("type"), source_version, target_version)
        try:
            migration = self._migrations[key]
        except KeyError as exc:
            raise ValidationError(
                f"No migration registered for block '{instance.get('type')}' "
                f"from version {source_version} to {target_version}."
            ) from exc
        migrated = copy.deepcopy(instance)
        migrated["value"] = migration(copy.deepcopy(instance.get("value", {})))
        migrated["version"] = target_version
        return migrated


block_migrations = BlockMigrationRegistry()


def validate_blocks(value, field, *, entry=None):
    seen_ids = set()
    return _validate_block_list(
        value,
        field,
        entry=entry,
        depth=1,
        seen_ids=seen_ids,
        path=field.key,
        inherited_max_depth=None,
    )


def _validate_block_list(
    value,
    field,
    *,
    entry,
    depth,
    seen_ids,
    path,
    inherited_max_depth,
):
    from content.models import BlockDefinition

    if not isinstance(value, list):
        raise ValidationError("Expected a list of blocks.")

    configured_depth = field.settings.get(
        "max_depth",
        settings.BLOCKS_MAX_NESTING_DEPTH,
    )
    max_depth = min(configured_depth, settings.BLOCKS_MAX_NESTING_DEPTH)
    if inherited_max_depth is not None:
        max_depth = min(max_depth, inherited_max_depth)
    if depth > max_depth:
        raise ValidationError(
            f"Block nesting exceeds the maximum depth of {max_depth}."
        )

    max_blocks = field.settings.get("max_blocks", settings.BLOCKS_MAX_ITEMS)
    if len(value) > max_blocks:
        raise ValidationError(f"At most {max_blocks} blocks are allowed.")

    allowed = set(field.settings.get("allowed_blocks", []))
    organization = _field_organization(field)
    normalized = []
    for index, instance in enumerate(value):
        instance_path = f"{path}[{index}]"
        if not isinstance(instance, dict):
            raise ValidationError(f"{instance_path} must be an object.")

        missing = {"id", "type", "version", "value"} - instance.keys()
        if missing:
            raise ValidationError(
                f"{instance_path} is missing: {', '.join(sorted(missing))}."
            )
        try:
            uuid.UUID(str(instance["id"]))
        except (TypeError, ValueError, AttributeError) as exc:
            raise ValidationError(
                f"{instance_path}.id must be a UUID."
            ) from exc
        instance_id = str(instance["id"])
        if len(seen_ids) >= settings.BLOCKS_MAX_TOTAL_ITEMS:
            raise ValidationError(
                f"Block payload exceeds {settings.BLOCKS_MAX_TOTAL_ITEMS} total items."
            )
        if instance_id in seen_ids:
            raise ValidationError(
                f"{instance_path}.id is duplicated; block cycles are not allowed."
            )
        seen_ids.add(instance_id)

        type_key = instance["type"]
        version = instance["version"]
        if allowed and type_key not in allowed:
            raise ValidationError(
                f"Block type '{type_key}' is not allowed at {instance_path}."
            )
        try:
            definition = BlockDefinition.objects.prefetch_related("fields").get(
                organization=organization,
                key=type_key,
                version=version,
            )
        except BlockDefinition.DoesNotExist as exc:
            raise ValidationError(
                f"Unsupported block '{type_key}' version {version} at "
                f"{instance_path}; define it or migrate the block."
            ) from exc

        block_value = _validate_block_value(
            definition,
            instance["value"],
            entry=entry,
            depth=depth,
            seen_ids=seen_ids,
            path=f"{instance_path}.value",
            max_depth=max_depth,
        )
        normalized.append(
            {
                "id": instance_id,
                "type": type_key,
                "version": version,
                "value": block_value,
            }
        )
    return normalized


def _validate_block_value(
    definition,
    value,
    *,
    entry,
    depth,
    seen_ids,
    path,
    max_depth,
):
    from content.validation import validate_value

    if not isinstance(value, dict):
        raise ValidationError(f"{path} must be an object.")

    fields = list(definition.fields.filter(is_deleted=False).order_by("order", "id"))
    fields_by_key = {field.key: field for field in fields}
    unknown = value.keys() - fields_by_key.keys()
    if unknown:
        raise ValidationError(
            f"{path} has unknown fields: {', '.join(sorted(unknown))}."
        )

    normalized = dict(value)
    for block_field in fields:
        field_path = f"{path}.{block_field.key}"
        if block_field.key not in normalized and block_field.has_default:
            normalized[block_field.key] = copy.deepcopy(block_field.default_value)
        if block_field.key not in normalized or normalized[block_field.key] is None:
            if block_field.required:
                raise ValidationError(f"{field_path} is required.")
            continue
        try:
            if block_field.field_type == "blocks":
                normalized[block_field.key] = _validate_block_list(
                    normalized[block_field.key],
                    block_field,
                    entry=entry,
                    depth=depth + 1,
                    seen_ids=seen_ids,
                    path=field_path,
                    inherited_max_depth=max_depth,
                )
            else:
                normalized[block_field.key] = validate_value(
                    block_field,
                    normalized[block_field.key],
                    entry=entry,
                )
        except ValidationError as exc:
            raise ValidationError(f"{field_path}: {'; '.join(exc.messages)}") from exc
    return normalized


def validate_allowed_block_keys(field):
    if field.field_type != "blocks":
        return
    allowed = set(field.settings.get("allowed_blocks", []))
    if not allowed:
        return

    from content.models import BlockDefinition

    organization = _field_organization(field)
    existing = set(
        BlockDefinition.objects.filter(
            organization=organization,
            key__in=allowed,
        ).values_list("key", flat=True)
    )
    missing = allowed - existing
    if missing:
        raise ValidationError(
            f"Unknown allowed block types: {', '.join(sorted(missing))}."
        )


def validate_block_field_schema(field):
    if field.field_type != "blocks" or not field.block_definition_id:
        return
    allowed = set(field.settings.get("allowed_blocks", []))
    if not allowed:
        return

    from content.models import BlockField

    root = field.block_definition.key
    graph = {}
    queryset = BlockField.objects.filter(
        block_definition__organization=field.block_definition.organization,
        field_type="blocks",
    ).select_related("block_definition")
    if field.pk:
        queryset = queryset.exclude(pk=field.pk)
    for existing in queryset:
        graph.setdefault(existing.block_definition.key, set()).update(
            existing.settings.get("allowed_blocks", [])
        )
    graph.setdefault(root, set()).update(allowed)

    def visit(node, active, visited):
        if node in active:
            raise ValidationError(
                "Allowed block rules create a schema cycle involving "
                f"'{node}'."
            )
        if node in visited:
            return
        active.add(node)
        for child in graph.get(node, set()):
            visit(child, active, visited)
        active.remove(node)
        visited.add(node)

    visit(root, set(), set())


def block_definition_is_used(definition):
    from content.models import ContentEntry, ContentRevision

    current_values = ContentEntry.objects.filter(
        organization=definition.organization
    ).values_list("data", flat=True)
    revision_values = ContentRevision.objects.filter(
        entry__organization=definition.organization
    ).values_list("data", flat=True)
    return any(
        _contains_block(data, definition.key, definition.version)
        for data in chain(current_values, revision_values)
    )


def _contains_block(value, type_key, version):
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                if item.get("type") == type_key and item.get("version") == version:
                    return True
                if _contains_block(item.get("value"), type_key, version):
                    return True
    if isinstance(value, dict):
        return any(_contains_block(item, type_key, version) for item in value.values())
    return False


def _field_organization(field):
    if hasattr(field, "content_type"):
        return field.content_type.organization
    return field.block_definition.organization
