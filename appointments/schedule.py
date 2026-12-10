"""Slot and token helpers for doctor appointment schedules.

Tokens follow booking order per doctor per day: the first appointment booked
for a doctor on a date receives token 1, the next token 2, and so on.  The
token is stored on the appointment so later bookings never shift it.
"""

from datetime import datetime, time, timedelta

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from patients.models import ConsultationTimingSettings

from .models import Appointment


INACTIVE_STATUSES = (Appointment.Status.CANCELLED, Appointment.Status.NO_SHOW)


def _slot_minutes():
    settings = ConsultationTimingSettings.current()
    return settings.slot_minutes or 15


def _day_bounds():
    settings = ConsultationTimingSettings.current()
    return settings.day_start, settings.day_end, _slot_minutes()


def slot_times(day):
    """Return every slot start time for ``day`` in configured increments."""
    del day  # The grid is the same for every day; kept for a clear API.
    day_start, day_end, slot_minutes = _day_bounds()
    slots = []
    cursor = datetime.combine(timezone.localdate(), day_start)
    end = datetime.combine(timezone.localdate(), day_end)
    step = timedelta(minutes=slot_minutes)
    while cursor < end:
        slots.append(cursor.time())
        cursor += step
    return slots


def _as_time(value):
    """Normalise a ``datetime.time`` or ``"HH:MM"`` string to a time."""
    if value is None or isinstance(value, time):
        return value
    text = str(value).strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    try:
        return time.fromisoformat(text)
    except ValueError:
        return None


def _appointment_end(appointment, slot_minutes):
    duration = appointment.duration_minutes or slot_minutes
    start = datetime.combine(appointment.date, appointment.start_time)
    return (start + timedelta(minutes=duration)).time()


def _same_day_is_past(day, slot_time):
    today = timezone.localdate()
    if day < today:
        return True
    if day > today:
        return False
    return slot_time < timezone.localtime().time()


def schedule_slots(doctor, day, current_appointment=None, selected_time=None):
    """Build the slot board for ``doctor`` on ``day``.

    Every slot overlapped by an appointment is marked with the appointment
    token/patient.  The first overlapped slot owns the token; later overlapped
    slots are continuations and cannot be selected.
    """
    if doctor is None:
        return []

    slot_minutes = _slot_minutes()
    slots = slot_times(day)
    selected = _as_time(selected_time)

    appointments = list(
        Appointment.objects.filter(doctor=doctor, date=day)
        .exclude(status__in=INACTIVE_STATUSES)
        .select_related("patient")
        .order_by("start_time", "token_number", "pk")
    )

    current_pk = current_appointment.pk if current_appointment else None

    board = []
    seen_appointments = set()
    for slot in slots:
        slot_start = datetime.combine(day, slot)
        slot_end = slot_start + timedelta(minutes=slot_minutes)

        overlapping = []
        for appointment in appointments:
            appt_start = datetime.combine(day, appointment.start_time)
            appt_end = datetime.combine(
                day, _appointment_end(appointment, slot_minutes)
            )
            if appt_start < slot_end and slot_start < appt_end:
                overlapping.append(appointment)

        primary = overlapping[0] if overlapping else None
        # The first slot an appointment overlaps owns its token; any later
        # slot in the same appointment is a continuation.
        is_continuation = bool(
            primary is not None and primary.pk in seen_appointments
        )
        for appointment in overlapping:
            seen_appointments.add(appointment.pk)

        is_current = bool(
            current_pk is not None
            and any(appointment.pk == current_pk for appointment in overlapping)
        )
        has_conflict = len(overlapping) > 1
        is_past = _same_day_is_past(day, slot)

        only_current = bool(
            current_pk is not None
            and overlapping
            and all(appointment.pk == current_pk for appointment in overlapping)
        )

        if is_past or has_conflict:
            selectable = False
        elif not overlapping:
            selectable = True
        else:
            selectable = only_current

        # Only the first slot of an appointment carries its token/patient;
        # continuation rows are marked so a board can span or blank them.
        owns_token = primary is not None and not is_continuation
        board.append(
            {
                "time": slot,
                "token_number": primary.token_number if owns_token else None,
                "uhid": (
                    (primary.patient.uhid or primary.patient.pk)
                    if owns_token
                    else None
                ),
                "patient_name": (
                    primary.patient.full_name if owns_token else None
                ),
                "is_current": is_current,
                "is_continuation": is_continuation,
                "selectable": selectable,
                "is_past": is_past,
                "is_selected": bool(
                    selected is not None and slot == selected and selectable
                ),
                "has_conflict": has_conflict,
            }
        )

    return board


def suggest_slot(doctor, day, current_appointment=None, preferred_time=None):
    """Return the best available slot time for a doctor/day, or ``None``."""
    board = schedule_slots(
        doctor, day, current_appointment=current_appointment
    )
    if not board:
        return None

    preferred = _as_time(preferred_time)
    if preferred is not None:
        for slot in board:
            if slot["time"] == preferred and slot["selectable"]:
                return preferred

    if current_appointment is not None:
        for slot in board:
            if slot["is_current"] and slot["selectable"]:
                return slot["time"]

    for slot in board:
        if slot["selectable"]:
            return slot["time"]

    return None


def next_token_number(doctor, day, exclude_pk=None):
    """Return the next booking-order token for ``doctor`` on ``day``."""
    if doctor is None:
        return None
    qs = Appointment.objects.filter(
        doctor=doctor, date=day, token_number__isnull=False
    )
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    current = qs.aggregate(max_token=Max("token_number"))["max_token"]
    return (current or 0) + 1


def save_with_token(appointment, *, reassign=False):
    """Save ``appointment``, assigning a booking-order token when needed.

    ``IntegrityError`` (for example a race on the unique token constraint) is
    not swallowed; callers may catch it and report a friendly message.
    """
    with transaction.atomic():
        if not appointment.doctor_id:
            appointment.token_number = None
            appointment.save()
            return appointment

        if reassign or appointment.token_number is None:
            # Lock the day's rows so concurrent bookings serialise cleanly.
            list(
                Appointment.objects.select_for_update()
                .filter(doctor_id=appointment.doctor_id, date=appointment.date)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            appointment.token_number = next_token_number(
                appointment.doctor, appointment.date, exclude_pk=appointment.pk
            )

        appointment.save()
        return appointment
