"""Consultation charge rate reaches service and pharmacy billing."""

import json
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.consultation_pricing import charged_amount
from core.models import UserProfile
from core.operations import pay_bills, reserve_issue
from patients.models import (
    ClinicalOrder, ConsultationSession, Medicine, MedicineBatch, Patient,
    PatientBill, PrescriptionItem,
)


User = get_user_model()


def staff(name, role):
    user = User.objects.create_user(username=name)
    user.profile.designation = role
    user.profile.save(update_fields=["designation"])
    return user


class ConsultationPricingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.doctor = staff("charge_doctor", UserProfile.Designation.DOCTOR)
        cls.pharmacist = staff("charge_pharmacist", UserProfile.Designation.PHARMACY)
        cls.cashier = staff("charge_cashier", UserProfile.Designation.REGISTRATION_DESK)
        cls.patient = Patient.objects.create(first_name="Charge", uhid="CHARGE-01")
        cls.visit = ConsultationSession.objects.create(
            patient=cls.patient, doctor=cls.doctor, visit_token="CHARGE-VISIT",
        )

    def save_rate(self, mode, percent="100", orders=None):
        self.client.force_login(self.doctor)
        payload = {
            "patient_id": self.patient.pk, "consultation_id": self.visit.pk,
            "action": "save_draft", "charge_mode": mode,
            "custom_charge_percent": percent,
        }
        if orders is not None:
            payload["orders"] = orders
        return self.client.post(
            reverse("save_consultation"), data=json.dumps(payload),
            content_type="application/json",
        )

    def test_default_and_exact_fraction_rounding(self):
        self.assertEqual(self.visit.charge_mode, "c")
        self.assertEqual(charged_amount(Decimal("1000.00"), self.visit), Decimal("1000.00"))
        self.visit.charge_mode = "c3"
        self.assertEqual(charged_amount(Decimal("1000.00"), self.visit), Decimal("333.33"))
        self.visit.charge_mode = "c4"
        self.assertEqual(charged_amount(Decimal("101.00"), self.visit), Decimal("25.25"))
        self.client.force_login(self.doctor)
        page = self.client.get(reverse("doctor_consultation") + f"?patient={self.patient.pk}")
        self.assertContains(page, 'data-lab-charge-mode="c"')
        self.assertContains(page, 'data-radiology-charge-mode="c"')
        self.assertContains(page, 'data-procedures-charge-mode="c"')
        self.assertContains(page, 'data-prescription-charge-mode="c"')
        self.assertContains(page, 'data-charge-option="c3"', count=4)

    def test_service_rate_updates_pending_bill_and_billing_desk(self):
        rows = [{"name": "Lab test", "order_type": "laboratory", "price": "1000.00"}]
        self.assertEqual(self.save_rate("c3", orders=rows).status_code, 200)
        self.visit.refresh_from_db()
        order = ClinicalOrder.objects.get(consultation=self.visit)
        bill = order.bill
        self.assertEqual(bill.amount, Decimal("1000.00"))
        self.assertEqual(bill.amount_due, Decimal("333.33"))

        self.client.force_login(self.cashier)
        desk = self.client.get(reverse("visit_billing", args=[self.visit.pk]))
        self.assertEqual(desk.status_code, 200)
        self.assertContains(desk, "333.33")

        self.assertEqual(self.save_rate("custom", "40", orders=rows).status_code, 200)
        bill.refresh_from_db()
        self.assertEqual(bill.amount_due, Decimal("400.00"))
        self.assertEqual(PatientBill.objects.filter(consultation=self.visit, source=PatientBill.Source.SERVICE).count(), 1)

        pay_bills(user=self.cashier, bills=[bill])
        self.assertEqual(self.save_rate("c4", orders=rows).status_code, 200)
        bill.refresh_from_db()
        self.assertEqual(bill.amount_due, Decimal("400.00"))
        self.assertEqual(bill.status, PatientBill.Status.PAID)

    def test_pharmacy_issues_use_rate_at_preparation_and_keep_snapshot(self):
        medicine = Medicine.objects.create(name="Rate medicine", pack_size=10)
        MedicineBatch.objects.create(
            medicine=medicine, batch_number="RATE", expiry_date=timezone.localdate() + timedelta(days=20),
            supplier="Supplier", invoice_reference="INV", purchase_cost=Decimal("1"),
            selling_price=Decimal("10"), on_hand=20,
        )
        rx = PrescriptionItem.objects.create(
            consultation=self.visit, medicine=medicine, medicine_name=medicine.name,
            prescribed_quantity=10, released_at=timezone.now(),
        )
        self.assertEqual(self.save_rate("c2").status_code, 200)
        self.visit.refresh_from_db()
        first = reserve_issue(
            user=self.pharmacist, consultation=self.visit,
            entries=[{"prescription_id": rx.pk, "medicine_id": medicine.pk, "quantity": 5}], request_key=uuid4(),
        )
        self.assertEqual(first.bill.amount, Decimal("50.00"))
        self.assertEqual(first.bill.amount_due, Decimal("25.00"))

        self.assertEqual(self.save_rate("custom", "40").status_code, 200)
        self.visit.refresh_from_db()
        first.bill.refresh_from_db()
        self.assertEqual(first.bill.amount_due, Decimal("25.00"))
        second = reserve_issue(
            user=self.pharmacist, consultation=self.visit,
            entries=[{"prescription_id": rx.pk, "medicine_id": medicine.pk, "quantity": 5}], request_key=uuid4(),
        )
        self.assertEqual(second.bill.amount_due, Decimal("20.00"))
        self.client.force_login(self.cashier)
        self.assertContains(self.client.get(reverse("visit_billing", args=[self.visit.pk])), "20.00")

    def test_categories_charge_independently(self):
        rows = [
            {"name": "CBC", "order_type": "laboratory", "price": "100.00"},
            {"name": "X-Ray", "order_type": "radiology", "price": "100.00"},
            {"name": "Dressing", "order_type": "other", "price": "100.00"},
        ]
        self.client.force_login(self.doctor)
        response = self.client.post(
            reverse("save_consultation"),
            data=json.dumps({
                "patient_id": self.patient.pk, "consultation_id": self.visit.pk,
                "action": "save_draft",
                "lab_charge_mode": "c2", "lab_custom_charge_percent": "100",
                "radiology_charge_mode": "c4", "radiology_custom_charge_percent": "100",
                "procedures_charge_mode": "custom", "procedures_custom_charge_percent": "40",
                "prescription_charge_mode": "c3", "prescription_custom_charge_percent": "100",
                "orders": rows,
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.visit.refresh_from_db()
        self.assertEqual(self.visit.lab_charge_mode, "c2")
        self.assertEqual(self.visit.radiology_charge_mode, "c4")
        self.assertEqual(self.visit.procedures_charge_mode, "custom")
        self.assertEqual(self.visit.prescription_charge_mode, "c3")
        amounts = {
            order.order_type: order.bill.amount_due
            for order in ClinicalOrder.objects.filter(consultation=self.visit)
        }
        self.assertEqual(amounts["laboratory"], Decimal("50.00"))
        self.assertEqual(amounts["radiology"], Decimal("25.00"))
        self.assertEqual(amounts["other"], Decimal("40.00"))

    def test_invalid_percentage_does_not_change_rate_or_charges(self):
        rows = [{"name": "Lab test", "order_type": "laboratory", "price": "100.00"}]
        self.assertEqual(self.save_rate("c2", orders=rows).status_code, 200)
        bill = ClinicalOrder.objects.get(consultation=self.visit).bill
        self.assertEqual(self.save_rate("custom", "101", orders=rows).status_code, 400)
        self.assertEqual(self.save_rate("custom", "40.001", orders=rows).status_code, 400)
        self.visit.refresh_from_db()
        bill.refresh_from_db()
        self.assertEqual(self.visit.charge_mode, "c2")
        self.assertEqual(bill.amount_due, Decimal("50.00"))
