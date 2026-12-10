import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import IntegrityError, transaction, close_old_connections, connections
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from appointments.models import Appointment
from patients.models import Patient, NurseTask, ConsultationSession, ClinicalOrder, PatientBill, DiagnosticReport, ServiceDepartment
from .models import Admission, Ward, Bed, BedStay, Observation, CareNote, Handover, AuditEvent
from . import services


def staff(name, role):
    user = get_user_model().objects.create_user(username=name, password='test-password')
    user.profile.designation = role
    user.profile.save()
    return user


class InpatientTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.assistant = staff('ip-assistant', 'opd_assistant')
        cls.receiver = staff('ip-receiver', 'opd_assistant')
        cls.doctor = staff('ip-doctor', 'doctor')
        cls.other_doctor = staff('ip-other-doctor', 'doctor')
        cls.cashier = staff('ip-cashier', 'registration_desk')
        cls.admin = staff('ip-admin', 'admin')
        cls.patient = Patient.objects.create(first_name='Synthetic', last_name='Inpatient', uhid='IP-TEST-001')
        cls.ward = Ward.objects.create(name='Test ward')
        cls.bed = Bed.objects.create(ward=cls.ward, name='01')
        cls.second_bed = Bed.objects.create(ward=cls.ward, name='02')

    def admission(self, admitted=False):
        obj = Admission.objects.create(patient=self.patient, doctor=self.doctor, created_by=self.assistant, reason='Test admission')
        if admitted:
            services.transition(obj, self.doctor, 'approve', {})
            obj = services.allocate_bed(obj, self.bed.pk, self.assistant)
        return obj

    def post_action(self, admission, action, user=None, **data):
        self.client.force_login(user or self.assistant)
        return self.client.post(reverse('inpatient_action', args=[admission.pk]), {'request_key': str(uuid.uuid4()), 'action': action, **data})

    def test_all_screens_render_with_empty_and_populated_data(self):
        self.client.force_login(self.assistant)
        for url in ['opd_inpatient_dashboard', 'inpatient_admissions', 'inpatient_beds', 'inpatient_tasks', 'inpatient_handovers', 'inpatient_discharges', 'inpatient_new']:
            self.assertEqual(self.client.get(reverse(url)).status_code, 200, url)
        admission = self.admission(True)
        for tab in ['overview', 'care', 'tasks', 'orders', 'handover', 'discharge']:
            response = self.client.get(reverse('inpatient_detail', args=[admission.pk]), {'tab': tab})
            self.assertEqual(response.status_code, 200, tab)
            self.assertContains(response, admission.number)
        self.assertContains(self.client.get(reverse('opd_inpatient_dashboard')), 'Synthetic Inpatient')

    def test_direct_admission_and_duplicate_submission(self):
        self.client.force_login(self.assistant)
        data = {'patient': self.patient.pk, 'doctor': self.doctor.pk, 'reason': 'Admission', 'request_key': str(uuid.uuid4())}
        first = self.client.post(reverse('inpatient_new'), data)
        self.assertEqual(first.status_code, 302)
        second = self.client.post(reverse('inpatient_new'), data)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(Admission.objects.count(), 1)

    def test_doctor_referral_and_cross_patient_rejected(self):
        source = ConsultationSession.objects.create(patient=self.patient, doctor=self.doctor)
        self.client.force_login(self.doctor)
        data = {'patient': self.patient.pk, 'source_consultation': source.pk, 'doctor': self.doctor.pk, 'reason': 'Admit', 'request_key': str(uuid.uuid4())}
        response = self.client.post(reverse('inpatient_new'), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Admission.objects.get().status, 'awaiting_bed')
        self.client.force_login(self.other_doctor)
        self.assertEqual(self.client.get(reverse('inpatient_new'), {'consultation': source.pk}).status_code, 403)

    def test_approval_permissions_and_state(self):
        admission = self.admission()
        for actor in [self.assistant, self.admin, self.other_doctor]:
            with self.assertRaises(PermissionDenied):
                services.transition(admission, actor, 'approve', {})
        with self.assertRaises(ValidationError):
            services.allocate_bed(admission, self.bed.pk, self.assistant)
        services.transition(admission, self.doctor, 'approve', {})
        admission.refresh_from_db()
        self.assertEqual(admission.status, 'awaiting_bed')

    def test_transfer_releases_previous_bed_for_cleaning(self):
        admission = self.admission(True)
        with self.assertRaises(ValidationError):
            services.allocate_bed(admission, self.second_bed.pk, self.assistant)
        services.allocate_bed(admission, self.second_bed.pk, self.assistant, 'Ward move')
        self.bed.refresh_from_db()
        self.assertEqual(self.bed.state, 'cleaning')
        self.assertEqual(admission.bed_stays.filter(ended_at__isnull=True).get().bed_id, self.second_bed.pk)
        self.client.force_login(self.assistant)
        self.client.post(reverse('inpatient_bed_clean', args=[self.bed.pk]))
        self.bed.refresh_from_db()
        self.assertEqual(self.bed.state, 'available')

    def test_open_stay_and_occupancy_constraints(self):
        admission = self.admission(True)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Admission.objects.create(patient=self.patient, doctor=self.doctor, created_by=self.assistant, reason='Duplicate')
        with self.assertRaises(IntegrityError), transaction.atomic():
            BedStay.objects.create(admission=admission, bed=self.bed, actor=self.assistant, reason='Duplicate')
        self.bed.state = 'blocked'
        with self.assertRaises(ValidationError):
            self.bed.full_clean()
        self.ward.is_active = False
        with self.assertRaises(ValidationError):
            self.ward.full_clean()

    def test_care_observation_correction_and_idempotency(self):
        admission = self.admission(True)
        key = str(uuid.uuid4())
        data = {'observed_at': timezone.now().isoformat(), 'pulse': 80, 'request_key': key}
        self.post_action(admission, 'observation', **data)
        self.post_action(admission, 'observation', **data)
        self.assertEqual(admission.observations.count(), 1)
        original = admission.observations.get()
        self.post_action(admission, 'observation', observed_at=original.observed_at.isoformat(), pulse=82, correction=original.pk, correction_reason='Transcription correction')
        self.assertEqual(admission.observations.count(), 2)
        original.refresh_from_db()
        self.assertEqual(original.pulse, 80)
        self.assertEqual(original.correction.pulse, 82)
        self.post_action(admission, 'observation', observed_at=timezone.now().isoformat(), spo2=200)
        self.assertEqual(admission.observations.count(), 2)

    def test_note_corrections_retain_original(self):
        admission = self.admission(True)
        self.post_action(admission, 'note', text='Original note')
        original = admission.notes.get()
        self.post_action(admission, 'note', text='Corrected note', correction=original.pk, correction_reason='Clarification')
        self.assertEqual(admission.notes.count(), 2)
        original.refresh_from_db()
        self.assertEqual(original.text, 'Original note')
        self.assertEqual(original.correction.text, 'Corrected note')

    def test_handover_snapshot_and_acknowledgement(self):
        admission = self.admission(True)
        task = NurseTask.objects.create(patient=self.patient, admission=admission, title='Check vitals')
        self.post_action(admission, 'handover', recipient=self.receiver.pk, summary='Stable overnight', next_actions='Repeat observations')
        handover = admission.handovers.get()
        task.title = 'Changed later'
        task.save()
        self.assertEqual(handover.snapshot['tasks'], ['Check vitals'])
        self.assertEqual(self.post_action(admission, 'acknowledge', handover=handover.pk).status_code, 404)
        self.post_action(admission, 'acknowledge', user=self.receiver, handover=handover.pk)
        handover.refresh_from_db()
        self.assertIsNotNone(handover.acknowledged_at)
        self.assertEqual(self.client.get(reverse('inpatient_print', args=[admission.pk, 'handover']), {'handover': handover.pk}).status_code, 200)

    def test_discharge_requires_approval_and_task_disposition_but_not_payment(self):
        admission = self.admission(True)
        task = NurseTask.objects.create(patient=self.patient, admission=admission, title='Follow-up task')
        consultation = ConsultationSession.objects.create(patient=self.patient, doctor=self.doctor, admission=admission)
        PatientBill.objects.create(patient=self.patient, consultation=consultation, source='service', amount=100, description='Unpaid service')
        checks = {key: 'on' for key in ['instructions', 'documents', 'belongings', 'pending_work']}
        with self.assertRaises(ValidationError):
            services.transition(admission, self.assistant, 'depart', checks)
        services.transition(admission, self.assistant, 'request_discharge', {})
        services.transition(admission, self.doctor, 'approve_discharge', {'discharge_summary': 'Summary', 'discharge_advice': 'Advice', 'follow_up': 'Review'})
        with self.assertRaises(ValidationError):
            services.transition(admission, self.assistant, 'depart', checks)
        services.update_task(admission, self.assistant, {'task': task.pk, 'status': 'follow_up', 'outcome': 'Receiver to arrange follow-up tomorrow'})
        services.transition(admission, self.assistant, 'depart', checks)
        admission.refresh_from_db()
        self.assertEqual(admission.status, 'discharged')
        self.assertFalse(admission.bed_stays.filter(ended_at__isnull=True).exists())
        self.assertEqual(PatientBill.objects.get().status, 'pending')
        self.client.force_login(self.assistant)
        self.assertEqual(self.client.get(reverse('inpatient_print', args=[admission.pk, 'discharge'])).status_code, 200)
        self.assertEqual(self.post_action(admission, 'note', text='Late note').status_code, 302)
        self.assertEqual(admission.notes.count(), 0)
        second = self.admission()
        self.assertNotEqual(second.pk, admission.pk)
        self.assertEqual(second.tasks.count(), 0)

    def test_consultation_links_to_stay_and_never_opd_appointment(self):
        admission = self.admission(True)
        appointment = Appointment.objects.create(patient=self.patient, doctor=self.doctor, date=timezone.localdate(), start_time='12:00', reason='OPD')
        self.client.force_login(self.doctor)
        page = self.client.get(reverse('doctor_consultation'), {'patient': self.patient.pk, 'admission': admission.pk})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'data-admission-id="{admission.pk}"')
        response = self.client.post(reverse('save_consultation'), json.dumps({'patient_id': self.patient.pk, 'admission_id': admission.pk, 'action': 'save_draft', 'clinical_note': 'Inpatient review'}), content_type='application/json')
        self.assertEqual(response.status_code, 200, response.content)
        consultation = ConsultationSession.objects.get(pk=response.json()['id'])
        self.assertEqual(consultation.admission_id, admission.pk)
        self.assertIsNone(consultation.appointment_id)
        appointment.refresh_from_db()
        self.assertEqual(appointment.status, Appointment.Status.SCHEDULED)
        self.assertFalse(PatientBill.objects.filter(consultation=consultation, source__in=['registration', 'appointment']).exists())
        self.client.force_login(self.assistant)
        self.assertNotIn(consultation, [r['consultation'] for r in self.client.get(reverse('opd_assistant_dashboard')).context['page_obj']])

    def test_consultation_rejects_wrong_patient_stay_and_doctor(self):
        admission = self.admission(True)
        consultation = ConsultationSession.objects.create(patient=self.patient, admission=admission, doctor=self.doctor)
        self.client.force_login(self.other_doctor)
        response = self.client.post(reverse('save_consultation'), json.dumps({'patient_id': self.patient.pk, 'consultation_id': consultation.pk, 'action': 'save_draft'}), content_type='application/json')
        self.assertEqual(response.status_code, 403)
        self.client.force_login(self.doctor)
        opd = ConsultationSession.objects.create(patient=self.patient, doctor=self.doctor)
        response = self.client.post(reverse('save_consultation'), json.dumps({'patient_id': self.patient.pk, 'consultation_id': opd.pk, 'admission_id': admission.pk}), content_type='application/json')
        self.assertEqual(response.status_code, 400)

    def test_clinical_change_invalidates_discharge_approval(self):
        admission = self.admission(True)
        services.transition(admission, self.assistant, 'request_discharge', {})
        services.transition(admission, self.doctor, 'approve_discharge', {'discharge_summary': 'Summary', 'discharge_advice': 'Advice', 'follow_up': 'Review'})
        self.client.force_login(self.doctor)
        response = self.client.post(reverse('save_consultation'), json.dumps({'patient_id': self.patient.pk, 'admission_id': admission.pk, 'action': 'save_draft'}), content_type='application/json')
        self.assertEqual(response.status_code, 200)
        admission.refresh_from_db()
        self.assertEqual(admission.status, 'discharge_requested')
        self.assertIsNone(admission.discharge_approved_at)

    def test_opd_task_views_exclude_inpatient_tasks(self):
        admission = self.admission(True)
        task = NurseTask.objects.create(patient=self.patient, admission=admission, title='Inpatient exclusive task')
        self.client.force_login(self.assistant)
        for name in ['nurse_tasks', 'nurse_handover']:
            self.assertNotContains(self.client.get(reverse(name)), task.title)
        self.assertEqual(self.client.post(reverse('nurse_task_update', args=[task.pk]), {'status': 'done'}).status_code, 403)

    def test_role_access_and_counselling_report_privacy(self):
        admission = self.admission(True)
        consultation = ConsultationSession.objects.create(patient=self.patient, admission=admission, doctor=self.doctor)
        department = ServiceDepartment.objects.get(slug='counselling')
        order = ClinicalOrder.objects.create(consultation=consultation, department=department, name='Counselling')
        DiagnosticReport.objects.create(patient=self.patient, order=order, title='Private counselling report', published_at=timezone.now())
        self.client.force_login(self.assistant)
        self.assertNotContains(self.client.get(reverse('inpatient_detail', args=[admission.pk]), {'tab': 'orders'}), 'Private counselling report')
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get(reverse('inpatient_detail', args=[admission.pk])).status_code, 403)
        self.assertEqual(self.post_action(admission, 'approve', user=self.admin).status_code, 403)
        self.client.force_login(self.other_doctor)
        self.assertEqual(self.client.get(reverse('inpatient_detail', args=[admission.pk])).status_code, 404)

    def test_closed_stay_cannot_open_doctor_editor(self):
        admission = self.admission()
        services.transition(admission, self.doctor, 'reject', {'reason': 'Not indicated'})
        self.client.force_login(self.doctor)
        response = self.client.get(reverse('doctor_consultation'), {'patient': self.patient.pk, 'admission': admission.pk})
        self.assertEqual(response.status_code, 403)

    def test_task_reassignment_and_order_link(self):
        admission = self.admission(True)
        consultation = ConsultationSession.objects.create(patient=self.patient, admission=admission, doctor=self.doctor)
        order = ClinicalOrder.objects.create(consultation=consultation, name='Laboratory test', order_type='laboratory')
        from core.nursing import ensure_task_for_order
        task = ensure_task_for_order(order, self.doctor)
        self.assertEqual(task.admission_id, admission.pk)
        services.update_task(admission, self.assistant, {'task': task.pk, 'status': 'assign', 'assigned_to': self.receiver.pk})
        task.refresh_from_db()
        self.assertEqual(task.assigned_to_id, self.receiver.pk)
        self.assertEqual(task.status, 'pending')
        services.update_task(admission, self.receiver, {'task': task.pk, 'status': 'done', 'outcome': 'Collected'})
        order.refresh_from_db()
        self.assertEqual(order.operational_details['specimen_status'], 'collected')

    def test_revocation_and_pending_services_require_follow_up(self):
        admission = self.admission(True)
        consultation = ConsultationSession.objects.create(patient=self.patient, admission=admission, doctor=self.doctor)
        ClinicalOrder.objects.create(consultation=consultation, name='Pending result')
        approval = {'discharge_summary': 'Summary', 'discharge_advice': 'Advice', 'follow_up': 'Review'}
        checks = {key: 'on' for key in ['instructions', 'documents', 'belongings', 'pending_work']}
        services.transition(admission, self.assistant, 'request_discharge', {})
        services.transition(admission, self.doctor, 'approve_discharge', approval)
        with self.assertRaises(ValidationError):
            services.transition(admission, self.assistant, 'depart', checks)
        services.transition(admission, self.doctor, 'revoke_discharge', {'reason': 'Revise advice'})
        with self.assertRaises(ValidationError):
            services.transition(admission, self.assistant, 'depart', checks)
        services.transition(admission, self.doctor, 'approve_discharge', approval)
        services.transition(admission, self.assistant, 'depart', {**checks, 'departure_notes': 'Doctor to review pending result tomorrow'})
        admission.refresh_from_db()
        self.assertEqual(admission.status, 'discharged')


class BedConcurrencyTests(TransactionTestCase):
    def test_two_admissions_cannot_take_same_bed(self):
        assistant = staff('concurrent-assistant', 'opd_assistant')
        doctor = staff('concurrent-doctor', 'doctor')
        ward = Ward.objects.create(name='Concurrent ward')
        bed = Bed.objects.create(ward=ward, name='01')
        admissions = []
        for index in range(2):
            patient = Patient.objects.create(first_name=f'Synthetic {index}', uhid=f'CONCURRENT-{index}')
            admissions.append(Admission.objects.create(patient=patient, doctor=doctor, created_by=assistant, reason='Test', status='awaiting_bed'))
        def allocate(pk):
            close_old_connections()
            try:
                services.allocate_bed(Admission.objects.get(pk=pk), bed.pk, assistant)
                return True
            except ValidationError:
                return False
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(allocate, [a.pk for a in admissions]))
        self.assertEqual(sorted(result), [False, True])
        self.assertEqual(BedStay.objects.filter(bed=bed, ended_at__isnull=True).count(), 1)
