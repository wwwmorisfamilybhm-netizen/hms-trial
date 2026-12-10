"""Admission state transitions. All mutations lock the stay before related records."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from patients.models import NurseTask, ClinicalOrder
from .models import Admission, Ward, Bed, BedStay, AuditEvent, CARE_STATES


def role(user):
    value = getattr(getattr(user, 'profile', None), 'designation', '')
    return 'opd_assistant' if value == 'nurse' else value


def is_admin(user):
    return user.is_superuser or role(user) == 'admin'


def require_assistant(user):
    if role(user) != 'opd_assistant':
        raise PermissionDenied


def require_doctor(user, admission):
    if role(user) != 'doctor' or admission.doctor_id != user.pk or not user.is_active:
        raise PermissionDenied


def require_care(admission):
    if admission.status not in CARE_STATES:
        raise ValidationError('This stay is not open for care.')


def event(admission, actor, action, **details):
    return AuditEvent.objects.create(admission=admission, actor=actor, action=action, details=details)


def require_state(admission, *states):
    if admission.status not in states:
        raise ValidationError('The admission has changed. Refresh before continuing.')


@transaction.atomic
def allocate_bed(admission, bed_id, actor, reason=''):
    require_assistant(actor)
    admission = Admission.objects.select_for_update().get(pk=admission.pk)
    require_state(admission, 'awaiting_bed', *CARE_STATES)
    bed = Bed.objects.select_for_update().select_related('ward').get(pk=bed_id)
    ward = Ward.objects.select_for_update().get(pk=bed.ward_id)
    if not bed.is_active or not ward.is_active or bed.state != 'available' or bed.stays.filter(ended_at__isnull=True).exists():
        raise ValidationError('This bed is no longer available.')
    previous = admission.bed_stays.filter(ended_at__isnull=True).first()
    if previous and not reason.strip():
        raise ValidationError('Record a reason for the transfer.')
    now = timezone.now()
    if previous:
        previous.ended_at = now
        previous.save(update_fields=['ended_at'])
        Bed.objects.filter(pk=previous.bed_id).update(state='cleaning')
    BedStay.objects.create(admission=admission, bed=bed, actor=actor, reason=reason.strip() or 'Admission', started_at=now)
    if admission.status == 'awaiting_bed':
        admission.status = 'admitted'
        admission.admitted_at = now
        admission.save(update_fields=['status', 'admitted_at'])
    event(admission, actor, 'bed_transferred' if previous else 'bed_assigned', bed=str(bed), reason=reason)
    return admission


@transaction.atomic
def transition(admission, actor, action, data):
    admission = Admission.objects.select_for_update().get(pk=admission.pk)
    now = timezone.now()
    reason = data.get('reason', '').strip()
    if action in ('approve', 'reject', 'approve_discharge', 'reject_discharge', 'revoke_discharge'):
        require_doctor(actor, admission)
    else:
        require_assistant(actor)
    if action == 'approve':
        require_state(admission, 'requested')
        admission.status = 'awaiting_bed'
        admission.approved_at, admission.approved_by = now, actor
    elif action == 'reject':
        require_state(admission, 'requested')
        if not reason:
            raise ValidationError('Record the rejection reason.')
        admission.status = 'rejected'
    elif action == 'cancel':
        require_state(admission, 'requested', 'awaiting_bed')
        if not reason:
            raise ValidationError('Record the cancellation reason.')
        admission.status = 'cancelled'
    elif action == 'request_discharge':
        require_state(admission, 'admitted')
        admission.status = 'discharge_requested'
    elif action == 'approve_discharge':
        require_state(admission, 'discharge_requested')
        for field in ('discharge_summary', 'discharge_advice', 'follow_up'):
            value = data.get(field, '').strip()
            if not value:
                raise ValidationError('Complete the discharge summary, advice and follow-up (or state none).')
            setattr(admission, field, value)
        admission.discharge_approved_at, admission.discharge_approved_by = now, actor
        admission.status = 'discharge_approved'
    elif action in ('reject_discharge', 'revoke_discharge'):
        require_state(admission, 'discharge_requested' if action == 'reject_discharge' else 'discharge_approved')
        if not reason:
            raise ValidationError('Record a reason.')
        admission.status = 'admitted' if action == 'reject_discharge' else 'discharge_requested'
        admission.discharge_approved_at = None
        admission.discharge_approved_by = None
    elif action == 'depart':
        require_state(admission, 'discharge_approved')
        if admission.tasks.filter(status__in=['pending', 'in_progress']).exists():
            raise ValidationError('Resolve each open task, or record its follow-up disposition, before departure.')
        checks = {k: data.get(k) == 'on' for k in ('instructions', 'documents', 'belongings', 'pending_work')}
        if not all(checks.values()):
            raise ValidationError('Complete the departure checklist.')
        admission.departure_checklist = checks
        admission.departure_notes = data.get('departure_notes', '').strip()
        if ClinicalOrder.objects.filter(consultation__admission=admission).exclude(status__in=['Completed', 'Cancelled']).exists() and not admission.departure_notes:
            raise ValidationError('Record the follow-up plan for pending services.')
        admission.status, admission.discharged_at = 'discharged', now
        current = admission.bed_stays.filter(ended_at__isnull=True).first()
        if current:
            current.ended_at = now
            current.save(update_fields=['ended_at'])
            Bed.objects.filter(pk=current.bed_id).update(state='cleaning')
    else:
        raise ValidationError('Unknown action.')
    admission.save()
    event(admission, actor, action, reason=reason, status=admission.status,
          summary=admission.discharge_summary if action == 'approve_discharge' else '',
          advice=admission.discharge_advice if action == 'approve_discharge' else '',
          follow_up=admission.follow_up if action == 'approve_discharge' else '')
    return admission


@transaction.atomic
def update_task(admission, actor, data):
    require_assistant(actor)
    admission = Admission.objects.select_for_update().get(pk=admission.pk)
    require_care(admission)
    task = admission.tasks.select_for_update().get(pk=data.get('task'))
    if task.status in ('done', 'cancelled'):
        raise ValidationError('This task is already closed.')
    status = data.get('status')
    outcome = data.get('outcome', '').strip()
    if status not in ('assign', 'in_progress', 'done', 'cancelled', 'follow_up'):
        raise ValidationError('Choose a valid task action.')
    if status in ('done', 'cancelled', 'follow_up') and not outcome:
        raise ValidationError('Record the outcome, cancellation reason, or follow-up owner and plan.')
    if 'assigned_to' in data:
        from .forms import assistants
        selected = data.get('assigned_to')
        if selected:
            assignee = assistants().filter(pk=selected).first()
            if not assignee:
                raise ValidationError('Choose an active OPD Assistant.')
            task.assigned_to = assignee
        else:
            task.assigned_to = None
    if status != 'assign':
        task.status = 'cancelled' if status == 'follow_up' else status
    if outcome:
        task.outcome = ('Follow-up: ' if status == 'follow_up' else '') + outcome
    if status != 'assign':
        task.assigned_to = task.assigned_to or actor
    if status in ('done', 'cancelled', 'follow_up'):
        task.completed_by, task.completed_at = actor, timezone.now()
    task.save()
    if status == 'done':
        from core.nursing import sync_order_from_task
        sync_order_from_task(task, actor)
    event(admission, actor, 'task_updated', task=task.pk, status=status, outcome=task.outcome)
