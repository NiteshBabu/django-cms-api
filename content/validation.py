import re

from django.core.exceptions import ValidationError

from content.fields import field_registry


class ValidatorRegistry:
    def __init__(self):
        self._validators = {}

    def register(self, name, validator):
        if name in self._validators:
            raise ValueError(f"Validator '{name}' is already registered.")
        self._validators[name] = validator

    def get(self, name):
        try:
            return self._validators[name]
        except KeyError as exc:
            raise ValidationError(
                f"Unknown validator '{name}'.",
                code="unknown_validator",
            ) from exc


validator_registry = ValidatorRegistry()


def validate_value(field, value, *, entry=None):
    field_registry.get(field.field_type).validate(value, field.settings)
    if field.field_type == "blocks":
        from content.blocks import validate_blocks

        value = validate_blocks(value, field, entry=entry)
    elif field.field_type == "media_reference":
        from media_library.usage import resolve_media_reference

        value = resolve_media_reference(value, field, entry=entry)
    settings = field.settings

    if "min_length" in settings and len(value) < settings["min_length"]:
        raise ValidationError(
            f"Must contain at least {settings['min_length']} characters.",
            code="min_length",
        )
    if "max_length" in settings and len(value) > settings["max_length"]:
        raise ValidationError(
            f"Must contain at most {settings['max_length']} characters.",
            code="max_length",
        )
    if "min_value" in settings and value < settings["min_value"]:
        raise ValidationError(
            f"Must be at least {settings['min_value']}.",
            code="min_value",
        )
    if "max_value" in settings and value > settings["max_value"]:
        raise ValidationError(
            f"Must be at most {settings['max_value']}.",
            code="max_value",
        )
    if "pattern" in settings and re.fullmatch(settings["pattern"], value) is None:
        raise ValidationError("Does not match the required pattern.", code="pattern")
    if "choices" in settings and value not in settings["choices"]:
        raise ValidationError("Must be one of the configured choices.", code="choice")

    for validator_name in settings.get("validators", []):
        validator_registry.get(validator_name)(value=value, field=field, entry=entry)

    if settings.get("unique"):
        _validate_unique(field, value, entry=entry)
    return value


def _validate_unique(field, value, *, entry=None):
    from content.models import ContentEntry

    queryset = ContentEntry.objects.filter(content_type=field.content_type)
    if entry is not None and entry.pk:
        queryset = queryset.exclude(pk=entry.pk)
    existing_data = queryset.values_list("data", flat=True)
    if any(data.get(field.key) == value for data in existing_data):
        raise ValidationError("Must be unique for this document type.", code="unique")


def validate_entry_data(content_type, data, *, entry=None, apply_defaults=True):
    if not isinstance(data, dict):
        raise ValidationError({"data": ["Must be an object."]})

    fields = list(content_type.fields.filter(is_deleted=False).order_by("order", "id"))
    fields_by_key = {field.key: field for field in fields}
    errors = {}
    normalized = dict(data)

    for key in data.keys() - fields_by_key.keys():
        errors.setdefault(key, []).append("Unknown field.")

    for field in fields:
        if field.key not in normalized and field.has_default and apply_defaults:
            normalized[field.key] = field.default_value

        if field.key not in normalized or normalized[field.key] is None:
            if field.required:
                errors.setdefault(field.key, []).append("This field is required.")
            continue

        try:
            normalized[field.key] = validate_value(
                field,
                normalized[field.key],
                entry=entry,
            )
        except ValidationError as exc:
            errors.setdefault(field.key, []).extend(exc.messages)

    if errors:
        raise ValidationError(errors)
    return normalized
