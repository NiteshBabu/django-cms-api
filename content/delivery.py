import hashlib

from django.conf import settings
from rest_framework.exceptions import ValidationError

DELIVERY_FIELDS = {"id", "title", "slug", "content", "data", "published_at"}
DELIVERY_ORDERING = {
    "published_at": "published_at",
    "-published_at": "-published_at",
    "title": "published_revision__title",
    "-title": "-published_revision__title",
    "slug": "slug",
    "-slug": "-slug",
}


def parse_delivery_options(query_params):
    selected_fields = _parse_csv(query_params.get("fields"))
    if len(selected_fields) > settings.DELIVERY_MAX_SELECTED_FIELDS:
        raise ValidationError(
            {
                "fields": (
                    f"Select at most {settings.DELIVERY_MAX_SELECTED_FIELDS} fields."
                )
            }
        )
    unknown_fields = selected_fields - DELIVERY_FIELDS
    if unknown_fields:
        raise ValidationError(
            {"fields": f"Unknown fields: {', '.join(sorted(unknown_fields))}."}
        )

    expand = _parse_csv(query_params.get("expand"))
    if len(expand) > settings.DELIVERY_MAX_EXPANSIONS:
        raise ValidationError(
            {"expand": f"Expand at most {settings.DELIVERY_MAX_EXPANSIONS} relations."}
        )
    if any("." in item for item in expand):
        raise ValidationError({"expand": "Nested relation expansion is not supported."})

    ordering = query_params.get("ordering", "-published_at")
    if ordering not in DELIVERY_ORDERING:
        raise ValidationError(
            {"ordering": f"Allowed values: {', '.join(DELIVERY_ORDERING)}."}
        )

    return {
        "selected_fields": selected_fields,
        "expand": expand,
        "ordering": DELIVERY_ORDERING[ordering],
    }


def apply_delivery_filters(queryset, query_params):
    if slug := query_params.get("slug"):
        queryset = queryset.filter(slug=slug)
    if content_type := query_params.get("content_type"):
        queryset = queryset.filter(content_type__slug=content_type)
    return queryset


def revision_etag(revision_ids, query_params=None):
    query_parts = []
    if query_params is not None:
        for key in sorted(query_params):
            query_parts.extend(f"{key}={value}" for value in query_params.getlist(key))
    identity = ",".join(str(value) for value in revision_ids)
    digest = hashlib.sha256(f"{identity}|{'&'.join(query_parts)}".encode()).hexdigest()
    return f'"{digest}"'


def _parse_csv(value):
    if not value:
        return set()
    return {item.strip() for item in value.split(",") if item.strip()}
