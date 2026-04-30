import json
import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError


@dataclass(frozen=True)
class FieldType:
    key: str
    python_types: tuple[type, ...]
    allow_boolean: bool = False

    def validate(self, value, settings):
        if isinstance(value, bool) and not self.allow_boolean:
            valid = bool in self.python_types
        else:
            valid = isinstance(value, self.python_types)
        if not valid:
            expected = ", ".join(item.__name__ for item in self.python_types)
            raise ValidationError(f"Expected {expected}.", code="invalid_type")


class FieldRegistry:
    def __init__(self):
        self._types = {}

    def register(self, field_type):
        if field_type.key in self._types:
            raise ValueError(f"Field type '{field_type.key}' is already registered.")
        self._types[field_type.key] = field_type
        return field_type

    def get(self, key):
        try:
            return self._types[key]
        except KeyError as exc:
            raise ValidationError(
                f"Unknown field type '{key}'.",
                code="unknown_field_type",
            ) from exc

    def choices(self):
        return [(key, key.replace("_", " ").title()) for key in self._types]


field_registry = FieldRegistry()
field_registry.register(FieldType("text", (str,)))
field_registry.register(FieldType("integer", (int,)))
field_registry.register(FieldType("number", (int, float)))
field_registry.register(FieldType("boolean", (bool,), allow_boolean=True))
field_registry.register(
    FieldType("json", (dict, list, str, int, float, bool, type(None)))
)
field_registry.register(FieldType("relation", (int,)))
field_registry.register(FieldType("media_reference", (int, str)))
field_registry.register(FieldType("blocks", (list,)))

ALLOWED_SETTINGS = {
    "min_length",
    "max_length",
    "min_value",
    "max_value",
    "pattern",
    "choices",
    "unique",
    "validators",
    "allowed_blocks",
    "max_blocks",
    "max_depth",
}


def validate_field_settings(field_type, settings):
    if not isinstance(settings, dict):
        raise ValidationError("Settings must be an object.")

    unknown = set(settings) - ALLOWED_SETTINGS
    if unknown:
        raise ValidationError(f"Unknown settings: {', '.join(sorted(unknown))}.")

    if "min_length" in settings and field_type != "text":
        raise ValidationError("min_length is only valid for text fields.")
    if "max_length" in settings and field_type != "text":
        raise ValidationError("max_length is only valid for text fields.")
    for key in ("min_length", "max_length"):
        if key in settings and (
            not isinstance(settings[key], int)
            or isinstance(settings[key], bool)
            or settings[key] < 0
        ):
            raise ValidationError(f"{key} must be a non-negative integer.")
    if "pattern" in settings:
        if field_type != "text":
            raise ValidationError("pattern is only valid for text fields.")
        try:
            re.compile(settings["pattern"])
        except (TypeError, re.error) as exc:
            raise ValidationError(
                "pattern must be a valid regular expression."
            ) from exc
    if "min_value" in settings and field_type not in {"integer", "number"}:
        raise ValidationError("min_value is only valid for numeric fields.")
    if "max_value" in settings and field_type not in {"integer", "number"}:
        raise ValidationError("max_value is only valid for numeric fields.")
    for key in ("min_value", "max_value"):
        if key in settings and (
            not isinstance(settings[key], (int, float))
            or isinstance(settings[key], bool)
        ):
            raise ValidationError(f"{key} must be numeric.")
    if "choices" in settings and not isinstance(settings["choices"], list):
        raise ValidationError("choices must be a list.")
    for choice in settings.get("choices", []):
        field_registry.get(field_type).validate(choice, settings)
    if "validators" in settings and not isinstance(settings["validators"], list):
        raise ValidationError("validators must be a list of registered names.")
    if "unique" in settings and not isinstance(settings["unique"], bool):
        raise ValidationError("unique must be a boolean.")

    block_settings = {"allowed_blocks", "max_blocks", "max_depth"}
    if set(settings) & block_settings and field_type != "blocks":
        raise ValidationError("Block settings are only valid for blocks fields.")
    if "allowed_blocks" in settings:
        allowed = settings["allowed_blocks"]
        if not isinstance(allowed, list) or not all(
            isinstance(item, str) and item for item in allowed
        ):
            raise ValidationError("allowed_blocks must be a list of type keys.")
        if len(allowed) != len(set(allowed)):
            raise ValidationError("allowed_blocks cannot contain duplicates.")
    for key in ("max_blocks", "max_depth"):
        if key in settings and (
            not isinstance(settings[key], int)
            or isinstance(settings[key], bool)
            or settings[key] < 1
        ):
            raise ValidationError(f"{key} must be a positive integer.")

    minimum = settings.get("min_length")
    maximum = settings.get("max_length")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValidationError("min_length cannot exceed max_length.")

    minimum = settings.get("min_value")
    maximum = settings.get("max_value")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValidationError("min_value cannot exceed max_value.")

    try:
        json.dumps(settings)
    except (TypeError, ValueError) as exc:
        raise ValidationError("Settings must be JSON serializable.") from exc
