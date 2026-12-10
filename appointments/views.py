from datetime import date, datetime, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from core.operations import (
    appointment_pre_visit_bills,
    designation as user_designation,
    is_admin,
    pay_bills,
)
from patients.models import Patient, PatientBill

from core.models import available_doctor_accounts, doctor_display_name

from . import schedule
from .forms import AppointmentDeskForm
from .models import Appointment


def _parse_int(value):
    value = (value or "").strip()
    return int(value) if value.isdigit() else None


def _parse_day(value, fallback=None):
    text = (value or "").strip()
    if not text:
        return fallback or timezone.localdate()
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return fallback or timezone.localdate()


def _parse_time(value):
    text = (value or "").strip()
    if not text:
        return None
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text).time()
    except ValueError:
        return None


def _can_collect_payments(user):
    return is_admin(user) or user_designation(user) == "registration_desk"


def _default_payment_method(patient):
    value = (patient.payment_type or "").strip()
    if value in PatientBill.PaymentMethod.values:
        return value
    if value == Patient.PaymentType.PENDING:
        return PatientBill.PaymentMethod.CREDIT
    return PatientBill.PaymentMethod.CASH


def _appointment_board_context(doctor, day, *, appointment=None, selected_time=None):
    """Build the token-board context shared by the page and the JSON endpoint."""
    from patients.models import ConsultationTimingSettings

    from .schedule import next_token_number, schedule_slots, suggest_slot

    slot_minutes = ConsultationTimingSettings.current().slot_minutes or 15
    slots = []
    selected = None
    next_token = None
    selected_token = None
    if doctor is not None:
        selected = suggest_slot(
            doctor,
            day,
            current_appointment=appointment,
            preferred_time=selected_time,
        )
        slots = schedule_slots(
            doctor,
            day,
            current_appointment=appointment,
            selected_time=selected,
        )
        next_token = next_token_number(doctor, day)
        if (
            appointment is not None
            and appointment.pk
            and appointment.doctor_id == doctor.pk
            and appointment.date == day
            and appointment.token_number
        ):
            selected_token = appointment.token_number
        else:
            selected_token = next_token

    return {
        "doctor": doctor,
        "day": day,
        "slots": slots,
        "selected_time": selected,
        "selected_time_display": (
            selected.strftime("%I:%M %p").lstrip("0") if selected else ""
        ),
        "next_token": next_token,
        "selected_token": selected_token,
        "slot_minutes": slot_minutes,
    }


@login_required(login_url="login")
def appointment_slots(request):
    """Return the doctor/date token board HTML for the appointment desk."""
    appointment = None
    appointment_id = _parse_int(request.GET.get("appointment"))
    if appointment_id:
        appointment = Appointment.objects.filter(pk=appointment_id).first()

    doctor = available_doctor_accounts().filter(pk=_parse_int(request.GET.get("doctor"))).first()
    day = _parse_day(
        request.GET.get("date"), appointment.date if appointment else None
    )
    preferred_time = _parse_time(request.GET.get("selected_time"))

    board = _appointment_board_context(
        doctor,
        day,
        appointment=appointment,
        selected_time=preferred_time,
    )
    html = render_to_string(
        "core/registration_wizard/_token_board.html", board, request=request
    )
    return JsonResponse({
        "ok": True,
        "html": html,
        "selected_time": board["selected_time"].strftime("%H:%M") if board["selected_time"] else "",
        "next_token": board["next_token"],
        "selected_token": board["selected_token"],
        "slot_minutes": board["slot_minutes"],
    })


@login_required(login_url="login")
def appointment_list(request):
    """Appointment desk: patient search for instant booking + appointment history."""
    date_str = request.GET.get("date", "")
    query = (request.GET.get("q") or "").strip()
    status_filter = request.GET.get("status", "")
    doctor_filter = request.GET.get("doctor", "")

    # With a search term the history spans every date; without one it shows
    # the day schedule (defaults to today).
    if query:
        selected = None
        base = (
            Appointment.objects.filter(
                Q(patient__first_name__icontains=query)
                | Q(patient__last_name__icontains=query)
                | Q(patient__uhid__icontains=query)
                | Q(patient__phone__icontains=query)
                | Q(doctor__first_name__icontains=query)
                | Q(doctor__last_name__icontains=query)
            )
            .select_related("patient", "doctor")
            .order_by("-date", "start_time")[:100]
        )
    else:
        try:
            selected = (
                datetime.strptime(date_str, "%Y-%m-%d").date() if date_str else date.today()
            )
        except ValueError:
            selected = date.today()
        base = Appointment.objects.filter(date=selected).select_related("patient", "doctor")

    appointments = list(base)
    stats = {
        "total": len(appointments),
        "scheduled": sum(a.status == Appointment.Status.SCHEDULED for a in appointments),
        "completed": sum(a.status == Appointment.Status.COMPLETED for a in appointments),
        "cancelled": sum(
            a.status in (Appointment.Status.CANCELLED, Appointment.Status.NO_SHOW)
            for a in appointments
        ),
    }
    if status_filter:
        appointments = [a for a in appointments if a.status == status_filter]
    if doctor_filter:
        appointments = [a for a in appointments if str(a.doctor_id) == doctor_filter]

    nav = {"q": query, "status": status_filter, "doctor": doctor_filter}
    context = {
        "appointments": appointments,
        "search_mode": bool(query),
        "query": query,
        "status_filter": status_filter,
        "doctor_filter": doctor_filter,
        "selected_date": selected,
        "prev_date": (selected - timedelta(days=1)) if selected else None,
        "next_date": (selected + timedelta(days=1)) if selected else None,
        "is_today": selected == date.today(),
        "nav": nav,
        "stats": stats,
        "status_choices": Appointment.Status.choices,
        "doctors": available_doctor_accounts(),
        "can_manage_appointments": True,
    }
    return render(request, "appointments/appointment_list.html", context)


@login_required(login_url="login")
def appointment_patient_search(request):
    """JSON patient search used by the appointment desk booking panel."""
    query = (request.GET.get("q") or "").strip()
    if len(query) < 2:
        return JsonResponse({"results": []})

    matches = (
        Patient.objects.filter(
            Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
            | Q(second_name__icontains=query)
            | Q(uhid__icontains=query)
            | Q(phone__icontains=query)
        )
        .order_by("last_name", "first_name")[:8]
    )
    results = [
        {
            "pk": patient.pk,
            "name": patient.full_name,
            "uhid": patient.uhid,
            "age": patient.age or "",
            "gender": patient.get_gender_display(),
            "phone": patient.phone or "",
            "booking_url": f"{reverse('appointment_create')}?patient={patient.pk}",
        }
        for patient in matches
    ]
    return JsonResponse({"results": results})


@login_required(login_url="login")
def appointment_create(request):
    """Book a new appointment for a searched or selected patient."""
    initial = {}
    if request.GET.get("patient"):
        initial["patient"] = request.GET["patient"]
    if request.GET.get("doctor"):
        initial["doctor"] = request.GET["doctor"]

    if request.method == "POST":
        form = AppointmentDeskForm(request.POST)
        if form.is_valid():
            appointment = form.save(commit=False)
            try:
                schedule.save_with_token(appointment)
            except IntegrityError:
                form.add_error(
                    None,
                    "That appointment slot was just booked. "
                    "Please choose another slot.",
                )
            else:
                fee = form.cleaned_data.get("appointment_fee")
                if fee is None:
                    from patients.models import AppointmentFeeSettings

                    fee = AppointmentFeeSettings.current().net_due
                bill = PatientBill.objects.create(
                    patient=appointment.patient,
                    source=PatientBill.Source.APPOINTMENT,
                    appointment=appointment,
                    description=(
                        f"Appointment fee — {doctor_display_name(appointment.doctor)} on "
                        f"{appointment.date:%d %b %Y}"
                    ),
                    amount=fee,
                    created_by=request.user,
                )
                token_text = (
                    f"Token {appointment.token_number}. "
                    if appointment.token_number
                    else ""
                )
                messages.success(
                    request,
                    f"Appointment booked: {appointment.patient} with "
                    f"{doctor_display_name(appointment.doctor)} on {appointment.date} at "
                    f"{appointment.start_time:%H:%M}. "
                    f"{token_text}Bill created for ₹{fee}.",
                )
                if _can_collect_payments(request.user):
                    return redirect("appointment_payment", pk=appointment.pk)
                messages.info(
                    request,
                    f"Collect ₹{bill.amount_due} for this appointment at the billing counter.",
                )
                return redirect("appointment_list")
    else:
        form = AppointmentDeskForm(initial=initial)

    if form.is_bound:
        doctor = available_doctor_accounts().filter(pk=_parse_int(form.data.get("doctor"))).first()
        day = _parse_day(form.data.get("date"))
        selected_time = _parse_time(form.data.get("start_time"))
    else:
        doctor = available_doctor_accounts().filter(pk=_parse_int(form.initial.get("doctor"))).first()
        day = form.initial.get("date") or timezone.localdate()
        if not isinstance(day, date):
            day = _parse_day(str(day))
        selected_time = _parse_time(str(form.initial.get("start_time") or ""))

    board = _appointment_board_context(doctor, day, selected_time=selected_time)
    if not form.is_bound:
        if doctor is None:
            # Nothing to pick from until a doctor is chosen; avoid showing a
            # misleading time in the selected-slot strip.
            form.initial["start_time"] = ""
        else:
            target = board["selected_time"]
            if target is None and board["slots"]:
                target = board["slots"][0]["time"]
            if target is not None:
                form.initial["start_time"] = target
                board = _appointment_board_context(doctor, day, selected_time=target)

    dialog = (
        request.GET.get("dialog") == "1" or request.POST.get("dialog") == "1"
    )
    context = {
        "form": form,
        "title": "Book appointment",
        "board": board,
        "dialog": dialog,
    }
    template = (
        "appointments/_appointment_form_body.html" if dialog
        else "appointments/appointment_form.html"
    )
    return render(request, template, context)


@login_required(login_url="login")
def appointment_edit(request, pk):
    """Edit an existing appointment (re-uses the booking form)."""
    appointment = get_object_or_404(
        Appointment.objects.select_related("patient", "doctor"), pk=pk
    )
    if request.method == "POST":
        old_doctor_id = appointment.doctor_id
        old_date = appointment.date
        form = AppointmentDeskForm(request.POST, instance=appointment)
        if form.is_valid():
            doctor = form.cleaned_data.get("doctor")
            new_doctor_id = doctor.pk if doctor is not None else None
            reassign = (
                new_doctor_id != old_doctor_id
                or form.cleaned_data.get("date") != old_date
            )
            appointment = form.save(commit=False)
            if reassign:
                # Clear the old token before saving under the new doctor/day,
                # otherwise save() can collide with an existing token there.
                appointment.token_number = None
            try:
                schedule.save_with_token(appointment, reassign=reassign)
            except IntegrityError:
                form.add_error(
                    None,
                    "That appointment slot was just booked. "
                    "Please choose another slot.",
                )
            else:
                messages.success(
                    request,
                    f"Appointment updated: {appointment.patient} with "
                    f"{doctor_display_name(appointment.doctor)} on {appointment.date} at "
                    f"{appointment.start_time:%H:%M}.",
                )
                return redirect("appointment_list")
    else:
        form = AppointmentDeskForm(instance=appointment)

    if form.is_bound:
        doctor = available_doctor_accounts().filter(pk=_parse_int(form.data.get("doctor"))).first()
        day = _parse_day(form.data.get("date"), appointment.date)
        selected_time = _parse_time(form.data.get("start_time"))
    else:
        doctor = appointment.doctor
        day = appointment.date
        selected_time = appointment.start_time

    board_appointment = (
        appointment
        if doctor is not None
        and appointment.doctor_id == doctor.pk
        and appointment.date == day
        else None
    )
    board = _appointment_board_context(
        doctor,
        day,
        appointment=board_appointment,
        selected_time=selected_time,
    )
    context = {
        "form": form,
        "title": "Edit appointment",
        "submit_label": "Save changes",
        "board": board,
    }
    return render(request, "appointments/appointment_form.html", context)


@login_required(login_url="login")
def appointment_payment(request, pk):
    """Collect the appointment-fee bill immediately after booking."""
    appointment = get_object_or_404(
        Appointment.objects.select_related("patient", "doctor"), pk=pk
    )
    if not _can_collect_payments(request.user):
        messages.warning(
            request, "Payment can be collected at the Registration Desk."
        )
        return redirect("appointment_list")

    pending = list(
        appointment_pre_visit_bills(appointment)
        .filter(status=PatientBill.Status.PENDING)
        .select_related("patient", "created_by")
        .order_by("created_at", "pk")
    )
    payment_method = _default_payment_method(appointment.patient)
    context = {
        "appointment": appointment,
        "patient": appointment.patient,
        "bills": pending,
        "total_due": sum((bill.amount_due for bill in pending), Decimal("0")),
        "payment_methods": PatientBill.PaymentMethod.choices,
        "payment_method": payment_method,
        "paid_bills": None,
        "payment_complete": False,
        "total_paid": Decimal("0"),
        "error": "",
        "print_card_url": (
            reverse("patient_print_card", args=[appointment.patient.pk])
            + f"?appointment={appointment.pk}"
        ),
    }

    if request.method == "POST":
        method = request.POST.get("payment_method", "").strip()
        if method not in PatientBill.PaymentMethod.values:
            method = payment_method
        reference = request.POST.get("payment_reference", "").strip()
        context["payment_method"] = method

        if not pending:
            context["paid_bills"] = []
            context["payment_complete"] = True
            return render(request, "appointments/appointment_payment.html", context)

        try:
            _group, paid = pay_bills(
                user=request.user,
                bills=pending,
                payment_method=method,
                payment_reference=reference,
            )
        except (ValidationError, OperationalError, IntegrityError) as exc:
            detail = " ".join(exc.messages) if isinstance(exc, ValidationError) else ""
            context["error"] = (
                detail or "Payment could not be completed. Refresh and try again."
            )
            return render(request, "appointments/appointment_payment.html", context)

        total_paid = sum((bill.amount_due for bill in paid), Decimal("0"))
        context.update({
            "bills": [],
            "total_due": Decimal("0"),
            "paid_bills": paid,
            "payment_complete": True,
            "total_paid": total_paid,
        })
        messages.success(
            request,
            f"Collected ₹{total_paid:,.2f} from {appointment.patient.full_name}.",
        )
        return render(request, "appointments/appointment_payment.html", context)

    if not pending:
        context["paid_bills"] = []
        context["payment_complete"] = True
    return render(request, "appointments/appointment_payment.html", context)
