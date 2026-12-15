"""Doctor consultation timeline and past-visit PDF boundaries."""

from datetime import timedelta
from io import BytesIO

import pdfplumber
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from core.visit_history import build_visit_history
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
            examination={"gpe": "Pallor absent", "cvs": ["S1", "S2 normal"]},
            diagnosis_primary_icd="A09", patient_education=["Wash hands", {"text": "Drink water"}],
            follow_up_after="1 week",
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
        same_day = timezone.localtime(timezone.now()).replace(
            hour=9, minute=5, second=0, microsecond=0
        ) - timedelta(days=1)
        ConsultationSession.objects.filter(pk=cls.older.pk).update(
            created_at=same_day - timedelta(hours=1)
        )
        ConsultationSession.objects.filter(pk=cls.newer.pk).update(created_at=same_day)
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
        self.assertContains(response, 'id="dcHistoryRibbon"')
        self.assertContains(response, 'id="dcHistoryToggle"')
        self.assertContains(response, 'aria-expanded="false"')
        self.assertContains(response, reverse("doctor_visit_pdf", args=[self.newer.pk]))
        self.assertContains(response, reverse("doctor_visit_pdf", args=[self.older.pk]))
        self.assertNotContains(response, "dcPastVisitsButton")
        self.assertNotContains(response, "dcPastVisitsDialog")
        self.assertNotContains(response, reverse("doctor_visit_pdf", args=[self.draft.pk]))
        self.assertNotContains(response, reverse("doctor_visit_pdf", args=[self.other_visit.pk]))

    def ribbon_html(self, response):
        """Just the visit ribbon markup, so form fields are not mistaken for history."""
        html = response.content.decode()
        start = html.index('id="dcHistoryRibbon"')
        return html[start:html.index("</aside>", start)]

    def test_ribbon_renders_completed_visit_details_only(self):
        self.client.force_login(self.doctor)
        response = self.client.get(reverse("doctor_consultation") + f"?patient={self.patient.pk}")
        self.assertEqual(response.status_code, 200)
        # Newest group first, same-day visits inside it.
        history = response.context["visit_history"]
        self.assertEqual(len(history), 1)
        self.assertEqual(
            [visit["pk"] for visit in history[0]["visits"]],
            [self.newer.pk, self.older.pk],
        )
        ribbon = self.ribbon_html(response)
        self.assertIn("Newer clinical note", ribbon)
        self.assertIn("Old medicine", ribbon)
        self.assertIn("Old diagnosis", ribbon)
        # The in-progress draft is the active form, never past history.
        self.assertNotIn("Private draft", ribbon)
        self.assertNotIn("Other patient's note", ribbon)

    def test_patient_without_completed_visits_shows_empty_state(self):
        empty_patient = Patient.objects.create(first_name="Empty", uhid="H-003")
        self.client.force_login(self.doctor)
        response = self.client.get(reverse("doctor_consultation") + f"?patient={empty_patient.pk}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["visit_history"], [])
        self.assertContains(response, "No completed visits")

    def test_build_visit_history_groups_by_local_date(self):
        first_visit = ConsultationSession.objects.create(
            patient=self.patient, doctor=self.doctor,
            status=ConsultationSession.Status.COMPLETED,
            visit_token="VISIT-FIRST", clinical_note="First ever visit",
        )
        first_day = timezone.localtime(timezone.now()).replace(
            hour=11, minute=0, second=0, microsecond=0
        ) - timedelta(days=6)
        ConsultationSession.objects.filter(pk=first_visit.pk).update(created_at=first_day)
        visits = list(
            ConsultationSession.objects.filter(
                patient=self.patient, status=ConsultationSession.Status.COMPLETED
            ).select_related("doctor").prefetch_related("prescriptions", "orders")
            .order_by("-created_at", "-pk")
        )
        history = build_visit_history(visits)

        self.assertEqual(len(history), 2)
        newest_local = timezone.localtime(self.newer.created_at)
        self.assertEqual(history[0]["date"], newest_local.date())
        self.assertEqual(history[0]["date_label"], newest_local.strftime("%d %b %Y"))
        self.assertEqual(
            [visit["pk"] for visit in history[0]["visits"]],
            [self.newer.pk, self.older.pk],
        )
        self.assertEqual([visit["pk"] for visit in history[1]["visits"]], [first_visit.pk])
        self.assertNotEqual(history[0]["date"], history[1]["date"])

        newer_entry, older_entry = history[0]["visits"]
        self.assertEqual(newer_entry["time_label"], "9:05 AM")
        self.assertEqual(older_entry["time_label"], "8:05 AM")
        self.assertEqual(older_entry["doctor"], "Dr. history_other_doctor")
        self.assertEqual(older_entry["token"], "VISIT-OLD")
        self.assertEqual(older_entry["type"], "New Problem")
        self.assertEqual(older_entry["primary"], "Old diagnosis")
        self.assertEqual(older_entry["icd"], "A09")
        self.assertEqual(older_entry["clinical_note"], "Older clinical note")
        self.assertEqual(
            {row["label"]: row["value"] for row in older_entry["exam"]},
            {"General physical": "Pallor absent", "Cardiovascular": "S1, S2 normal"},
        )
        self.assertEqual(older_entry["plan"], "Old treatment")
        self.assertEqual(older_entry["advice"], "Old advice")
        self.assertEqual(older_entry["education"], ["Wash hands", "Drink water"])
        self.assertEqual(older_entry["follow_up"], "1 week")
        self.assertEqual([med["name"] for med in older_entry["medicines"]], ["Old medicine"])
        self.assertEqual(older_entry["medicines"][0]["regimen"], "5 mg · Oral · OD · 5 days")
        self.assertEqual(older_entry["medicines"][0]["quantity"], None)
        self.assertEqual([order["label"] for order in older_entry["orders"]], ["Laboratory: Blood count"])
        self.assertEqual(older_entry["orders"][0]["status"], "Ordered")
        self.assertEqual(older_entry["orders"][0]["result"], "Normal count")
        self.assertEqual(newer_entry["primary"], "New diagnosis")
        self.assertEqual(newer_entry["medicines"], [])
        self.assertEqual(newer_entry["orders"], [])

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
