from datetime import datetime, timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from patients.models import ConsultationTimingSettings, Patient


def _busy_ranges(doctor, day, step, exclude_patient=None):
    """Return (start, end) datetimes of slots already allocated to this doctor on the day."""
    allocated = Patient.objects.filter(assigned_doctor=doctor, consultation_date=day, consultation_slot__isnull=False)
    if exclude_patient is not None:
        allocated = allocated.exclude(pk=exclude_patient.pk)
    return [
        (datetime.combine(day, patient.consultation_slot), datetime.combine(day, patient.consultation_slot) + step)
        for patient in allocated
    ]


def free_slots(doctor, day, exclude_patient=None):
    """Open consultation start times for a doctor on a day, earliest first."""
    settings = ConsultationTimingSettings.current()
    step = timedelta(minutes=settings.slot_minutes)
    cursor = datetime.combine(day, settings.day_start)
    close = datetime.combine(day, settings.day_end)
    busy = _busy_ranges(doctor, day, step, exclude_patient=exclude_patient)
    if day == timezone.localdate():
        now = timezone.localtime().replace(tzinfo=None)
        while cursor < now:
            cursor += step

    slots = []
    while cursor + step <= close:
        end = cursor + step
        if not any(cursor < busy_end and busy_start < end for busy_start, busy_end in busy):
            slots.append(cursor.time())
        cursor = end
    return slots


def next_free_slot(doctor, day, exclude_patient=None):
    slots = free_slots(doctor, day, exclude_patient=exclude_patient)
    return slots[0] if slots else None


def set_consultation_timing(patient, doctor, day, slot):
    """Validate and store the consultation slot for a patient's doctor allocation."""
    if day < timezone.localdate():
        raise ValidationError("Choose today or a future date for the consultation.")
    if slot not in free_slots(doctor, day, exclude_patient=patient):
        raise ValidationError(f"{slot:%H:%M} is not available for {doctor.get_full_name() or doctor.username} on {day}.")
    patient.consultation_date = day
    patient.consultation_slot = slot
    return patient
