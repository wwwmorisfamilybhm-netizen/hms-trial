from datetime import date, datetime, time, timedelta
from unittest.mock import patch

from django import forms
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from patients.models import ConsultationTimingSettings, Patient, PatientBill

from . import schedule
from .forms import (
    AppointmentDeskForm,
    AppointmentForm,
    RegistrationWizardAppointmentForm,
)
from .models import Appointment


def _doctor(username, first_name="Ann", last_name="Lee"):
    """An active login account designated Doctor in Admin."""
    user = get_user_model().objects.create_user(
        username=username, first_name=first_name, last_name=last_name
    )
    user.profile.designation = UserProfile.Designation.DOCTOR
    user.profile.save()
    return user


class AppointmentDefaultsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="desk")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(first_name="Booked", last_name="Patient")
        self.doctor = _doctor("ann_lee")

    def test_new_form_defaults_to_today_and_next_five_minute_mark(self):
        fixed = timezone.make_aware(timezone.datetime(2026, 11, 27, 10, 2))
        with patch("django.utils.timezone.now", return_value=fixed):
            with patch("appointments.forms.timezone.localtime", return_value=fixed):
                form = AppointmentForm()
        self.assertEqual(form.fields["date"].initial, date(2026, 11, 27))
        self.assertEqual(form.fields["start_time"].initial, time(10, 5))

    def test_exact_five_minute_mark_is_kept(self):
        fixed = timezone.make_aware(timezone.datetime(2026, 11, 27, 10, 15))
        with patch("appointments.forms.timezone.localtime", return_value=fixed):
            form = AppointmentForm()
        self.assertEqual(form.fields["start_time"].initial, time(10, 15))

    def test_edit_keeps_saved_date_and_time(self):
        appt = Appointment.objects.create(patient=self.patient, doctor=self.doctor,
                                          date=date(2026, 12, 1), start_time=time(11, 30), reason="Review")
        form = AppointmentForm(instance=appt)
        self.assertEqual(form["date"].value(), date(2026, 12, 1))
        self.assertEqual(form["start_time"].value(), time(11, 30))

    def test_doctor_field_only_lists_active_admin_doctors(self):
        User = get_user_model()
        inactive = _doctor("inactive_lee")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        opd = User.objects.create_user(username="desk_opd")
        opd.profile.designation = UserProfile.Designation.OPD_ASSISTANT
        opd.profile.save()

        form = AppointmentForm()
        doctor_pks = [doctor.pk for doctor in form.fields["doctor"].queryset]
        self.assertIn(self.doctor.pk, doctor_pks)
        self.assertNotIn(inactive.pk, doctor_pks)
        self.assertNotIn(opd.pk, doctor_pks)

    def test_past_date_is_rejected_for_new_booking(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        form = AppointmentForm(data={"patient": self.patient.pk, "doctor": self.doctor.pk,
                                     "date": yesterday.isoformat(), "start_time": "10:00",
                                     "duration_minutes": 30, "reason": "Check",
                                     "appointment_fee": "20"})
        self.assertFalse(form.is_valid())
        self.assertIn("future date", str(form.non_field_errors()))

    def test_booking_form_renders_slot_board(self):
        response = self.client.get(reverse("appointment_create"))
        self.assertContains(response, 'data-date-picker')
        self.assertContains(response, 'data-day-offset="7"')
        self.assertContains(response, 'data-appointment-board')
        self.assertContains(response, 'rw-board')
        self.assertNotContains(response, 'data-time-picker')

    def test_booking_form_patient_field_is_typeahead_searchable(self):
        response = self.client.get(reverse("appointment_create"))
        self.assertContains(response, 'data-patient-search')
        self.assertContains(response, 'id="abPatientSearch"')
        self.assertContains(response, 'id="abPatientList"')
        self.assertContains(
            response, f'data-search-url="{reverse("appointment_patient_search")}"',
        )
        self.assertContains(response, "appointment_patient_picker")
        # The real patient select stays as the submitted value (progressive
        # enhancement): without JS the form still books normally.
        self.assertContains(response, 'name="patient"')

    def test_patient_prefill_from_desk_search_shows_in_picker(self):
        response = self.client.get(
            reverse("appointment_create"), {"patient": self.patient.pk},
        )
        self.assertContains(response, "Booked Patient")

    def test_dialog_fragment_renders_without_the_full_page(self):
        response = self.client.get(reverse("appointment_create"), {"dialog": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "rd-appointment-form")
        self.assertContains(response, 'name="dialog"')
        self.assertContains(response, "ab-dialog-main")
        self.assertNotContains(response, "<!DOCTYPE html")

    def test_dialog_invalid_post_renders_fragment_with_errors(self):
        response = self.client.post(reverse("appointment_create"), {"dialog": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required.")
        self.assertNotContains(response, "<!DOCTYPE html")

    def test_appointment_list_renders_the_new_appointment_dialog(self):
        response = self.client.get(reverse("appointment_list"))
        self.assertContains(response, 'id="appointmentDialog"')
        self.assertContains(response, "data-appointment-open")
        self.assertContains(response, "appointment_dialog")


class TokenScheduleTests(TestCase):
    def setUp(self):
        self.patient = Patient.objects.create(
            first_name="Token", last_name="Patient", uhid="UH-100"
        )
        self.other_patient = Patient.objects.create(
            first_name="Other", last_name="Patient", uhid="UH-101"
        )
        self.doctor = _doctor("ann_lee")
        self.day = timezone.localdate() + timedelta(days=1)
        ConsultationTimingSettings.objects.create(
            slot_minutes=15, day_start=time(9, 0), day_end=time(17, 0)
        )

    def book(self, start, doctor=None, day=None, patient=None, duration=30):
        appointment = Appointment.objects.create(
            patient=patient or self.patient,
            doctor=doctor if doctor is not None else self.doctor,
            date=day or self.day,
            start_time=start,
            duration_minutes=duration,
            reason="Check-up",
        )
        return schedule.save_with_token(appointment)

    def test_token_follows_booking_order(self):
        first = self.book(time(9, 0))
        second = self.book(time(9, 30))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.token_number, 1)
        self.assertEqual(second.token_number, 2)
        self.assertEqual(
            schedule.next_token_number(self.doctor, self.day), 3
        )

    def test_no_token_without_doctor(self):
        appointment = Appointment.objects.create(
            patient=self.patient,
            doctor=None,
            date=self.day,
            start_time=time(9, 0),
            reason="Unassigned",
        )
        schedule.save_with_token(appointment)
        appointment.refresh_from_db()
        self.assertIsNone(appointment.token_number)

    def test_changing_time_keeps_token_but_doctor_or_date_reassigns(self):
        appointment = self.book(time(9, 0))
        self.book(time(9, 30))
        appointment.refresh_from_db()
        self.assertEqual(appointment.token_number, 1)

        appointment.start_time = time(10, 0)
        schedule.save_with_token(appointment, reassign=False)
        appointment.refresh_from_db()
        self.assertEqual(appointment.token_number, 1)

        other_doctor = _doctor("bo_ng", first_name="Bo", last_name="Ng")
        appointment.doctor = other_doctor
        schedule.save_with_token(appointment, reassign=True)
        appointment.refresh_from_db()
        self.assertEqual(appointment.token_number, 1)

        appointment.doctor = self.doctor
        appointment.date = self.day + timedelta(days=1)
        schedule.save_with_token(appointment, reassign=True)
        appointment.refresh_from_db()
        self.assertEqual(appointment.token_number, 1)

    def test_schedule_marks_booked_and_continuation_slots(self):
        appointment = self.book(time(9, 0), duration=30)
        board = schedule.schedule_slots(self.doctor, self.day)
        by_time = {slot["time"]: slot for slot in board}

        first = by_time[time(9, 0)]
        self.assertEqual(first["token_number"], appointment.token_number)
        self.assertEqual(first["uhid"], "UH-100")
        self.assertFalse(first["is_continuation"])
        self.assertFalse(first["selectable"])

        continuation = by_time[time(9, 15)]
        self.assertTrue(continuation["is_continuation"])
        self.assertIsNone(continuation["token_number"])
        self.assertFalse(continuation["selectable"])

        free = by_time[time(9, 30)]
        self.assertIsNone(free["token_number"])
        self.assertTrue(free["selectable"])
        self.assertFalse(free["is_continuation"])

    def test_current_appointment_stays_selectable(self):
        appointment = self.book(time(9, 0), duration=15)
        board = schedule.schedule_slots(
            self.doctor, self.day, current_appointment=appointment
        )
        by_time = {slot["time"]: slot for slot in board}
        current = by_time[time(9, 0)]
        self.assertTrue(current["is_current"])
        self.assertTrue(current["selectable"])

        # A non-overlapping neighbour does not affect the current slot.
        self.book(time(9, 15), duration=15)
        board = schedule.schedule_slots(
            self.doctor, self.day, current_appointment=appointment
        )
        by_time = {slot["time"]: slot for slot in board}
        self.assertFalse(by_time[time(9, 0)]["has_conflict"])
        self.assertTrue(by_time[time(9, 0)]["selectable"])

        # An overlapping booking makes the slot a conflict: not selectable.
        self.book(time(9, 5), duration=15)
        board = schedule.schedule_slots(
            self.doctor, self.day, current_appointment=appointment
        )
        by_time = {slot["time"]: slot for slot in board}
        self.assertTrue(by_time[time(9, 0)]["has_conflict"])
        self.assertFalse(by_time[time(9, 0)]["selectable"])

    def test_suggest_slot_skips_occupied_and_past_slots(self):
        today = timezone.localdate()
        self.book(time(9, 0), day=today, duration=15)
        self.book(time(12, 0), day=today, duration=15)
        fixed = timezone.make_aware(datetime.combine(today, time(12, 0)))

        with patch(
            "appointments.schedule.timezone.localtime", return_value=fixed
        ):
            suggested = schedule.suggest_slot(self.doctor, today)

        self.assertEqual(suggested, time(12, 15))

    def test_slot_times_uses_configured_grid(self):
        self.assertEqual(
            schedule.slot_times(self.day)[:3],
            [time(9, 0), time(9, 15), time(9, 30)],
        )
        self.assertEqual(schedule.slot_times(self.day)[-1], time(16, 45))


class RegistrationWizardAppointmentFormTests(TestCase):
    def setUp(self):
        self.patient = Patient.objects.create(first_name="Wizard", last_name="Patient")
        self.doctor = _doctor("ann_lee")
        self.day = timezone.localdate() + timedelta(days=1)
        ConsultationTimingSettings.objects.create(
            slot_minutes=15, day_start=time(9, 0), day_end=time(17, 0)
        )

    def test_patient_and_fee_removed_and_time_hidden(self):
        form = RegistrationWizardAppointmentForm()
        self.assertNotIn("patient", form.fields)
        self.assertNotIn("appointment_fee", form.fields)
        self.assertIsInstance(form.fields["start_time"].widget, forms.HiddenInput)
        self.assertIsInstance(
            form.fields["duration_minutes"].widget, forms.HiddenInput
        )
        self.assertIn("doctor", form.fields)
        self.assertIn("date", form.fields)
        self.assertIn("reason", form.fields)

    def test_occupied_slot_is_rejected(self):
        Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            date=self.day,
            start_time=time(9, 0),
            duration_minutes=15,
            reason="Already there",
        )
        form = RegistrationWizardAppointmentForm(
            data={
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 15,
                "reason": "New visit",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("already booked", str(form.errors))

    def test_off_grid_slot_is_rejected(self):
        form = RegistrationWizardAppointmentForm(
            data={
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:07",
                "duration_minutes": 15,
                "reason": "New visit",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("start_time", form.errors)


class AppointmentDeskFormTests(TestCase):
    def setUp(self):
        self.patient = Patient.objects.create(first_name="Board", last_name="Patient")
        self.doctor = _doctor("ann_lee")
        self.day = timezone.localdate() + timedelta(days=1)
        ConsultationTimingSettings.objects.create(
            slot_minutes=15, day_start=time(9, 0), day_end=time(17, 0)
        )

    def test_duration_is_forced_to_the_configured_slot(self):
        form = AppointmentDeskForm(
            data={
                "patient": self.patient.pk,
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 60,
                "reason": "Check-up",
                "appointment_fee": "20",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["duration_minutes"], 15)

    def test_doctor_is_required_for_a_token_booking(self):
        form = AppointmentDeskForm(
            data={
                "patient": self.patient.pk,
                "doctor": "",
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 15,
                "reason": "Check-up",
                "appointment_fee": "20",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("doctor", form.errors)

    def test_off_grid_slot_is_rejected(self):
        form = AppointmentDeskForm(
            data={
                "patient": self.patient.pk,
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:07",
                "duration_minutes": 15,
                "reason": "Check-up",
                "appointment_fee": "20",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("start_time", form.errors)

    def test_occupied_slot_is_rejected(self):
        Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            date=self.day,
            start_time=time(9, 0),
            duration_minutes=15,
            reason="Already there",
        )
        form = AppointmentDeskForm(
            data={
                "patient": self.patient.pk,
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 15,
                "reason": "Check-up",
                "appointment_fee": "20",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("already booked", str(form.errors))


class AppointmentCreateTokenTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="desk")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(first_name="Desk", last_name="Patient")
        self.doctor = _doctor("ann_lee")
        self.day = timezone.localdate() + timedelta(days=1)
        ConsultationTimingSettings.objects.create(
            slot_minutes=15, day_start=time(9, 0), day_end=time(17, 0)
        )

    def test_create_view_assigns_token(self):
        response = self.client.post(
            reverse("appointment_create"),
            {
                "patient": self.patient.pk,
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 30,
                "reason": "First visit",
                "appointment_fee": "20",
            },
        )
        self.assertEqual(response.status_code, 302)
        appointment = Appointment.objects.get(
            patient=self.patient, doctor=self.doctor, date=self.day
        )
        self.assertEqual(appointment.token_number, 1)
        self.assertEqual(appointment.duration_minutes, 15)

    def test_dialog_post_books_and_redirects_like_the_full_page(self):
        response = self.client.post(
            reverse("appointment_create"),
            {
                "patient": self.patient.pk,
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 30,
                "reason": "Dialog booking",
                "appointment_fee": "20",
                "dialog": "1",
            },
        )
        self.assertEqual(response.status_code, 302)
        appointment = Appointment.objects.get(
            patient=self.patient, doctor=self.doctor, date=self.day,
        )
        self.assertEqual(appointment.token_number, 1)

    def test_slot_endpoint_returns_the_token_board(self):
        response = self.client.get(
            reverse("appointment_slots"),
            {"doctor": self.doctor.pk, "date": self.day.isoformat()},
        )
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["selected_time"], "09:00")
        self.assertEqual(payload["selected_token"], 1)
        self.assertEqual(payload["slot_minutes"], 15)
        self.assertIn("rw-token-table", payload["html"])

    def test_edit_board_keeps_the_current_appointment_slot_selectable(self):
        appointment = Appointment.objects.create(
            patient=self.patient,
            doctor=self.doctor,
            date=self.day,
            start_time=time(9, 0),
            duration_minutes=15,
            token_number=1,
            reason="Follow-up",
        )
        response = self.client.get(
            reverse("appointment_slots"),
            {
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "appointment": appointment.pk,
            },
        )
        payload = response.json()
        self.assertEqual(payload["selected_time"], "09:00")
        self.assertEqual(payload["selected_token"], 1)
        self.assertEqual(payload["next_token"], 2)

        page = self.client.get(reverse("appointment_edit", args=[appointment.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-appointment-board")
        self.assertContains(page, 'data-selected-token="1"')

    def test_create_redirects_to_payment_and_collects_the_fee(self):
        response = self.client.post(
            reverse("appointment_create"),
            {
                "patient": self.patient.pk,
                "doctor": self.doctor.pk,
                "date": self.day.isoformat(),
                "start_time": "09:00",
                "duration_minutes": 15,
                "reason": "First visit",
                "appointment_fee": "20",
            },
        )
        appointment = Appointment.objects.get(
            patient=self.patient, doctor=self.doctor, date=self.day
        )
        self.assertRedirects(
            response,
            reverse("appointment_payment", args=[appointment.pk]),
            fetch_redirect_response=False,
        )
        bill = appointment.bills.get(source=PatientBill.Source.APPOINTMENT)
        self.assertEqual(bill.status, PatientBill.Status.PENDING)

        page = self.client.post(
            reverse("appointment_payment", args=[appointment.pk]),
            {"payment_method": "cash"},
        )
        self.assertEqual(page.status_code, 200)
        bill.refresh_from_db()
        self.assertEqual(bill.status, PatientBill.Status.PAID)
        self.assertContains(page, "collected")
