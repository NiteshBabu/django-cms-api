from django.contrib.auth import get_user_model
from django.test import TestCase

from content.models import ContentEntry, ContentType
from organizations.models import Organization


class SoftDeleteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="soft-delete-user")
        cls.organization = Organization.objects.create(
            name="Soft Delete Organization",
            slug="soft-delete-organization",
            owner=cls.user,
        )
        cls.content_type = ContentType.objects.create(
            name="Article",
            slug="article",
            organization=cls.organization,
        )

    def create_entry(self, slug):
        return ContentEntry.objects.create(
            title=slug.replace("-", " ").title(),
            slug=slug,
            organization=self.organization,
            content_type=self.content_type,
            author=self.user,
        )

    def test_instance_delete_hides_record_without_removing_it(self):
        entry = self.create_entry("instance-delete")

        deleted_count, deleted_by_model = entry.delete()

        self.assertEqual(deleted_count, 1)
        self.assertEqual(deleted_by_model, {"content.ContentEntry": 1})
        self.assertFalse(ContentEntry.objects.filter(pk=entry.pk).exists())
        self.assertTrue(ContentEntry.all_objects.get(pk=entry.pk).is_deleted)

    def test_queryset_delete_soft_deletes_all_matching_records(self):
        first = self.create_entry("bulk-first")
        second = self.create_entry("bulk-second")
        untouched = self.create_entry("untouched")

        deleted_count, deleted_by_model = ContentEntry.objects.filter(
            pk__in=[first.pk, second.pk]
        ).delete()

        self.assertEqual(deleted_count, 2)
        self.assertEqual(deleted_by_model, {"content.ContentEntry": 2})
        self.assertEqual(
            list(ContentEntry.objects.values_list("pk", flat=True)),
            [untouched.pk],
        )
        self.assertEqual(ContentEntry.all_objects.filter(is_deleted=True).count(), 2)

    def test_queryset_restore_makes_soft_deleted_records_visible(self):
        first = self.create_entry("restore-first")
        second = self.create_entry("restore-second")
        ContentEntry.objects.filter(pk__in=[first.pk, second.pk]).delete()

        restored_count = ContentEntry.all_objects.filter(
            pk__in=[first.pk, second.pk]
        ).restore()

        self.assertEqual(restored_count, 2)
        self.assertEqual(
            ContentEntry.objects.filter(pk__in=[first.pk, second.pk]).count(),
            2,
        )

    def test_instance_restore_makes_record_visible(self):
        entry = self.create_entry("instance-restore")
        entry.delete()

        restored_count = entry.restore()

        self.assertEqual(restored_count, 1)
        self.assertTrue(ContentEntry.objects.filter(pk=entry.pk).exists())

    def test_queryset_permanent_delete_removes_records(self):
        entry = self.create_entry("bulk-permanent-delete")
        entry.delete()

        deleted_count, _ = ContentEntry.all_objects.filter(
            pk=entry.pk
        ).delete_permanently()

        self.assertEqual(deleted_count, 1)
        self.assertFalse(ContentEntry.all_objects.filter(pk=entry.pk).exists())

    def test_instance_permanent_delete_removes_record(self):
        entry = self.create_entry("instance-permanent-delete")

        deleted_count, _ = entry.delete_permanently()

        self.assertEqual(deleted_count, 1)
        self.assertFalse(ContentEntry.all_objects.filter(pk=entry.pk).exists())
