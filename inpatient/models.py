import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

OPEN_STATES = ('requested', 'awaiting_bed', 'admitted', 'discharge_requested', 'discharge_approved')
CARE_STATES = ('admitted', 'discharge_requested', 'discharge_approved')
USER = settings.AUTH_USER_MODEL


class Ward(models.Model):
    name = models.CharField(max_length=100, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def clean(self):
        if self.pk and not self.is_active and BedStay.objects.filter(bed__ward=self, ended_at__isnull=True).exists():
            raise ValidationError('An occupied ward cannot be deactivated.')

    def __str__(self):
        return self.name


class Bed(models.Model):
    class State(models.TextChoices):
        AVAILABLE = 'available', 'Available'
        CLEANING = 'cleaning', 'Cleaning'
        BLOCKED = 'blocked', 'Blocked'
    ward = models.ForeignKey(Ward, on_delete=models.PROTECT, related_name='beds')
    name = models.CharField(max_length=40)
    state = models.CharField(max_length=15, choices=State.choices, default=State.AVAILABLE)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['ward__name', 'name']
        constraints = [models.UniqueConstraint(fields=['ward', 'name'], name='ip_unique_bed_name')]

    def clean(self):
        if self.pk and self.stays.filter(ended_at__isnull=True).exists():
            old = Bed.objects.get(pk=self.pk)
            if not self.is_active or self.state != 'available' or self.ward_id != old.ward_id:
                raise ValidationError('An occupied bed cannot be blocked, deactivated, or moved.')

    def __str__(self):
        return f'{self.ward} · {self.name}'


class Admission(models.Model):
    class Status(models.TextChoices):
        REQUESTED = 'requested', 'Awaiting doctor approval'
        AWAITING_BED = 'awaiting_bed', 'Awaiting bed'
        ADMITTED = 'admitted', 'Admitted'
        DISCHARGE_REQUESTED = 'discharge_requested', 'Discharge requested'
        DISCHARGE_APPROVED = 'discharge_approved', 'Discharge ready'
        DISCHARGED = 'discharged', 'Discharged'
        REJECTED = 'rejected', 'Rejected'
        CANCELLED = 'cancelled', 'Cancelled'
    patient = models.ForeignKey('patients.Patient', on_delete=models.PROTECT, related_name='admissions')
    doctor = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='inpatient_admissions')
    source_consultation = models.ForeignKey('patients.ConsultationSession', null=True, blank=True, on_delete=models.PROTECT, related_name='admission_referrals')
    requested_ward = models.ForeignKey(Ward, null=True, blank=True, on_delete=models.PROTECT)
    reason = models.TextField()
    attendant_name = models.CharField(max_length=150, blank=True)
    attendant_phone = models.CharField(max_length=30, blank=True)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.REQUESTED, db_index=True)
    created_by = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    admitted_at = models.DateTimeField(null=True, blank=True)
    discharged_at = models.DateTimeField(null=True, blank=True)
    request_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    discharge_summary = models.TextField(blank=True)
    discharge_advice = models.TextField(blank=True)
    follow_up = models.TextField(blank=True)
    discharge_approved_at = models.DateTimeField(null=True, blank=True)
    discharge_approved_by = models.ForeignKey(USER, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    departure_notes = models.TextField(blank=True)
    departure_checklist = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['patient'], condition=Q(status__in=OPEN_STATES), name='ip_one_open_stay_per_patient')]

    @property
    def number(self):
        return f'IP-{self.pk:06d}' if self.pk else 'New admission'

    @property
    def current_bed(self):
        stay = next((s for s in self.bed_stays.all() if s.ended_at is None), None)
        return stay.bed if stay else None

    @property
    def stay_days(self):
        return max(0, ((self.discharged_at or timezone.now()) - self.admitted_at).days) if self.admitted_at else None

    @property
    def can_record_care(self):
        return self.status in CARE_STATES

    def __str__(self):
        return f'{self.number} · {self.patient}'


class BedStay(models.Model):
    admission = models.ForeignKey(Admission, on_delete=models.PROTECT, related_name='bed_stays')
    bed = models.ForeignKey(Bed, on_delete=models.PROTECT, related_name='stays')
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    reason = models.CharField(max_length=255)
    actor = models.ForeignKey(USER, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-started_at']
        constraints = [
            models.UniqueConstraint(fields=['bed'], condition=Q(ended_at__isnull=True), name='ip_one_occupant_per_bed'),
            models.UniqueConstraint(fields=['admission'], condition=Q(ended_at__isnull=True), name='ip_one_bed_per_stay'),
        ]


class Observation(models.Model):
    admission = models.ForeignKey(Admission, on_delete=models.PROTECT, related_name='observations')
    observed_at = models.DateTimeField(default=timezone.now)
    recorded_at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(USER, on_delete=models.PROTECT)
    temperature = models.DecimalField('Temperature (°C)', max_digits=5, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0), MaxValueValidator(60)])
    pulse = models.PositiveIntegerField('Pulse (/min)', null=True, blank=True, validators=[MaxValueValidator(400)])
    respiratory_rate = models.PositiveIntegerField('Respiratory rate (/min)', null=True, blank=True, validators=[MaxValueValidator(150)])
    bp_systolic = models.PositiveIntegerField('Systolic BP (mmHg)', null=True, blank=True, validators=[MaxValueValidator(400)])
    bp_diastolic = models.PositiveIntegerField('Diastolic BP (mmHg)', null=True, blank=True, validators=[MaxValueValidator(300)])
    spo2 = models.PositiveIntegerField('SpO₂ (%)', null=True, blank=True, validators=[MaxValueValidator(100)])
    glucose = models.PositiveIntegerField('Blood glucose (mg/dL)', null=True, blank=True, validators=[MaxValueValidator(2000)])
    pain_score = models.PositiveSmallIntegerField('Pain score (0–10)', null=True, blank=True, validators=[MaxValueValidator(10)])
    correction_of = models.OneToOneField('self', null=True, blank=True, on_delete=models.PROTECT, related_name='correction')
    correction_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-observed_at', '-pk']

    def clean(self):
        fields = ('temperature', 'pulse', 'respiratory_rate', 'bp_systolic', 'bp_diastolic', 'spo2', 'glucose', 'pain_score')
        if all(getattr(self, f) is None for f in fields):
            raise ValidationError('Record at least one observation.')
        if self.observed_at and self.observed_at > timezone.now():
            raise ValidationError('Observation time cannot be in the future.')
        if (self.bp_systolic is None) != (self.bp_diastolic is None):
            raise ValidationError('Record both blood pressure readings.')
        if self.correction_of_id and not self.correction_reason.strip():
            raise ValidationError('Give a reason for the correction.')


class CareNote(models.Model):
    admission = models.ForeignKey(Admission, on_delete=models.PROTECT, related_name='notes')
    text = models.TextField()
    actor = models.ForeignKey(USER, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    correction_of = models.OneToOneField('self', null=True, blank=True, on_delete=models.PROTECT, related_name='correction')
    correction_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-created_at']


class Handover(models.Model):
    admission = models.ForeignKey(Admission, on_delete=models.PROTECT, related_name='handovers')
    author = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='+')
    recipient = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='+')
    summary = models.TextField()
    next_actions = models.TextField()
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']


class AuditEvent(models.Model):
    admission = models.ForeignKey(Admission, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(USER, on_delete=models.PROTECT)
    action = models.CharField(max_length=60)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    request_key = models.UUIDField(unique=True, null=True, blank=True)

    class Meta:
        ordering = ['-created_at', '-pk']

    @property
    def label(self):
        return self.action.replace('_', ' ').capitalize()

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('Audit events cannot be changed.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('Audit events cannot be deleted.')
