from django.db.models.signals import post_save
from django.dispatch import receiver

from organizations.models import Organization
from organizations.services import ensure_single_owner_membership


@receiver(post_save, sender=Organization)
def maintain_owner_membership(sender, instance, **kwargs):
    ensure_single_owner_membership(instance)
