"""Doctor consultation timeline and past-visit PDF boundaries."""

from datetime import timedelta
from io import BytesIO

import pdfplumber
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from patients.models import (
    ClinicalOrder, ConsultationSession, DiagnosticReport, InitialAssessment,
    Patient, PrescriptionItem,
)


User = get_user_model()


def staff(username, role):
    user = User.objects.create_user(username=username, password="password")
    user.profile.designation = role
    user.profile.save(update_fields=["designation"])
    return user


class DoctorVisitHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.doctor = staff("history_doctor", UserProfile.Designation.DOCTOR)
        cls.other_doctor = staff("history_other_doctor", UserProfile.Designation.DOCTOR)
        cls.admin = staff("history_admin", UserProfile.Designation.ADMIN)
        cls.cashier = staff("history_cashier", UserProfile.Designation.REGISTRATION_DESK)
        cls.patient = Patient.objects.create(first_name="Anita", last_name="Sharma", uhid="H-001")
        cls.other_patient = Patient.objects.create(first_name="Other", uhid="H-002")
        cls.older = ConsultationSession.objects.create(
            patient=cls.patient, doctor=cls.other_doctor, status=ConsultationSession.Status.COMPLETED,
            visit_token="VISIT-OLD", clinical_note="Older clinical note", diagnosis_primary="Old diagnosis",
            treatment_plan="Old treatment", special_advice="Old advice",
        )
        cls.newer = ConsultationSession.objects.create(
            patient=cls.patient, doctor=cls.doctor, status=ConsultationSession.Status.COMPLETED,
            visit_token="VISIT-NEW", clinical_note="Newer clinical note", diagnosis_primary="New diagnosis",
        )
        cls.draft = ConsultationSession.objects.create(
            patient=cls.patient, doctor=cls.doctor, status=ConsultationSession.Status.DRAFT,
            clinical_note="Private draft",
        )
        cls.other_visit = ConsultationSession.objects.create(
            patient=cls.other_patient, doctor=cls.doctor, status=ConsultationSession.Status.COMPLETED,
            clinical_note="Other patient's note",
        )
        same_day = timezone.now() - timedelta(hours=2)
        ConsultationSession.objects.filter(pk=cls.older.pk).update(created_at=same_day)
        ConsultationSession.objects.filter(pk=cls.newer.pk).update(created_at=same_day + timedelta(hours=1))
        cls.older.refresh_from_db()
        cls.newer.refresh_from_db()
        PrescriptionItem.objects.create(
            consultation=cls.older, medicine_name="Old medicine", dose="5 mg", frequency="OD",
        )
        cls.order = ClinicalOrder.objects.create(
            consultation=cls.older, name="Blood count", result_summary="Normal count",
        )
        DiagnosticReport.objects.create(
            patient=cls.patient, order=cls.order, title="Blood report", summary="No abnormality",
            published_at=timezone.now(),
        )
        InitialAssessment.objects.create(
            patient=cls.patient, status=InitialAssessment.Status.COMPLETED,
            summary_note="Current nurse note", pulse=72,
        )

    def pdf_text(self, visit):
        response = self.client.get(reverse("doctor_visit_pdf", args=[visit.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertTrue(response.content.startswith(b"%PDF"))
        with pdfplumber.open(BytesIO(response.content)) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)

    def test_timeline_scopes_completed_visits_and_keeps_same_day_separate(self):
        self.client.force_login(self.doctor)
        response = self.client.get(reverse("doctor_consultation") + f"?patient={self.patient.pk}")
        self.assertEqual(response.status_code, 200)
        visits = response.context["completed_visits"]
        self.assertEqual([visit.pk for visit in visits], [self.newer.pk, self.older.pk])
        self.assertContains(response, 'id="dcPastVisitsButton" aria-haspopup="dialog" aria-controls="dcPastVisitsDialog"')
        self.assertContains(response, '<dialog class="dc-past-visits-dialog" id="dcPastVisitsDialog"')
        self.assertContains(response, "Past visits (2)")
        self.assertContains(response, reverse("doctor_visit_pdf", args=[self.newer.pk]))
        self.assertContains(response, reverse("doctor_visit_pdf", args=[self.older.pk]))
        self.assertNotContains(response, reverse("doctor_visit_pdf", args=[self.draft.pk]))
        self.assertNotContains(response, reverse("doctor_visit_pdf", args=[self.other_visit.pk]))

    def test_pdf_contains_only_selected_visit_and_respects_report_access(self):
        self.client.force_login(self.doctor)
        text = self.pdf_text(self.older)
        self.assertIn("Older clinical note", text)
        self.assertIn("Old diagnosis", text)
        self.assertIn("Old medicine", text)
        self.assertIn("Normal count", text)
        self.assertNotIn("Blood report", text)  # Another doctor's report is access restricted.
        self.assertNotIn("Newer clinical note", text)
        self.assertNotIn("Other patient's note", text)
        self.assertNotIn("Current nurse note", text)
        self.assertIn("Historical nurse assessment", text)

        self.client.force_login(self.other_doctor)
        self.assertIn("Blood report", self.pdf_text(self.older))

    def test_pdf_requires_allowed_role_and_completed_visit(self):
        url = reverse("doctor_visit_pdf", args=[self.older.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        self.assertIn("Older clinical note", self.pdf_text(self.older))
        self.assertEqual(self.client.get(reverse("doctor_visit_pdf", args=[self.draft.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("doctor_visit_pdf", args=[999999])).status_code, 404)
