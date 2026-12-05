"""Bill Command Center patient totals and expandable charge details."""

from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from patients.models import (
    ClinicalOrder, ConsultationSession, Medicine, Patient, PatientBill,
    PharmacyIssue, PharmacyIssueLine, PrescriptionItem,
)


User = get_user_model()


class BillCommandCenterGroupingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cashier = User.objects.create_user(username="group_cashier")
        cls.cashier.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        cls.cashier.profile.save(update_fields=["designation"])
        cls.patient = Patient.objects.create(first_name="Same", last_name="Name", uhid="GROUP-1")
        cls.other_patient = Patient.objects.create(first_name="Same", last_name="Name", uhid="GROUP-2")
        visit = ConsultationSession.objects.create(patient=cls.patient, visit_token="GROUP-VISIT")

        service_bill = PatientBill.objects.create(
            patient=cls.patient, consultation=visit, source=PatientBill.Source.SERVICE,
            description="Blood test", amount=Decimal("100.00"), discount=Decimal("50.00"),
        )
        ClinicalOrder.objects.create(consultation=visit, bill=service_bill, name="Blood test", price=Decimal("100.00"))

        pharmacy_bill = PatientBill.objects.create(
            patient=cls.patient, consultation=visit, source=PatientBill.Source.PHARMACY,
            description="Pharmacy issue", amount=Decimal("80.00"), discount=Decimal("20.00"),
        )
        issue = PharmacyIssue.objects.create(consultation=visit, bill=pharmacy_bill, request_key=uuid4(), created_by=cls.cashier)
        medicine = Medicine.objects.create(name="Paracetamol", pack_size=10)
        rx = PrescriptionItem.objects.create(consultation=visit, medicine=medicine, medicine_name=medicine.name)
        PharmacyIssueLine.objects.create(
            issue=issue, prescription=rx, medicine=medicine, quantity=8,
            unit_price=Decimal("10.00"), medicine_name=medicine.name,
        )
        PatientBill.objects.create(
            patient=cls.other_patient, source=PatientBill.Source.REGISTRATION,
            description="Registration", amount=Decimal("30.00"),
        )
        PatientBill.objects.create(
            patient=cls.patient, source=PatientBill.Source.DOCTOR,
            description="Already paid", amount=Decimal("15.00"), status=PatientBill.Status.PAID,
        )
        completed = ConsultationSession.objects.create(
            patient=cls.patient, visit_token="WAITING-RX", status=ConsultationSession.Status.COMPLETED,
        )
        PrescriptionItem.objects.create(
            consultation=completed, medicine_name="Unpriced medicine",
            prescribed_quantity=4, released_at=timezone.now(),
        )

    def test_pending_charges_group_by_patient_id_and_show_detail(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("bill_command_center"), {"q": "Same"})
        self.assertEqual(response.status_code, 200)
        groups = {group["patient"].pk: group for group in response.context["pending_groups"]}
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[self.patient.pk]["total"], Decimal("110.00"))
        self.assertEqual(groups[self.other_patient.pk]["total"], Decimal("30.00"))
        self.assertEqual(len(groups[self.patient.pk]["bills"]), 2)
        self.assertEqual(len(groups[self.patient.pk]["unpriced_prescriptions"]), 1)
        self.assertContains(response, '<details class="bill-pending-group">', count=2)
        self.assertContains(response, "Paracetamol")
        self.assertContains(response, "Unpriced medicine")
        self.assertContains(response, "Blood test")
        self.assertContains(response, "110.00")
        self.assertNotIn("Already paid", [bill.description for group in groups.values() for bill in group["bills"]])

    def test_search_keeps_only_matching_patient_bills(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("bill_command_center"), {"q": "GROUP-1"})
        self.assertEqual(len(response.context["pending_groups"]), 1)
        self.assertEqual(response.context["pending_groups"][0]["total"], Decimal("110.00"))
