from django.conf import settings
from django.db import models
from django.utils import timezone

from .company_models import Company, Invitation, Membership


class OwnedRecord(models.Model):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, null=True, blank=True)
    title = models.CharField(max_length=180)

    class Meta:
        abstract = True

    def __str__(self):
        return self.title


class SOP(OwnedRecord):
    body = models.TextField()

    class Meta:
        ordering = ["title", "pk"]


class TaskTemplate(OwnedRecord):
    sop = models.ForeignKey(SOP, on_delete=models.SET_NULL, null=True, blank=True)
    instructions = models.TextField(blank=True)

    class Meta:
        ordering = ["title", "pk"]


class Schedule(OwnedRecord):
    class Frequency(models.TextChoices):
        DAILY = "daily", "Daily"
        WEEKLY = "weekly", "Weekly"
        MONTHLY = "monthly", "Monthly"

    template = models.ForeignKey(TaskTemplate, on_delete=models.SET_NULL, null=True, blank=True)
    instructions = models.TextField(blank=True)
    frequency = models.CharField(max_length=7, choices=Frequency)
    starts_on = models.DateField(default=timezone.localdate)
    next_due = models.DateField(db_index=True, editable=False)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["next_due", "pk"]


class Task(OwnedRecord):
    template = models.ForeignKey(TaskTemplate, on_delete=models.SET_NULL, null=True, blank=True)
    schedule = models.ForeignKey(Schedule, on_delete=models.SET_NULL, null=True, blank=True)
    instructions = models.TextField(blank=True)
    due_on = models.DateField(null=True, blank=True)
    scheduled_for = models.DateField(null=True, blank=True, editable=False)
    completed = models.BooleanField(default=False)

    class Meta:
        ordering = ["completed", models.F("due_on").asc(nulls_last=True), "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["schedule", "scheduled_for"], name="unique_schedule_occurrence")
        ]


class DeviceAuthorization(models.Model):
    device_digest = models.CharField(max_length=64, unique=True)
    user_code_digest = models.CharField(max_length=64, unique=True)
    device_name = models.CharField(max_length=120, blank=True)
    requested_from = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(db_index=True)
    next_poll_at = models.DateTimeField()
    poll_interval = models.PositiveSmallIntegerField()
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True)
    denied = models.BooleanField(default=False)
    redeemed = models.BooleanField(default=False)


class APIToken(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, unique=True)
    device_name = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()

    class Meta:
        ordering = ["-created_at", "-pk"]
