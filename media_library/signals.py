from django.db import transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver

from .models import Media, MediaVariant


def _delete_stored_file(field_file):
    if not field_file or not field_file.name:
        return
    storage = field_file.storage
    name = field_file.name
    transaction.on_commit(lambda: storage.delete(name))


@receiver(post_delete, sender=Media)
def delete_media_file(sender, instance, **kwargs):
    _delete_stored_file(instance.file)


@receiver(post_delete, sender=MediaVariant)
def delete_variant_file(sender, instance, **kwargs):
    _delete_stored_file(instance.file)
