from django.db import migrations


def backfill_revisions(apps, schema_editor):
    ContentEntry = apps.get_model("content", "ContentEntry")
    ContentRevision = apps.get_model("content", "ContentRevision")
    ContentField = apps.get_model("content", "ContentField")

    for entry in ContentEntry.objects.select_related("content_type").iterator():
        fields = ContentField.objects.filter(
            content_type_id=entry.content_type_id,
            is_deleted=False,
        ).order_by("order", "id")
        schema_context = {
            "content_type_id": entry.content_type_id,
            "content_type_slug": entry.content_type.slug,
            "schema_version": entry.content_type.schema_version,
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
        }
        revision = ContentRevision.objects.create(
            entry_id=entry.id,
            number=1,
            title=entry.title,
            content=entry.content,
            data=entry.data,
            schema_context=schema_context,
            author_id=entry.author_id,
            change_message="Initial revision created during migration",
        )
        entry.current_draft_revision_id = revision.id
        if entry.status == "published":
            entry.published_revision_id = revision.id
        entry.workflow_version = 1
        entry.save(
            update_fields=[
                "current_draft_revision",
                "published_revision",
                "workflow_version",
            ]
        )


def reverse_backfill(apps, schema_editor):
    ContentEntry = apps.get_model("content", "ContentEntry")
    ContentRevision = apps.get_model("content", "ContentRevision")
    ContentEntry.objects.update(
        current_draft_revision=None,
        published_revision=None,
        workflow_version=0,
    )
    ContentRevision.objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [
        ("content", "0008_contententry_scheduled_for_and_more"),
    ]

    operations = [
        migrations.RunPython(backfill_revisions, reverse_backfill),
    ]
