def collect_block_schema_context(organization, fields):
    from content.models import BlockDefinition

    block_fields = [field for field in fields if field.field_type == "blocks"]
    if not block_fields:
        return []

    allowed_keys = set()
    allow_all = False
    for field in block_fields:
        configured = field.settings.get("allowed_blocks", [])
        if configured:
            allowed_keys.update(configured)
        else:
            allow_all = True

    definitions = BlockDefinition.objects.filter(
        organization=organization
    ).prefetch_related("fields")
    if not allow_all:
        definitions = definitions.filter(key__in=allowed_keys)

    result = []
    visited = set()
    queue = list(definitions)
    while queue:
        definition = queue.pop(0)
        identity = (definition.key, definition.version)
        if identity in visited:
            continue
        visited.add(identity)
        definition_fields = list(
            definition.fields.filter(is_deleted=False).order_by("order", "id")
        )
        result.append(
            {
                "key": definition.key,
                "name": definition.name,
                "version": definition.version,
                "schema_version": definition.schema_version,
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
                    for field in definition_fields
                ],
            }
        )
        nested_block_fields = [
            field for field in definition_fields if field.field_type == "blocks"
        ]
        nested_keys = {
            key
            for field in nested_block_fields
            for key in field.settings.get("allowed_blocks", [])
        }
        nested_allow_all = any(
            not field.settings.get("allowed_blocks") for field in nested_block_fields
        )
        if nested_allow_all:
            queue.extend(
                BlockDefinition.objects.filter(
                    organization=organization
                ).prefetch_related("fields")
            )
        elif nested_keys:
            queue.extend(
                BlockDefinition.objects.filter(
                    organization=organization,
                    key__in=nested_keys,
                ).prefetch_related("fields")
            )
    return sorted(result, key=lambda item: (item["key"], item["version"]))
