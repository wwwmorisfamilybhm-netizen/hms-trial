from io import StringIO
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.views import _opd_patient_flow
from patients.models import ConsultationSession, InitialAssessment, Patient, PatientBill, PharmacyIssue


class DoctorAllocationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.opd = User.objects.create_user(username="allocation_opd")
        self.opd.profile.designation = UserProfile.Designation.OPD_ASSISTANT
        self.opd.profile.save()
        self.doctor = User.objects.create_user(username="active_doctor", first_name="Active")
        self.doctor.profile.designation = UserProfile.Designation.DOCTOR
        self.doctor.profile.save()
        self.inactive = User.objects.create_user(username="inactive_doctor", is_active=False)
        self.inactive.profile.designation = UserProfile.Designation.DOCTOR
        self.inactive.profile.save()
        self.patient = Patient.objects.create(first_name="Queue", last_name="Patient")
        InitialAssessment.objects.create(patient=self.patient, status=InitialAssessment.Status.COMPLETED,
                                         completed_at=timezone.now(), complaints="Test")
        self.client.force_login(self.opd)

    def test_lists_and_assignment_only_accept_active_doctors(self):
        for name in ("opd_assistant_dashboard", "opd_patient_queue"):
            response = self.client.get(reverse(name), {"patient": self.patient.pk})
            self.assertContains(response, "Active")
            self.assertNotContains(response, "inactive_doctor")
        url = reverse("assign_doctor", args=[self.patient.pk])
        for doctor_id in (self.inactive.pk, self.opd.pk, "invalid"):
            response = self.client.post(url, {"doctor_id": doctor_id}, follow=True)
            self.assertContains(response, "Select an active doctor account.")
            self.patient.refresh_from_db()
            self.assertIsNone(self.patient.assigned_doctor)
        self.client.post(url, {"doctor_id": self.doctor.pk})
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.assigned_doctor, self.doctor)

    def test_reset_preserves_historical_and_protected_references(self):
        self.patient.assigned_doctor = self.doctor
        self.patient.save(update_fields=["assigned_doctor"])
        consultation = ConsultationSession.objects.create(patient=self.patient, doctor=self.doctor)
        bill = PatientBill.objects.create(patient=self.patient, consultation=consultation, amount=10)
        issue = PharmacyIssue.objects.create(consultation=consultation, bill=bill, created_by=self.doctor,
                                             request_key=uuid4())
        original_id = self.doctor.pk
        call_command("archive_doctor_accounts", stdout=StringIO())
        self.assertTrue(get_user_model().objects.filter(pk=original_id).exists())
        call_command("archive_doctor_accounts", execute=True, stdout=StringIO())
        self.assertFalse(get_user_model().objects.filter(pk=original_id).exists())
        self.patient.refresh_from_db()
        consultation.refresh_from_db()
        issue.refresh_from_db()
        self.assertIsNone(self.patient.assigned_doctor)
        self.assertEqual(issue.created_by_id, consultation.doctor_id)
        self.assertFalse(consultation.doctor.is_active)
        self.assertFalse(consultation.doctor.has_usable_password())
        self.assertEqual(consultation.doctor.first_name, "Active")
        self.assertIsNone(_opd_patient_flow([self.patient])[0]["doctor"])

    def test_assignment_updates_opd_and_doctor_queues_and_can_be_reassigned(self):
        url = reverse("assign_doctor", args=[self.patient.pk])
        pending = self.client.get(reverse("opd_assistant_dashboard"))
        self.assertEqual(pending.context["counts"]["doctor_allocation"], 1)
        self.client.post(url, {"doctor_id": self.doctor.pk})

        dashboard = self.client.get(reverse("opd_assistant_dashboard"))
        self.assertEqual(dashboard.context["counts"]["doctor_allocation"], 0)
        self.assertEqual(dashboard.context["counts"]["triage_allocation"], 0)
        self.assertContains(dashboard, "Doctor Assigned")
        self.assertContains(dashboard, "Dr. Active")
        queue = self.client.get(reverse("opd_patient_queue"), {"patient": self.patient.pk})
        self.assertEqual(queue.context["selected"]["status"], "Doctor Assigned")
        self.assertFalse(queue.context["selected"]["needs_doctor"])
        self.assertEqual(queue.context["allocation_counts"]["doctor"], 0)
        self.assertEqual(queue.context["allocation_counts"]["nurse"], 0)
        self.assertContains(queue, "Doctor assigned — waiting to start consultation")
        self.assertContains(queue, "Reassign doctor")

        self.client.force_login(self.doctor)
        board = self.client.get(reverse("patient_queue"))
        self.assertContains(board, "Queue Patient")
        self.assertTrue(any(row["patient"].pk == self.patient.pk for row in board.context["board_columns"][1]["rows"]))
        listed = self.client.get(reverse("patient_queue"), {"view": "list"})
        self.assertContains(listed, "Start →")

        self.inactive.is_active = True
        self.inactive.save(update_fields=["is_active"])
        self.client.force_login(self.opd)
        self.client.post(url, {"doctor_id": self.inactive.pk})
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.assigned_doctor_id, self.inactive.pk)
        queue = self.client.get(reverse("opd_patient_queue"), {"patient": self.patient.pk})
        self.assertContains(queue, "inactive_doctor")
        self.assertEqual(queue.context["selected"]["status"], "Doctor Assigned")

    def test_doctor_assignment_does_not_override_active_consultation_status(self):
        self.patient.assigned_doctor = self.doctor
        self.patient.save(update_fields=["assigned_doctor"])
        ConsultationSession.objects.create(patient=self.patient, doctor=self.doctor,
                                           status=ConsultationSession.Status.IN_PROGRESS)
        row = _opd_patient_flow([self.patient])[0]
        self.assertEqual(row["status"], "With Doctor")
        self.assertFalse(row["needs_doctor"])


class ConsultationTimingTests(TestCase):
    def setUp(self):
        from datetime import datetime, time, timedelta
        from patients.models import ConsultationTimingSettings
        User = get_user_model()
        self.opd = User.objects.create_user(username="timing_opd")
        self.opd.profile.designation = UserProfile.Designation.OPD_ASSISTANT
        self.opd.profile.save()
        self.doctor = User.objects.create_user(username="timing_doctor", first_name="Timing")
        self.doctor.profile.designation = UserProfile.Designation.DOCTOR
        self.doctor.profile.save()
        self.patient = Patient.objects.create(first_name="Slot", last_name="Seeker")
        InitialAssessment.objects.create(patient=self.patient, status=InitialAssessment.Status.COMPLETED,
                                         completed_at=timezone.now(), complaints="Test")
        ConsultationTimingSettings.objects.update_or_create(pk=1, defaults={
            "slot_minutes": 30, "day_start": time(9, 0), "day_end": time(11, 0)})
        self.future = timezone.localdate() + timedelta(days=3)
        self.client.force_login(self.opd)

    def test_free_slots_follow_hours_and_skip_booked_slots(self):
        from datetime import time
        from core.consultation_timing import free_slots
        from patients.models import Patient as P
        other = P.objects.create(first_name="Booked", last_name="Earlier", assigned_doctor=self.doctor,
                                 consultation_date=self.future, consultation_slot=time(9, 30))
        self.assertEqual(free_slots(self.doctor, self.future), [time(9, 0), time(10, 0), time(10, 30)])

    def test_server_picks_next_free_slot_when_none_given(self):
        from datetime import time
        self.client.post(reverse("assign_doctor", args=[self.patient.pk]),
                         {"doctor_id": self.doctor.pk, "slot_date": str(self.future)})
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.consultation_date, self.future)
        self.assertEqual(self.patient.consultation_slot, time(9, 0))

    def test_explicit_slot_is_saved_and_conflicts_are_rejected(self):
        from datetime import time
        from patients.models import Patient as P
        url = reverse("assign_doctor", args=[self.patient.pk])
        self.client.post(url, {"doctor_id": self.doctor.pk, "slot_date": str(self.future), "slot_time": "10:00"})
        self.patient.refresh_from_db()
        self.assertEqual(self.patient.consultation_slot, time(10, 0))

        other = P.objects.create(first_name="Clash", last_name="Patient")
        self.client.post(reverse("assign_doctor", args=[other.pk]),
                         {"doctor_id": self.doctor.pk, "slot_date": str(self.future), "slot_time": "10:00"})
        other.refresh_from_db()
        self.assertIsNone(other.assigned_doctor)

    def test_past_date_is_rejected(self):
        from datetime import timedelta
        from datetime import time
        yesterday = timezone.localdate() - timedelta(days=1)
        self.client.post(reverse("assign_doctor", args=[self.patient.pk]),
                         {"doctor_id": self.doctor.pk, "slot_date": str(yesterday), "slot_time": "09:00"})
        self.patient.refresh_from_db()
        self.assertIsNone(self.patient.assigned_doctor)

    def test_unassign_clears_the_slot(self):
        self.client.post(reverse("assign_doctor", args=[self.patient.pk]),
                         {"doctor_id": self.doctor.pk, "slot_date": str(self.future)})
        self.client.post(reverse("assign_doctor", args=[self.patient.pk]), {"doctor_id": ""})
        self.patient.refresh_from_db()
        self.assertIsNone(self.patient.consultation_date)
        self.assertIsNone(self.patient.consultation_slot)

    def test_free_slots_api_lists_open_times(self):
        from datetime import time
        response = self.client.get(reverse("consultation_free_slots_api"),
                                   {"doctor_id": self.doctor.pk, "date": str(self.future)})
        self.assertEqual(response.json()["slots"], ["09:00", "09:30", "10:00", "10:30"])


class DashboardDoctorLoadingTests(TestCase):
    """Dashboards load only active Admin-designated doctor login accounts."""

    def setUp(self):
        User = get_user_model()
        self.desk = User.objects.create_user(username="loading_desk")
        self.desk.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        self.desk.profile.save()
        self.active = User.objects.create_user(
            username="assignable_doctor", first_name="AssignAble", last_name="Rao"
        )
        self.active.profile.designation = UserProfile.Designation.DOCTOR
        self.active.profile.save()
        self.inactive = User.objects.create_user(
            username="inactive_doctor_x", first_name="InactiveDoc", is_active=False
        )
        self.inactive.profile.designation = UserProfile.Designation.DOCTOR
        self.inactive.profile.save()
        self.opd = User.objects.create_user(username="opd_nondoctor", first_name="DeskOnly")
        self.opd.profile.designation = UserProfile.Designation.OPD_ASSISTANT
        self.opd.profile.save()

    def test_reception_dashboard_roster_only_lists_active_admin_doctors(self):
        self.client.force_login(self.desk)
        response = self.client.get(reverse("reception_dashboard"))
        self.assertContains(response, "Dr. AssignAble Rao")
        self.assertNotContains(response, "InactiveDoc")
        self.assertNotContains(response, "inactive_doctor_x")
        self.assertNotContains(response, "DeskOnly")
        self.assertNotContains(response, "opd_nondoctor")
        self.assertEqual(
            [doctor.pk for doctor in response.context["available_doctors"]],
            [self.active.pk],
        )

    def test_doctor_dashboard_accounts_only_active_admin_doctors(self):
        self.client.force_login(self.active)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [doctor.pk for doctor in response.context["doctor_accounts"]],
            [self.active.pk],
        )
        self.assertEqual(response.context["total_doctors"], 1)
