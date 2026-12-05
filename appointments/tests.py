from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from patients.models import Patient

from .forms import AppointmentForm
from .models import Appointment, Doctor


class AppointmentDefaultsTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="desk")
        self.client.force_login(self.user)
        self.patient = Patient.objects.create(first_name="Booked", last_name="Patient")
        self.doctor = Doctor.objects.create(first_name="Ann", last_name="Lee")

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

    def test_past_date_is_rejected_for_new_booking(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        form = AppointmentForm(data={"patient": self.patient.pk, "doctor": self.doctor.pk,
                                     "date": yesterday.isoformat(), "start_time": "10:00",
                                     "duration_minutes": 30, "reason": "Check",
                                     "appointment_fee": "20"})
        self.assertFalse(form.is_valid())
        self.assertIn("future date", str(form.non_field_errors()))

    def test_booking_form_renders_pickers(self):
        response = self.client.get(reverse("appointment_create"))
        self.assertContains(response, 'data-date-picker')
        self.assertContains(response, 'data-time-picker')
        self.assertContains(response, 'data-day-offset="7"')
        self.assertContains(response, 'data-time-now')
