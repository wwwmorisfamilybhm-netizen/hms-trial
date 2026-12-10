from datetime import datetime, timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone

from django.contrib.auth import get_user_model

from core.models import available_doctor_accounts, doctor_display_name
from patients.models import AppointmentFeeSettings, Patient

from .models import Appointment
from .schedule import slot_times


class AppointmentForm(forms.ModelForm):
    class Meta:
        model = Appointment
        fields = [
            "patient", "doctor", "date", "start_time",
            "duration_minutes", "reason",
        ]
        widgets = {
            "date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Only active login accounts designated Doctor in Admin can be
        # assigned. An existing appointment keeps its current doctor in the
        # choices so historical records stay editable.
        doctors = available_doctor_accounts()
        if self.instance.pk and self.instance.doctor_id:
            doctors = doctors | get_user_model().objects.filter(pk=self.instance.doctor_id)
        self.fields["doctor"].queryset = doctors
        self.fields["doctor"].label_from_instance = doctor_display_name

        # Show patient names nicely in the dropdown, newest first
        self.fields["patient"].queryset = Patient.objects.order_by("last_name")
        from patients.models import AppointmentFeeSettings
        fee_default = AppointmentFeeSettings.current().net_due
        self.fields["appointment_fee"] = forms.DecimalField(
            max_digits=8, decimal_places=2, min_value=Decimal("0"),
            initial=fee_default, label="Appointment Fee (₹)",
            help_text="Default ₹20. Change if needed.",
        )
        self.fields["patient"].label_from_instance = (
            lambda obj: f"{obj.full_name} ({obj.phone or 'no phone'})"
        )
        self.fields["duration_minutes"].initial = 30
        self.fields["date"].widget.attrs.update({"min": timezone.localdate().isoformat()})
        self.fields["start_time"].widget.attrs.update({"step": 300})
        if not self.instance.pk:
            now = timezone.localtime().replace(second=0, microsecond=0)
            rounded = now + timedelta(minutes=(5 - now.minute % 5) % 5)
            self.fields["date"].initial = rounded.date()
            self.fields["start_time"].initial = rounded.time()

    def clean(self):
        cleaned = super().clean()
        doctor = cleaned.get("doctor")
        date = cleaned.get("date")
        start_time = cleaned.get("start_time")
        duration = cleaned.get("duration_minutes") or 30

        if date and not self.instance.pk and date < timezone.localdate():
            raise forms.ValidationError("Choose today or a future date for a new appointment.")

        if not (doctor and date and start_time):
            return cleaned

        # Check this slot doesn't overlap another appointment of the same doctor
        new_start = datetime.combine(date, start_time)
        new_end = new_start + timedelta(minutes=duration)

        same_day = Appointment.objects.filter(
            doctor=doctor, date=date
        ).exclude(pk=self.instance.pk)

        for appt in same_day:
            other_start = datetime.combine(date, appt.start_time)
            other_end = other_start + timedelta(minutes=appt.duration_minutes)
            if new_start < other_end and other_start < new_end:
                raise forms.ValidationError(
                    f"{doctor_display_name(doctor)} is already booked from "
                    f"{appt.start_time:%H:%M}–{appt.end_time:%H:%M} on {date}."
                )
        return cleaned


class AppointmentDeskForm(AppointmentForm):
    """Appointment desk booking form driven by the live token board.

    The board supplies ``start_time``; the duration is exactly one configured
    grid slot, so a tampered POST cannot stretch an appointment across several
    board rows while the overlap check uses the wrong duration.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from patients.models import ConsultationTimingSettings

        slot_minutes = ConsultationTimingSettings.current().slot_minutes or 15
        self.fields["doctor"].required = True
        self.fields["start_time"].widget = forms.HiddenInput()
        self.fields["duration_minutes"].widget = forms.HiddenInput()
        self.fields["duration_minutes"].disabled = True
        # Disabled fields read from the form initial, so pin the value here.
        self.initial["duration_minutes"] = slot_minutes

    def clean(self):
        cleaned = super().clean()
        doctor = cleaned.get("doctor")
        day = cleaned.get("date")
        start_time = cleaned.get("start_time")

        if not (doctor and day and start_time):
            return cleaned

        from patients.models import ConsultationTimingSettings

        slot_minutes = ConsultationTimingSettings.current().slot_minutes or 15

        if start_time not in slot_times(day):
            self.add_error(
                "start_time",
                "Choose one of the available schedule slots.",
            )
            return cleaned

        if day == timezone.localdate() and start_time < timezone.localtime().time():
            self.add_error(
                "start_time",
                "That token slot has already passed. Choose a later slot.",
            )
            return cleaned

        # The parent already rejects overlaps using the entered duration; this
        # booking always occupies exactly one grid slot.
        cleaned["duration_minutes"] = slot_minutes
        slot_start = datetime.combine(day, start_time)
        slot_end = slot_start + timedelta(minutes=slot_minutes)

        same_day = Appointment.objects.filter(doctor=doctor, date=day).exclude(
            pk=self.instance.pk
        )
        for appt in same_day:
            other_start = datetime.combine(day, appt.start_time)
            other_end = other_start + timedelta(
                minutes=appt.duration_minutes or slot_minutes
            )
            if slot_start < other_end and other_start < slot_end:
                self.add_error(
                    "start_time",
                    f"{doctor_display_name(doctor)} is already booked from "
                    f"{appt.start_time:%H:%M}–{appt.end_time:%H:%M} on {day}.",
                )
                break

        return cleaned


class RegistrationWizardAppointmentForm(AppointmentForm):
    """Slim appointment form used by the registration wizard.

    The wizard already knows the patient and fee, so only doctor, date, slot
    and reason are shown.  The slot time comes from the wizard's slot board.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("patient", None)
        self.fields.pop("appointment_fee", None)
        for name in ("start_time", "duration_minutes"):
            if name in self.fields:
                self.fields[name].widget = forms.HiddenInput()

        # The wizard always books exactly one token slot.  Disabling the field
        # stops a tampered POST from stretching the appointment across several
        # board rows while the parent overlap check uses the wrong duration.
        from patients.models import ConsultationTimingSettings

        slot_minutes = ConsultationTimingSettings.current().slot_minutes or 15
        self.fields["duration_minutes"].disabled = True
        self.fields["duration_minutes"].initial = (
            self.initial.get("duration_minutes") or slot_minutes
        )

    def clean(self):
        cleaned = super().clean()
        doctor = cleaned.get("doctor")
        day = cleaned.get("date")
        start_time = cleaned.get("start_time")

        if not (doctor and day and start_time):
            return cleaned

        if start_time not in slot_times(day):
            self.add_error(
                "start_time",
                "Choose one of the available schedule slots.",
            )
            return cleaned

        if day == timezone.localdate() and start_time < timezone.localtime().time():
            self.add_error(
                "start_time",
                "That token slot has already passed. Choose a later slot.",
            )
            return cleaned

        # The parent already rejects overlaps using the entered duration; this
        # check treats the chosen slot as exactly one grid slot.
        from patients.models import ConsultationTimingSettings

        slot_minutes = ConsultationTimingSettings.current().slot_minutes or 15
        cleaned["duration_minutes"] = slot_minutes
        slot_start = datetime.combine(day, start_time)
        slot_end = slot_start + timedelta(minutes=slot_minutes)

        same_day = Appointment.objects.filter(doctor=doctor, date=day).exclude(
            pk=self.instance.pk
        )
        for appt in same_day:
            other_start = datetime.combine(day, appt.start_time)
            other_end = other_start + timedelta(minutes=appt.duration_minutes)
            if slot_start < other_end and other_start < slot_end:
                self.add_error(
                    "start_time",
                    f"{doctor_display_name(doctor)} is already booked from "
                    f"{appt.start_time:%H:%M}–{appt.end_time:%H:%M} on {day}.",
                )
                break

        return cleaned
