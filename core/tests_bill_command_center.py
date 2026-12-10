"""Bill Command Center patient totals and expandable charge details."""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import UserProfile
from patients.models import (
    BatchAllocation, ClinicalOrder, ConsultationSession, Medicine, MedicineBatch,
    Patient, PatientBill, PharmacyIssue, PharmacyIssueLine, PrescriptionItem,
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


class BillCommandCenterFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cashier = User.objects.create_user(username="filter_cashier")
        cls.cashier.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        cls.cashier.profile.save(update_fields=["designation"])
        cls.patient = Patient.objects.create(first_name="Anita", last_name="Rao", uhid="FILTER-1")
        cls.other = Patient.objects.create(first_name="Bejoy", last_name="Nair", uhid="FILTER-2")

        cls.pending_service = PatientBill.objects.create(
            patient=cls.patient, source=PatientBill.Source.SERVICE,
            description="X-ray", amount=Decimal("200.00"), discount=Decimal("50.00"),
        )
        cls.pending_registration = PatientBill.objects.create(
            patient=cls.other, source=PatientBill.Source.REGISTRATION,
            description="Registration fee", amount=Decimal("40.00"),
        )
        cls.paid_small = PatientBill.objects.create(
            patient=cls.patient, source=PatientBill.Source.DOCTOR,
            description="Consultation", amount=Decimal("100.00"),
            status=PatientBill.Status.PAID, paid_at=timezone.now(),
            payment_method=PatientBill.PaymentMethod.CASH,
        )
        cls.paid_large = PatientBill.objects.create(
            patient=cls.other, source=PatientBill.Source.REGISTRATION,
            description="Registration paid", amount=Decimal("300.00"),
            status=PatientBill.Status.PAID, paid_at=timezone.now(),
            payment_method=PatientBill.PaymentMethod.UPI,
        )
        cls.paid_old = PatientBill.objects.create(
            patient=cls.patient, source=PatientBill.Source.DOCTOR,
            description="Old collection", amount=Decimal("900.00"),
            status=PatientBill.Status.PAID,
            paid_at=timezone.now() - timedelta(days=5),
            payment_method=PatientBill.PaymentMethod.CARD,
        )

    def get(self, **params):
        self.client.force_login(self.cashier)
        return self.client.get(reverse("bill_command_center"), params)

    def test_kpi_totals_and_distinct_patient_count(self):
        response = self.get()
        kpi = response.context["kpi"]
        self.assertEqual(kpi["pending_total"], Decimal("190.00"))
        self.assertEqual(kpi["pending_count"], 2)
        self.assertEqual(kpi["pending_patients"], 2)
        self.assertEqual(kpi["open_bills"], kpi["pending_count"])

    def test_kpi_respects_source_filter(self):
        response = self.get(source="registration")
        kpi = response.context["kpi"]
        self.assertEqual(kpi["pending_total"], Decimal("40.00"))
        self.assertEqual(kpi["pending_count"], 1)
        self.assertEqual(kpi["pending_patients"], 1)

    def test_status_paid_hides_pending_groups(self):
        response = self.get(status="paid")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["pending_groups"], [])
        self.assertEqual(response.context["pending_bills"], [])
        self.assertGreater(len(response.context["paid_bills"]), 0)

    def test_status_pending_hides_paid_bills(self):
        response = self.get(status="pending")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["paid_bills"]), 0)
        self.assertEqual(len(response.context["pending_groups"]), 2)

    def test_source_filter_narrows_results(self):
        response = self.get(source="registration")
        pending_sources = {
            bill.source
            for group in response.context["pending_groups"]
            for bill in group["bills"]
        }
        self.assertEqual(pending_sources, {PatientBill.Source.REGISTRATION})
        paid_sources = {bill.source for bill in response.context["paid_bills"]}
        self.assertEqual(paid_sources, {PatientBill.Source.REGISTRATION})

    def test_amount_low_sort_orders_paid_ascending(self):
        response = self.get(sort="amount_low")
        amounts = [bill.amount for bill in response.context["paid_bills"]]
        self.assertEqual(amounts, sorted(amounts))

    def test_invalid_date_falls_back_to_default(self):
        response = self.get(date_from="not-a-date")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["filters"]["date_from"], "")
        self.assertEqual(response.context["kpi"]["pending_count"], 2)

    def test_payment_mix_counts_only_today_and_has_cash(self):
        # An old paid bill must not leak into today's mix.
        response = self.get()
        mix = {row["method"]: row for row in response.context["payment_mix"]}
        self.assertIn("cash", mix)
        self.assertEqual(mix["cash"]["total"], Decimal("100.00"))
        self.assertEqual(mix["cash"]["count"], 1)
        self.assertIn("upi", mix)
        self.assertEqual(mix["upi"]["total"], Decimal("300.00"))
        self.assertNotIn("card", mix)
        methods = [row["method"] for row in response.context["payment_mix"]]
        self.assertEqual(methods, [m for m in ["cash", "card", "upi", "credit", "other"] if m in methods])


class BillCommandCenterActiveBillTests(TestCase):
    """The counter must never open blank and its grid must add up."""

    @classmethod
    def setUpTestData(cls):
        cls.cashier = User.objects.create_user(username="active_cashier")
        cls.cashier.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        cls.cashier.profile.save(update_fields=["designation"])
        cls.patient = Patient.objects.create(first_name="Deepa", last_name="Menon", uhid="ACTIVE-1")
        cls.visit = ConsultationSession.objects.create(patient=cls.patient, visit_token="ACT-VISIT")

        cls.service_bill = PatientBill.objects.create(
            patient=cls.patient, consultation=cls.visit, source=PatientBill.Source.SERVICE,
            description="Lab panel", amount=Decimal("300.00"), discount=Decimal("25.00"),
        )
        for name, price in (("CBC", "120.00"), ("LFT", "180.00")):
            ClinicalOrder.objects.create(
                consultation=cls.visit, bill=cls.service_bill, name=name, price=Decimal(price),
            )

        cls.pharmacy_bill = PatientBill.objects.create(
            patient=cls.patient, consultation=cls.visit, source=PatientBill.Source.PHARMACY,
            description="Pharmacy", amount=Decimal("100.00"),
        )
        issue = PharmacyIssue.objects.create(
            consultation=cls.visit, bill=cls.pharmacy_bill, request_key=uuid4(), created_by=cls.cashier,
        )
        medicine = Medicine.objects.create(name="Azithromycin", pack_size=10)
        rx = PrescriptionItem.objects.create(
            consultation=cls.visit, medicine=medicine, medicine_name=medicine.name,
        )
        PharmacyIssueLine.objects.create(
            issue=issue, prescription=rx, medicine=medicine, quantity=4,
            unit_price=Decimal("25.00"), medicine_name=medicine.name,
        )

    def get(self, **params):
        self.client.force_login(self.cashier)
        return self.client.get(reverse("bill_command_center"), params)

    def test_opens_on_first_pending_patient_without_selection(self):
        response = self.get()
        active = response.context["active"]
        self.assertIsNotNone(active["group"])
        self.assertEqual(active["group"]["patient"], self.patient)
        self.assertEqual(active["total"], Decimal("375.00"))
        self.assertContains(response, "Deepa Menon")

    def test_explicit_patient_selects_that_patient(self):
        other = Patient.objects.create(first_name="Zoya", last_name="Ali", uhid="ACTIVE-2")
        PatientBill.objects.create(
            patient=other, source=PatientBill.Source.REGISTRATION,
            description="Registration", amount=Decimal("40.00"),
        )
        response = self.get(patient=other.pk)
        self.assertEqual(response.context["active"]["group"]["patient"], other)

    def test_service_lines_come_from_clinical_orders(self):
        response = self.get()
        names = [line["name"] for line in response.context["active"]["lines"]]
        self.assertIn("CBC", names)
        self.assertIn("LFT", names)
        self.assertIn("Azithromycin", names)
        self.assertEqual(len(response.context["active"]["lines"]), 3)

    def test_active_totals_are_subtotal_minus_discount(self):
        active = self.get().context["active"]
        self.assertEqual(active["subtotal"], Decimal("400.00"))
        self.assertEqual(active["discount"], Decimal("25.00"))
        self.assertEqual(active["total"], Decimal("375.00"))
        self.assertEqual(active["bill_count"], 2)

    def test_unreconciled_lines_collapse_to_single_bill_line(self):
        # Repricing the bill after the order snapshot would make the per-line
        # arithmetic lie, so the grid must fall back to one charged line.
        PatientBill.objects.filter(pk=self.service_bill.pk).update(amount=Decimal("999.00"))
        line = self.get().context["active"]["lines"][0]
        self.assertEqual(line["name"], "Lab panel")
        self.assertEqual(line["gross"], Decimal("999.00"))

    def test_paid_filter_shows_no_active_bill(self):
        response = self.get(status="paid")
        self.assertIsNone(response.context["active"]["group"])
        self.assertContains(response, "bc-blank")

    def test_no_pending_bills_shows_blank_not_search_prompt(self):
        PatientBill.objects.filter(status=PatientBill.Status.PENDING).update(
            status=PatientBill.Status.PAID, paid_at=timezone.now(),
        )
        response = self.get()
        self.assertIsNone(response.context["active"]["group"])


class BillCommandCenterCollectTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.cashier = User.objects.create_user(username="collect_cashier")
        cls.cashier.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        cls.cashier.profile.save(update_fields=["designation"])
        cls.patient = Patient.objects.create(first_name="Rekha", last_name="Pillai", uhid="COLLECT-1")
        cls.visit = ConsultationSession.objects.create(patient=cls.patient, visit_token="PAY-VISIT")

    def setUp(self):
        self.bill_a = PatientBill.objects.create(
            patient=self.patient, consultation=self.visit, source=PatientBill.Source.DOCTOR,
            description="Consultation", amount=Decimal("500.00"),
        )
        self.bill_b = PatientBill.objects.create(
            patient=self.patient, consultation=self.visit, source=PatientBill.Source.SERVICE,
            description="Dressing", amount=Decimal("250.00"),
        )

    def test_collect_pays_every_pending_bill_for_the_patient(self):
        self.client.force_login(self.cashier)
        response = self.client.post(
            reverse("bill_command_collect"),
            {"patient": self.patient.pk, "payment_method": "upi", "payment_reference": "UPI-77"},
        )
        self.assertRedirects(
            response, reverse("visit_billing_slip", args=[self.visit.pk]),
            fetch_redirect_response=False,
        )
        for bill in (self.bill_a, self.bill_b):
            bill.refresh_from_db()
            self.assertEqual(bill.status, PatientBill.Status.PAID)
            self.assertEqual(bill.payment_method, "upi")
            self.assertEqual(bill.payment_reference, "UPI-77")
            self.assertEqual(bill.paid_by, self.cashier)
        # Both bills share one payment group: one counter transaction.
        self.assertEqual(self.bill_a.payment_group, self.bill_b.payment_group)

    def test_collect_with_nothing_pending_redirects_without_charging(self):
        PatientBill.objects.filter(patient=self.patient).update(
            status=PatientBill.Status.PAID, paid_at=timezone.now(),
        )
        self.client.force_login(self.cashier)
        response = self.client.post(
            reverse("bill_command_collect"),
            {"patient": self.patient.pk, "payment_method": "cash"},
        )
        self.assertRedirects(
            response, reverse("bill_command_center"), fetch_redirect_response=False,
        )
        self.assertEqual(
            PatientBill.objects.filter(status=PatientBill.Status.PAID).count(), 2,
        )

    def test_unknown_payment_method_falls_back_to_cash(self):
        self.client.force_login(self.cashier)
        self.client.post(
            reverse("bill_command_collect"),
            {"patient": self.patient.pk, "payment_method": "bitcoin"},
        )
        self.bill_a.refresh_from_db()
        self.assertEqual(self.bill_a.payment_method, "cash")

    def test_other_roles_cannot_collect(self):
        doctor = User.objects.create_user(username="collect_doctor")
        doctor.profile.designation = UserProfile.Designation.DOCTOR
        doctor.profile.save(update_fields=["designation"])
        self.client.force_login(doctor)
        response = self.client.post(
            reverse("bill_command_collect"),
            {"patient": self.patient.pk, "payment_method": "cash"},
        )
        self.assertNotEqual(response.status_code, 200)
        self.bill_a.refresh_from_db()
        self.assertEqual(self.bill_a.status, PatientBill.Status.PENDING)

    def test_anonymous_is_sent_to_login(self):
        response = self.client.post(
            reverse("bill_command_collect"),
            {"patient": self.patient.pk, "payment_method": "cash"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])



class BillCommandCenterRailTests(TestCase):
    """The counter collapses the sidebar to an icon rail by default."""

    @classmethod
    def setUpTestData(cls):
        cls.cashier = User.objects.create_user(username="rail_cashier")
        cls.cashier.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        cls.cashier.profile.save(update_fields=["designation"])

    def test_counter_renders_collapsed_with_a_toggle(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("bill_command_center"))
        self.assertContains(response, 'class="bc-focus"')
        self.assertContains(response, 'id="bcRailToggle"')
        self.assertContains(response, 'aria-controls="appSidebar"')

    def test_calendar_uses_a_compact_rail_tile_when_collapsed(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("bill_command_center"))
        html = response.content.decode()
        # The full month calendar plus the compact today tile that replaces
        # it in the 68px rail (billing_command_center.css hides .side-calendar
        # under body.bc-focus); both sit above the profile/logout tile.
        self.assertIn("data-sidebar-calendar", html)
        self.assertIn("data-cal-rail", html)
        self.assertLess(html.index("data-cal-rail"), html.index("rd-side-profile"))

    def test_toggle_prefers_the_stored_choice_before_paint(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("bill_command_center"))
        # The inline restore runs above the sidebar so an expanded operator
        # never sees the rail flash on first paint.
        html = response.content.decode()
        self.assertLess(
            html.index("hms.bc.sidebar"), html.index('id="appSidebar"'),
        )

    def test_other_pages_keep_their_sidebar(self):
        self.client.force_login(self.cashier)
        response = self.client.get(reverse("reception_dashboard"))
        self.assertNotContains(response, 'class="bc-focus"')
        self.assertNotContains(response, 'id="bcRailToggle"')


class BillCommandCenterLineRemovalTests(TestCase):
    """Remove/clear one pending charge line from the counter's active bill."""

    def setUp(self):
        self.cashier = User.objects.create_user(username="remove_cashier")
        self.cashier.profile.designation = UserProfile.Designation.REGISTRATION_DESK
        self.cashier.profile.save(update_fields=["designation"])
        self.patient = Patient.objects.create(first_name="Rem", last_name="Oval", uhid="REMOVE-1")
        self.visit = ConsultationSession.objects.create(
            patient=self.patient, visit_token="REMOVE-VISIT", status=ConsultationSession.Status.IN_PROGRESS,
        )
        self.client.force_login(self.cashier)

    def _service(self, status="Ordered", amount="100.00", name="Blood test"):
        bill = PatientBill.objects.create(
            patient=self.patient, consultation=self.visit, source=PatientBill.Source.SERVICE,
            description=name, amount=Decimal(amount),
        )
        order = ClinicalOrder.objects.create(
            consultation=self.visit, bill=bill, name=name,
            price=Decimal(amount), status=status,
        )
        return bill, order

    def _pharmacy_line(self, *, quantity=8, unit_price="10.00", batch_reserved=False, status=None):
        medicine = Medicine.objects.create(name=f"Med {unit_price}-{quantity}", pack_size=10)
        rx = PrescriptionItem.objects.create(
            consultation=self.visit, medicine=medicine, medicine_name=medicine.name,
            prescribed_quantity=20, reserved_quantity=quantity if batch_reserved else 0,
            released_at=timezone.now(),
        )
        batch = None
        if batch_reserved:
            batch = MedicineBatch.objects.create(
                medicine=medicine, batch_number=f"B-{medicine.pk}",
                expiry_date=timezone.localdate() + timedelta(days=30),
                supplier="S", invoice_reference="INV-1",
                purchase_cost=Decimal("5.00"), selling_price=Decimal(unit_price),
                on_hand=quantity, reserved=quantity,
            )
        return medicine, rx, batch

    def _post_remove(self, kind, pk):
        return self.client.post(reverse("bill_command_remove_line"), {
            "kind": kind, "line_id": pk, "patient": self.patient.pk,
        })

    def test_active_bill_shows_remove_and_clear_controls(self):
        self._service()
        response = self.client.get(reverse("bill_command_center"), {"patient": self.patient.pk})
        self.assertContains(response, "bc-remove-btn")
        self.assertContains(response, "Clear all charges")
        self.assertContains(response, "data-confirm=")

    def test_remove_service_charge_cancels_order_and_bill(self):
        bill, order = self._service()
        response = self._post_remove("service", order.pk)
        self.assertRedirects(
            response, f"{reverse('bill_command_center')}?patient={self.patient.pk}",
            fetch_redirect_response=False,
        )
        bill.refresh_from_db(); order.refresh_from_db()
        self.assertEqual(bill.status, PatientBill.Status.CANCELLED)
        self.assertEqual(order.status, "Cancelled")

    def test_started_service_cannot_be_removed(self):
        bill, order = self._service(status="In Progress")
        self._post_remove("service", order.pk)
        bill.refresh_from_db(); order.refresh_from_db()
        self.assertEqual(bill.status, PatientBill.Status.PENDING)
        self.assertEqual(order.status, "In Progress")

    def test_remove_medicine_line_releases_reservation_and_cancels_last_line(self):
        medicine, rx, batch = self._pharmacy_line(batch_reserved=True)
        bill = PatientBill.objects.create(
            patient=self.patient, consultation=self.visit, source=PatientBill.Source.PHARMACY,
            description="Pharmacy", amount=Decimal("80.00"),
        )
        issue = PharmacyIssue.objects.create(
            consultation=self.visit, bill=bill, request_key=uuid4(), created_by=self.cashier,
        )
        line = PharmacyIssueLine.objects.create(
            issue=issue, prescription=rx, medicine=medicine, quantity=8,
            unit_price=Decimal("10.00"), medicine_name=medicine.name,
        )
        BatchAllocation.objects.create(line=line, batch=batch, quantity=8)
        self._post_remove("pharmacy", line.pk)
        batch.refresh_from_db(); rx.refresh_from_db(); bill.refresh_from_db(); issue.refresh_from_db()
        self.assertEqual((batch.reserved, rx.reserved_quantity), (0, 0))
        self.assertFalse(PharmacyIssueLine.objects.filter(pk=line.pk).exists())
        self.assertEqual(bill.status, PatientBill.Status.CANCELLED)
        self.assertEqual(issue.status, PharmacyIssue.Status.CANCELLED)

    def test_remove_one_medicine_line_reprices_remaining_bill(self):
        med1, rx1, _ = self._pharmacy_line(quantity=8, unit_price="10.00")
        med2, rx2, _ = self._pharmacy_line(quantity=2, unit_price="50.00")
        bill = PatientBill.objects.create(
            patient=self.patient, consultation=self.visit, source=PatientBill.Source.PHARMACY,
            description="Pharmacy", amount=Decimal("180.00"),
        )
        issue = PharmacyIssue.objects.create(
            consultation=self.visit, bill=bill, request_key=uuid4(), created_by=self.cashier,
        )
        line1 = PharmacyIssueLine.objects.create(
            issue=issue, prescription=rx1, medicine=med1, quantity=8,
            unit_price=Decimal("10.00"), medicine_name=med1.name,
        )
        PharmacyIssueLine.objects.create(
            issue=issue, prescription=rx2, medicine=med2, quantity=2,
            unit_price=Decimal("50.00"), medicine_name=med2.name,
        )
        self._post_remove("pharmacy", line1.pk)
        bill.refresh_from_db(); issue.refresh_from_db()
        self.assertEqual(bill.status, PatientBill.Status.PENDING)
        self.assertEqual(bill.amount, Decimal("100.00"))
        self.assertEqual(issue.status, PharmacyIssue.Status.AWAITING_PAYMENT)
        self.assertEqual(issue.lines.count(), 1)

    def test_remove_fee_bill_and_paid_bill_guards(self):
        fee = PatientBill.objects.create(
            patient=self.patient, source=PatientBill.Source.REGISTRATION,
            description="Registration fee", amount=Decimal("30.00"),
        )
        self._post_remove("bill", fee.pk)
        fee.refresh_from_db()
        self.assertEqual(fee.status, PatientBill.Status.CANCELLED)

        paid = PatientBill.objects.create(
            patient=self.patient, source=PatientBill.Source.DOCTOR,
            description="Paid consult", amount=Decimal("15.00"),
            status=PatientBill.Status.PAID, paid_at=timezone.now(),
            payment_method=PatientBill.PaymentMethod.CASH,
        )
        self._post_remove("bill", paid.pk)
        paid.refresh_from_db()
        self.assertEqual(paid.status, PatientBill.Status.PAID)

    def test_clear_patient_removes_removable_and_keeps_dispensed(self):
        service_bill, order = self._service()
        fee = PatientBill.objects.create(
            patient=self.patient, source=PatientBill.Source.REGISTRATION,
            description="Registration fee", amount=Decimal("30.00"),
        )
        medicine, rx, _ = self._pharmacy_line(quantity=1, unit_price="80.00")
        dispensed_bill = PatientBill.objects.create(
            patient=self.patient, consultation=self.visit, source=PatientBill.Source.PHARMACY,
            description="Pharmacy handed over", amount=Decimal("80.00"),
        )
        issue = PharmacyIssue.objects.create(
            consultation=self.visit, bill=dispensed_bill, request_key=uuid4(),
            created_by=self.cashier, status=PharmacyIssue.Status.DISPENSED,
        )
        PharmacyIssueLine.objects.create(
            issue=issue, prescription=rx, medicine=medicine, quantity=1,
            unit_price=Decimal("80.00"), medicine_name=medicine.name,
        )
        response = self.client.post(
            reverse("bill_command_clear"), {"patient": self.patient.pk}, follow=True,
        )
        self.assertContains(response, "Cleared 2 charges")
        self.assertContains(response, "Kept:")
        service_bill.refresh_from_db(); order.refresh_from_db()
        fee.refresh_from_db(); dispensed_bill.refresh_from_db()
        self.assertEqual(service_bill.status, PatientBill.Status.CANCELLED)
        self.assertEqual(order.status, "Cancelled")
        self.assertEqual(fee.status, PatientBill.Status.CANCELLED)
        self.assertEqual(dispensed_bill.status, PatientBill.Status.PENDING)

    def _unpriced_rx(self, name, **kwargs):
        # The counter queue only shows released prescriptions from completed visits.
        visit = ConsultationSession.objects.create(
            patient=self.patient, visit_token=f"RX-{name[:10]}",
            status=ConsultationSession.Status.COMPLETED,
        )
        return PrescriptionItem.objects.create(
            consultation=visit, medicine_name=name, released_at=timezone.now(), **kwargs,
        )

    def test_remove_unpriced_prescription_line_clears_it_from_counter(self):
        rx = self._unpriced_rx("Paracetamol 500 mg", prescribed_quantity=15, reserved_quantity=0)
        response = self.client.get(
            reverse("bill_command_center"), {"patient": self.patient.pk},
        )
        self.assertContains(response, "Paracetamol 500 mg")
        self.assertContains(response, "bc-remove-btn")
        self._post_remove("unpriced", rx.pk)
        rx.refresh_from_db()
        self.assertEqual(rx.dispense_status, "cancelled")
        response = self.client.get(
            reverse("bill_command_center"), {"patient": self.patient.pk},
        )
        self.assertNotIn(
            self.patient.pk,
            [group["patient"].pk for group in response.context["pending_groups"]],
        )

    def test_reserved_prescription_balance_cannot_be_removed_as_unpriced(self):
        rx = self._unpriced_rx("Reserved medicine", prescribed_quantity=10, reserved_quantity=3)
        self._post_remove("unpriced", rx.pk)
        rx.refresh_from_db()
        self.assertNotEqual(rx.dispense_status, "cancelled")

    def test_clear_removes_unpriced_prescription_without_any_bill(self):
        rx = self._unpriced_rx("Stuck paracetamol", prescribed_quantity=15, reserved_quantity=0)
        response = self.client.post(
            reverse("bill_command_clear"), {"patient": self.patient.pk}, follow=True,
        )
        self.assertContains(response, "Cleared 1 charge")
        rx.refresh_from_db()
        self.assertEqual(rx.dispense_status, "cancelled")

    def test_remove_line_requires_post_and_registration_desk(self):
        bill, order = self._service()
        self.assertEqual(self.client.get(reverse("bill_command_remove_line")).status_code, 405)
        doctor = User.objects.create_user(username="remove_doctor")
        doctor.profile.designation = UserProfile.Designation.DOCTOR
        doctor.profile.save(update_fields=["designation"])
        self.client.force_login(doctor)
        self._post_remove("service", order.pk)
        bill.refresh_from_db(); order.refresh_from_db()
        self.assertEqual(bill.status, PatientBill.Status.PENDING)
        self.assertEqual(order.status, "Ordered")
