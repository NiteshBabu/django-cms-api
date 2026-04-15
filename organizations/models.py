from django.conf import settings
from django.db import models

from common.models import TimestampMixin


class Organization(TimestampMixin, models.Model):
    name = models.CharField(max_length=255)
    slug = models.SlugField(unique=True)

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="owned_organizations",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
