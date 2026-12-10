from datetime import date, datetime, timedelta

from django.conf import settings
from django.db import models

from patients.models import Patient


class Appointment(models.Model):
    """A scheduled visit by a patient with a doctor."""

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        COMPLETED = "COMPLETED", "Completed"
        CANCELLED = "CANCELLED", "Cancelled"
        NO_SHOW = "NO_SHOW", "No-show"

    patient = models.ForeignKey(
        Patient, on_delete=models.CASCADE, related_name="appointments"
    )
    # Only active login accounts designated Doctor in Admin can be assigned;
    # see core.models.available_doctor_accounts.
    doctor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="appointments", null=True, blank=True,
        verbose_name="Doctor",
        help_text="Active doctor login account (Admin → Staff assignments → Doctor).",
    )
    date = models.DateField()
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=30)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.SCHEDULED
    )
    reason = models.CharField(
        max_length=255, help_text="Reason for the visit"
    )
    notes = models.TextField(blank=True, help_text="Doctor's notes after the visit")
    token_number = models.PositiveIntegerField(null=True, blank=True, verbose_name="Token")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "start_time"]
        # One doctor cannot be in two rooms at once:
        constraints = [
            models.UniqueConstraint(
                fields=["doctor", "date", "start_time"],
                name="unique_doctor_slot",
            ),
            models.UniqueConstraint(
                fields=["doctor", "date", "token_number"],
                condition=models.Q(
                    doctor__isnull=False, token_number__isnull=False
                ),
                name="unique_doctor_day_token",
            ),
        ]

    def __str__(self):
        return f"{self.patient} → {self.doctor} on {self.date} {self.start_time:%H:%M}"

    @property
    def end_time(self):
        start = datetime.combine(self.date, self.start_time)
        return (start + timedelta(minutes=self.duration_minutes)).time()

    @property
    def is_upcoming(self):
        return self.status == self.Status.SCHEDULED and self.date >= date.today()
