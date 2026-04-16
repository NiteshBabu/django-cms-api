from django.db import models
from django.utils import timezone


class SoftDeleteQuerySet(models.QuerySet):
    def delete(self):
        queryset = self.filter(is_deleted=False)
        deleted_count = queryset.update(
            is_deleted=True,
            updated_at=timezone.now(),
        )
        return deleted_count, {self.model._meta.label: deleted_count}

    def delete_permanently(self):
        return super().delete()

    def restore(self):
        return self.filter(is_deleted=True).update(
            is_deleted=False,
            updated_at=timezone.now(),
        )


class NonDeleteManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    def get_queryset(self):
        return super().get_queryset().filter(is_deleted=False)


class AllObjectsManager(models.Manager.from_queryset(SoftDeleteQuerySet)):
    pass


class TimestampMixin(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class BaseModel(TimestampMixin):
    is_deleted = models.BooleanField(default=False)

    objects = NonDeleteManager()
    all_objects = AllObjectsManager()

    class Meta:
        abstract = True

    def delete(self, using=None, keep_parents=False):
        database = using or self._state.db
        deleted_count, deleted_by_model = (
            type(self)
            .all_objects.using(database)
            .filter(pk=self.pk, is_deleted=False)
            .delete()
        )
        if deleted_count:
            self.is_deleted = True
            self.updated_at = timezone.now()
        return deleted_count, deleted_by_model

    def delete_permanently(self, using=None, keep_parents=False):
        return super().delete(using=using, keep_parents=keep_parents)

    def restore(self, using=None):
        database = using or self._state.db
        restored_count = (
            type(self)
            .all_objects.using(database)
            .filter(pk=self.pk, is_deleted=True)
            .restore()
        )
        if restored_count:
            self.is_deleted = False
            self.updated_at = timezone.now()
        return restored_count
