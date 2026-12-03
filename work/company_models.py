from django.conf import settings
from django.db import models


class Company(models.Model):
    name = models.CharField(max_length=180)

    class Meta:
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class Membership(models.Model):
    class Role(models.TextChoices):
        ADMIN = "admin", "Admin"
        MEMBER = "member", "Member"

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="company_memberships")
    role = models.CharField(max_length=6, choices=Role, default=Role.MEMBER)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["company", "user"], name="unique_company_membership"),
        ]


class Invitation(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    email_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="emailed_company_invitations",
    )
    email_requested_at = models.DateTimeField(null=True, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    accepted_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)


class WorkspaceBoardSettings(models.Model):
    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, null=True, blank=True, related_name="board_settings"
    )
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="personal_board_settings"
    )
    stage_labels = models.JSONField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(company__isnull=False, owner__isnull=True)
                    | models.Q(company__isnull=True, owner__isnull=False)
                ),
                name="board_settings_exactly_one_scope",
            ),
        ]
