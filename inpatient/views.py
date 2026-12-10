import uuid
from decimal import Decimal
from functools import wraps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction, IntegrityError
from django.db.models import Q, Count, Max, Prefetch
from django.http import HttpResponseBadRequest, Http404
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from patients.models import Patient, ConsultationSession, ClinicalOrder, PatientBill, NurseTask
from .models import Admission, Ward, Bed, BedStay, Observation, CareNote, Handover, AuditEvent, CARE_STATES, OPEN_STATES
from .forms import AdmissionForm, ObservationForm, TaskForm, HandoverForm, doctors, assistants
from . import services


def access(view):
    @login_required(login_url='login')
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if services.role(request.user) not in ('opd_assistant', 'doctor', 'admin') and not services.is_admin(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return wrapped


def stays_for(user):
    qs = Admission.objects.select_related('patient', 'doctor', 'requested_ward', 'source_consultation').prefetch_related('bed_stays__bed__ward')
    if services.role(user) == 'doctor' and not services.is_admin(user):
        qs = qs.filter(doctor=user)
    return qs


def context(request, **kwargs):
    return {'inpatient_workspace': True, 'ip_assistant': services.role(request.user) == 'opd_assistant',
            'ip_doctor': services.role(request.user) == 'doctor', 'ip_admin': services.is_admin(request.user), **kwargs}


def list_url(request):
    query = request.GET.urlencode()
    return reverse('opd_inpatient_dashboard') + ('?' + query if query else '')


@access
def dashboard(request, section='patients'):
    if section == 'patients':
        section = request.GET.get('section', section)
    qs = stays_for(request.user)
    counts = {'admitted': qs.filter(status__in=CARE_STATES).count(), 'requested': qs.filter(status='requested').count(),
              'awaiting_bed': qs.filter(status='awaiting_bed').count(), 'discharge_approved': qs.filter(status='discharge_approved').count(),
              'overdue': NurseTask.objects.filter(admission__in=qs, status__in=['pending', 'in_progress'], due_at__lt=timezone.now()).count()}
    query = request.GET.get('q', '').strip()
    if query:
        term = Q(patient__first_name__icontains=query) | Q(patient__last_name__icontains=query) | Q(patient__second_name__icontains=query) | Q(patient__uhid__icontains=query)
        number = query.upper().removeprefix('IP-')
        if number.isdigit():
            term |= Q(pk=int(number))
        qs = qs.filter(term)
    status = request.GET.get('status', '')
    if status in Admission.Status.values:
        qs = qs.filter(status=status)
    elif status == 'history':
        qs = qs.filter(status__in=['discharged', 'rejected', 'cancelled'])
    elif section == 'admissions':
        qs = qs.filter(status__in=['requested', 'awaiting_bed'])
    elif section == 'discharges':
        qs = qs.filter(status__in=['discharge_requested', 'discharge_approved'])
    elif section == 'patients':
        qs = qs.filter(status__in=CARE_STATES)
    for key, field in [('ward', 'bed_stays__bed__ward_id'), ('doctor', 'doctor_id'), ('assistant', 'tasks__assigned_to_id')]:
        value = request.GET.get(key, '')
        if value.isdigit():
            qs = qs.filter(**{field: int(value), **({'bed_stays__ended_at__isnull': True} if key == 'ward' else {})})
    qs = qs.distinct().annotate(open_tasks=Count('tasks', filter=Q(tasks__status__in=['pending', 'in_progress']), distinct=True), latest_observation=Max('observations__observed_at')).order_by('-created_at', '-pk')
    rows = Paginator(qs, 30).get_page(request.GET.get('page'))
    tasks = NurseTask.objects.filter(admission__in=qs, status__in=['pending', 'in_progress']).select_related('admission__patient', 'assigned_to').order_by('due_at', 'pk')
    if request.GET.get('overdue'):
        tasks = tasks.filter(due_at__lt=timezone.now())
    handovers = Handover.objects.filter(admission__in=qs).select_related('admission__patient', 'author', 'recipient')
    beds = Bed.objects.select_related('ward').prefetch_related(Prefetch('stays', queryset=BedStay.objects.filter(ended_at__isnull=True).select_related('admission__patient'), to_attr='occupants'))
    return render(request, 'inpatient/dashboard.html', context(request, rows=rows, counts=counts, query=query, section=section,
        wards=Ward.objects.filter(is_active=True), doctors=doctors(), assistants=assistants(), statuses=Admission.Status.choices,
        tasks=Paginator(tasks, 30).get_page(request.GET.get('page')), handovers=Paginator(handovers, 30).get_page(request.GET.get('page')),
        beds=beds, return_url=list_url(request)))


@access
def new_admission(request):
    if services.role(request.user) not in ('opd_assistant', 'doctor'):
        raise PermissionDenied
    source = None
    source_id = request.GET.get('consultation') or request.POST.get('source_consultation')
    if source_id and not str(source_id).isdigit():
        raise Http404
    if source_id:
        source = get_object_or_404(ConsultationSession, pk=source_id, admission__isnull=True)
        if services.role(request.user) == 'doctor' and source.doctor_id != request.user.pk:
            raise PermissionDenied
    patient_id = source.patient_id if source else (request.GET.get('patient') or request.POST.get('patient'))
    if patient_id and not str(patient_id).isdigit():
        raise Http404
    patient = get_object_or_404(Patient, pk=patient_id) if patient_id else None
    query = request.GET.get('q', '').strip()
    matches = Patient.objects.none()
    if query:
        matches = Patient.objects.filter(Q(first_name__icontains=query) | Q(last_name__icontains=query) | Q(uhid__icontains=query) | Q(phone__icontains=query))[:30]
    initial = {'patient': patient, 'source_consultation': source, 'request_key': uuid.uuid4(), 'doctor': request.user if services.role(request.user) == 'doctor' else (source.doctor if source else None)}
    form = AdmissionForm(request.POST or None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                Patient.objects.select_for_update().get(pk=form.cleaned_data['patient'].pk)
                existing = Admission.objects.filter(request_key=form.cleaned_data['request_key']).first()
                if existing:
                    if existing.created_by_id != request.user.pk or existing.patient_id != patient.pk:
                        raise PermissionDenied
                    return redirect('inpatient_detail', pk=existing.pk)
                if Admission.objects.filter(patient=patient, status__in=services.Admission.Status.values).exclude(status__in=['discharged', 'rejected', 'cancelled']).exists():
                    raise ValidationError('This patient already has an open admission.')
                admission = form.save(commit=False)
                admission.created_by = request.user
                admission.request_key = form.cleaned_data['request_key']
                if services.role(request.user) == 'doctor':
                    if admission.doctor_id != request.user.pk:
                        raise ValidationError('Select yourself as the treating doctor to approve this request.')
                    admission.status, admission.approved_at, admission.approved_by = 'awaiting_bed', timezone.now(), request.user
                admission.save()
                services.event(admission, request.user, 'admission_requested', approved=bool(admission.approved_at))
            return redirect('inpatient_detail', pk=admission.pk)
        except (ValidationError, IntegrityError) as exc:
            form.add_error(None, '; '.join(exc.messages) if isinstance(exc, ValidationError) else 'An open admission already exists. Refresh the patient list.')
    return render(request, 'inpatient/new.html', context(request, form=form, patient=patient, matches=matches, query=query, section='admissions'))


@access
def detail(request, pk):
    admission = get_object_or_404(stays_for(request.user), pk=pk)
    tab = request.GET.get('tab', 'overview')
    if tab not in ('overview', 'care', 'tasks', 'orders', 'handover', 'discharge'):
        tab = 'overview'
    orders = ClinicalOrder.objects.filter(consultation__admission=admission).select_related('consultation', 'department')
    from core.operations_views import accessible_reports
    reports = accessible_reports(request.user).filter(order__consultation__admission=admission)
    bills = PatientBill.objects.filter(consultation__admission=admission).exclude(status='cancelled')
    other = PatientBill.objects.filter(patient=admission.patient, status='pending').exclude(consultation__admission=admission)
    observation_form = ObservationForm(initial={'observed_at': timezone.localtime().replace(second=0, microsecond=0)})
    correction = request.GET.get('correct_observation', '')
    if correction.isdigit():
        original = get_object_or_404(Observation, pk=correction, admission=admission)
        observation_form = ObservationForm(instance=original)
    return_url = request.GET.get('return', '')
    if not return_url.startswith(reverse('opd_inpatient_dashboard')):
        return_url = reverse('opd_inpatient_dashboard')
    return render(request, 'inpatient/detail.html', context(request, admission=admission, tab=tab, section='patients', request_key=uuid.uuid4(),
        observation_form=observation_form, task_form=TaskForm(), handover_form=HandoverForm(), correction=correction,
        note_correction=request.GET.get('correct_note', ''), observations=admission.observations.select_related('actor', 'correction_of'),
        notes=admission.notes.select_related('actor', 'correction_of'), latest=admission.observations.filter(correction__isnull=True).first(), tasks=admission.tasks.select_related('assigned_to'),
        handovers=admission.handovers.select_related('author', 'recipient'), orders=orders, reports=reports,
        consultations=admission.consultations.order_by('-created_at'),
        beds=Bed.objects.filter(is_active=True, ward__is_active=True, state='available').exclude(pk__in=BedStay.objects.filter(ended_at__isnull=True).values('bed_id')).select_related('ward'),
        pending_orders=orders.exclude(status__in=['Completed', 'Cancelled']),
        dues=sum((b.amount_due for b in bills if b.status == 'pending'), Decimal('0')), other_dues=sum((b.amount_due for b in other), Decimal('0')),
        bills=bills, return_url=return_url, doctors=doctors(), assistants=assistants()))


@access
@require_POST
def action(request, pk):
    admission = get_object_or_404(stays_for(request.user), pk=pk)
    action_name = request.POST.get('action', '')
    tab = request.POST.get('tab', 'overview')
    try:
        key = uuid.UUID(request.POST.get('request_key', ''))
    except (ValueError, TypeError, AttributeError):
        return HttpResponseBadRequest('Invalid submission key. Refresh the page.')
    try:
        with transaction.atomic():
            admission = Admission.objects.select_for_update().get(pk=admission.pk)
            prior = AuditEvent.objects.filter(request_key=key).first()
            if prior:
                if prior.admission_id != admission.pk or prior.actor_id != request.user.pk:
                    raise PermissionDenied
            else:
                if action_name == 'bed':
                    services.allocate_bed(admission, request.POST.get('bed'), request.user, request.POST.get('reason', ''))
                elif action_name == 'task_update':
                    services.update_task(admission, request.user, request.POST)
                elif action_name == 'reassign':
                    if not services.is_admin(request.user):
                        raise PermissionDenied
                    if not request.POST.get('reason', '').strip():
                        raise ValidationError('Record a reason for reassignment.')
                    if admission.status not in OPEN_STATES:
                        raise ValidationError('This admission is closed.')
                    doctor = get_object_or_404(doctors(), pk=request.POST.get('doctor'))
                    old = admission.doctor_id
                    admission.doctor = doctor
                    if admission.status == 'discharge_approved':
                        admission.status = 'discharge_requested'
                        admission.discharge_approved_at = None
                        admission.discharge_approved_by = None
                    admission.save()
                    services.event(admission, request.user, 'doctor_reassigned', previous=old, doctor=doctor.pk, reason=request.POST['reason'])
                elif action_name in ('observation', 'note', 'task', 'handover', 'acknowledge'):
                    services.require_assistant(request.user)
                    if action_name != 'acknowledge':
                        services.require_care(admission)
                    if action_name == 'observation':
                        form = ObservationForm(request.POST)
                        if not form.is_valid():
                            raise ValidationError(form.errors.as_text())
                        obj = form.save(commit=False)
                        obj.admission, obj.actor = admission, request.user
                        if request.POST.get('correction'):
                            obj.correction_of = get_object_or_404(Observation, pk=request.POST['correction'], admission=admission)
                        obj.full_clean()
                        obj.save()
                        services.event(admission, request.user, 'observation_recorded', observation=obj.pk, correction_of=obj.correction_of_id)
                    elif action_name == 'note':
                        text = request.POST.get('text', '').strip()
                        if not text:
                            raise ValidationError('Enter a note.')
                        original = get_object_or_404(CareNote, pk=request.POST['correction'], admission=admission) if request.POST.get('correction') else None
                        reason = request.POST.get('correction_reason', '').strip()
                        if original and not reason:
                            raise ValidationError('Give a correction reason.')
                        note = CareNote.objects.create(admission=admission, actor=request.user, text=text, correction_of=original, correction_reason=reason)
                        services.event(admission, request.user, 'note_recorded', note=note.pk, correction_of=note.correction_of_id)
                    elif action_name == 'task':
                        form = TaskForm(request.POST)
                        if not form.is_valid():
                            raise ValidationError(form.errors.as_text())
                        task = form.save(commit=False)
                        task.admission, task.patient, task.created_by = admission, admission.patient, request.user
                        task.save()
                        services.event(admission, request.user, 'task_created', task=task.pk)
                    elif action_name == 'handover':
                        form = HandoverForm(request.POST)
                        if not form.is_valid():
                            raise ValidationError(form.errors.as_text())
                        handover = form.save(commit=False)
                        if handover.recipient_id == request.user.pk:
                            raise ValidationError('Choose the incoming staff member.')
                        handover.admission, handover.author = admission, request.user
                        latest = admission.observations.filter(correction__isnull=True).first()
                        handover.snapshot = {'bed': str(admission.current_bed or '—'),
                            'observation': {f: str(getattr(latest, f)) if getattr(latest, f) is not None else '' for f in ObservationForm.Meta.fields if f != 'correction_reason'} if latest else {},
                            'tasks': list(admission.tasks.filter(status__in=['pending', 'in_progress']).values_list('title', flat=True)),
                            'services': list(ClinicalOrder.objects.filter(consultation__admission=admission).exclude(status__in=['Completed', 'Cancelled']).exclude(department__slug='counselling').values_list('name', flat=True))}
                        handover.save()
                        services.event(admission, request.user, 'handover_created', handover=handover.pk)
                    else:
                        handover = get_object_or_404(Handover, pk=request.POST.get('handover'), admission=admission, recipient=request.user)
                        if not handover.acknowledged_at:
                            handover.acknowledged_at = timezone.now()
                            handover.save(update_fields=['acknowledged_at'])
                            services.event(admission, request.user, 'handover_acknowledged', handover=handover.pk)
                else:
                    services.transition(admission, request.user, action_name, request.POST)
                AuditEvent.objects.create(admission=admission, actor=request.user, action='submission_recorded', request_key=key)
        messages.success(request, 'Saved.')
    except (ValidationError, IntegrityError, ValueError, TypeError, Bed.DoesNotExist, NurseTask.DoesNotExist) as exc:
        messages.error(request, '; '.join(exc.messages) if isinstance(exc, ValidationError) else 'This record changed or the selection is invalid. Refresh and try again.')
    return redirect(reverse('inpatient_detail', args=[pk]) + '?tab=' + (tab if tab in ('overview', 'care', 'tasks', 'orders', 'handover', 'discharge') else 'overview'))


@access
@require_POST
def clean_bed(request, pk):
    services.require_assistant(request.user)
    with transaction.atomic():
        bed = get_object_or_404(Bed.objects.select_for_update(), pk=pk)
        if bed.state == 'cleaning' and not bed.stays.filter(ended_at__isnull=True).exists():
            bed.state = 'available'
            bed.save(update_fields=['state'])
            stay = bed.stays.order_by('-ended_at').first()
            if stay:
                services.event(stay.admission, request.user, 'bed_cleaned', bed=str(bed))
    return redirect('inpatient_beds')


@access
def print_record(request, pk, kind):
    admission = get_object_or_404(stays_for(request.user), pk=pk)
    handover = None
    if kind == 'handover':
        handover = get_object_or_404(Handover, admission=admission, pk=request.GET.get('handover'))
    elif kind != 'discharge' or admission.status not in ('discharge_approved', 'discharged'):
        raise PermissionDenied
    return render(request, 'inpatient/print.html', {'admission': admission, 'handover': handover})
