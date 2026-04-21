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

    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="OrganizationMembership",
        related_name="organizations",
    )

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class MembershipRole(models.TextChoices):
    OWNER = "owner", "Owner"
    ADMIN = "admin", "Admin"
    EDITOR = "editor", "Editor"
    VIEWER = "viewer", "Viewer"


class OrganizationMembership(
    TimestampMixin,
    models.Model,
):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="memberships",
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memberships",
    )

    role = models.CharField(
        max_length=20,
        choices=MembershipRole.choices,
        default=MembershipRole.VIEWER,
    )

    class Meta:
        unique_together = (
            "organization",
            "user",
        )
        constraints = [
            models.UniqueConstraint(
                fields=["organization"],
                condition=models.Q(role=MembershipRole.OWNER),
                name="unique_owner_membership_per_org",
            )
        ]

    def __str__(self):
        return f"{self.user} - " f"{self.organization}"
