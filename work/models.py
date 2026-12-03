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
    parent = models.ForeignKey("self", on_delete=models.RESTRICT, null=True, blank=True, related_name="subpages")
    slug = models.SlugField(max_length=180)

    class Meta:
        ordering = ["title", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["company", "slug"], condition=models.Q(company__isnull=False), name="unique_company_sop_slug"),
            models.UniqueConstraint(fields=["owner", "slug"], condition=models.Q(company__isnull=True), name="unique_personal_sop_slug"),
        ]


class TaskTemplate(OwnedRecord):
    sop = models.ForeignKey(SOP, on_delete=models.SET_NULL, null=True, blank=True)
    instructions = models.TextField(blank=True)
    version = models.PositiveIntegerField(default=1)
    kind = models.CharField(max_length=100, blank=True)
    workflow = models.JSONField(default=dict, blank=True)
    task_definitions = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["title", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["company", "kind"], condition=models.Q(company__isnull=False) & ~models.Q(kind=""),
                name="unique_company_template_kind",
            ),
            models.UniqueConstraint(
                fields=["owner", "kind"], condition=models.Q(company__isnull=True) & ~models.Q(kind=""),
                name="unique_personal_template_kind",
            ),
        ]


class Card(OwnedRecord):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        PARKED = "parked", "Parked"
        ARCHIVED = "archived", "Archived"

    class Stage(models.TextChoices):
        PREPARATION = "preparation", "Preparation"
        ANNOUNCED = "announced", "Announced"
        AFTER_EVENT = "after-event", "After event"
        DONE = "done", "Done"

    template = models.ForeignKey(TaskTemplate, on_delete=models.RESTRICT, related_name="cards")
    template_version = models.PositiveIntegerField()
    template_snapshot = models.JSONField(default=dict, blank=True)
    description = models.TextField(blank=True)
    anchor_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    stage = models.CharField(max_length=12, choices=Stage, default=Stage.PREPARATION)
    status = models.CharField(max_length=8, choices=Status, default=Status.ACTIVE)
    version = models.PositiveIntegerField(default=1)
    metadata = models.JSONField(default=dict, blank=True)
    prior_stage = models.CharField(max_length=12, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="completed_cards"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["anchor_date", "pk"]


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
    class Status(models.TextChoices):
        TODO = "todo", "To do"
        WAITING = "waiting", "Waiting"
        DONE = "done", "Done"
        SKIPPED = "skipped", "Skipped"

    template = models.ForeignKey(TaskTemplate, on_delete=models.SET_NULL, null=True, blank=True)
    schedule = models.ForeignKey(Schedule, on_delete=models.SET_NULL, null=True, blank=True)
    card = models.ForeignKey(Card, on_delete=models.CASCADE, null=True, blank=True, related_name="tasks")
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="assigned_tasks"
    )
    instructions = models.TextField(blank=True)
    due_on = models.DateField(null=True, blank=True)
    scheduled_for = models.DateField(null=True, blank=True, editable=False)
    completed = models.BooleanField(default=False)
    status = models.CharField(max_length=7, choices=Status, default=Status.TODO)
    version = models.PositiveIntegerField(default=1)
    position = models.FloatField(default=0)
    definition_ref = models.CharField(max_length=180, blank=True)
    definition_snapshot = models.JSONField(default=dict, blank=True)
    workflow = models.JSONField(default=dict, blank=True)
    depends_on = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="dependents")

    class Meta:
        ordering = ["completed", models.F("due_on").asc(nulls_last=True), "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["schedule", "scheduled_for"], name="unique_schedule_occurrence"),
            models.UniqueConstraint(
                fields=["card", "definition_ref"], condition=~models.Q(definition_ref=""),
                name="unique_card_definition_ref",
            ),
        ]


class TaskAttachment(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="attachments")
    filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=128)
    content = models.BinaryField()
    created_at = models.DateTimeField(auto_now_add=True)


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
