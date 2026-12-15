"""Build display-ready visit history for the consultation page."""
from django.utils import timezone

EXAM_LABELS = {
    "gpe": "General physical",
    "general": "General",
    "cvs": "Cardiovascular",
    "respiratory": "Respiratory",
    "abdomen": "Abdomen",
    "cns": "CNS",
}


def _is_blank(value):
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, dict, set)):
        return not value
    return False


def _labels(items):
    """Flatten a JSONField list of strings or legacy dicts into clean labels."""
    labels = []
    for item in (items or []):
        if isinstance(item, dict):
            label = item.get("text") or item.get("name") or item.get("desc") or ""
        else:
            label = item
        if not _is_blank(label):
            labels.append(str(label).strip())
    return labels


def _format_exam_value(value):
    if isinstance(value, (list, tuple)):
        return ", ".join(str(part).strip() for part in value if not _is_blank(part))
    if isinstance(value, dict):
        return "; ".join(
            f"{key}: {nested}"
            for key, nested in value.items()
            if not _is_blank(nested)
        )
    return str(value)


def _exam_rows(examination):
    rows = []
    for key, value in (examination or {}).items():
        if _is_blank(value):
            continue
        formatted = _format_exam_value(value).strip()
        if not formatted:
            continue
        rows.append({
            "label": EXAM_LABELS.get(key) or str(key).replace("_", " ").title(),
            "value": formatted,
        })
    return rows


def _medicine_rows(visit):
    rows = []
    for item in visit.prescriptions.all():
        rows.append({
            "name": item.medicine_name,
            "regimen": " · ".join(
                part for part in (
                    item.dose, item.route, item.frequency, item.duration,
                ) if part
            ),
            "quantity": item.prescribed_quantity,
            "instructions": item.instructions,
        })
    return rows


def _order_rows(visit):
    return [
        {
            "label": f"{order.get_order_type_display()}: {order.name}",
            "status": order.status,
            "result": order.result_summary,
        }
        for order in visit.orders.all()
    ]


def _doctor_label(visit):
    if not visit.doctor_id:
        return "Doctor not recorded"
    name = visit.doctor.get_full_name() or visit.doctor.username
    return f"Dr. {name}"


def _time_label(local):
    return local.strftime("%I:%M %p").lstrip("0")


def _visit_entry(visit, local):
    if visit.follow_up_date:
        follow_up = visit.follow_up_date.strftime("%d %b %Y")
    else:
        follow_up = visit.follow_up_after or ""
    return {
        "pk": visit.pk,
        "time_label": _time_label(local),
        "doctor": _doctor_label(visit),
        "token": visit.visit_token or "—",
        "type": visit.get_visit_type_display(),
        "primary": visit.diagnosis_primary or "No diagnosis recorded",
        "icd": visit.diagnosis_primary_icd or "",
        "secondary": _labels(visit.diagnosis_secondary),
        "clinical_note": visit.clinical_note,
        "exam": _exam_rows(visit.examination),
        "plan": visit.treatment_plan,
        "advice": visit.special_advice,
        "education": _labels(visit.patient_education),
        "medicines": _medicine_rows(visit),
        "orders": _order_rows(visit),
        "follow_up": follow_up,
    }


def build_visit_history(visits):
    """Group completed consultations into newest-first date groups.

    Returns a list of:
      {
        "date": datetime.date,
        "date_label": "15 Dec 2026",
        "visits": [
          {
            "pk", "time_label", "doctor", "token", "type",
            "primary", "icd", "secondary": [str],
            "clinical_note", "exam": [{"label", "value"}],
            "plan", "advice", "education": [str],
            "medicines": [{"name", "regimen", "quantity", "instructions"}],
            "orders": [{"label", "status", "result"}],
            "follow_up",
          }, ...
        ],
      }
    """
    groups = []
    current_key = None
    current_group = None
    for visit in visits:
        local = timezone.localtime(visit.created_at)
        date_key = local.date().isoformat()
        if date_key != current_key:
            current_group = {
                "date": local.date(),
                "date_label": local.strftime("%d %b %Y"),
                "visits": [],
            }
            groups.append(current_group)
            current_key = date_key
        current_group["visits"].append(_visit_entry(visit, local))
    return groups
