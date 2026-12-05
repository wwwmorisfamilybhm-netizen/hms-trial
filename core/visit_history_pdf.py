"""Generate a completed consultation's clinical record without changing it."""

from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

import reportlab
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer
from django.utils import timezone


def _font_names():
    """ReportLab ships embeddable Vera fonts, so deployment needs no OS font."""
    font_dir = Path(reportlab.__file__).resolve().parent / "fonts"
    if "VisitVera" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("VisitVera", str(font_dir / "Vera.ttf")))
        pdfmetrics.registerFont(TTFont("VisitVeraBold", str(font_dir / "VeraBd.ttf")))
        pdfmetrics.registerFontFamily("VisitVera", normal="VisitVera", bold="VisitVeraBold")
    return "VisitVera", "VisitVeraBold"


def _text(value):
    if value is None or value == "":
        return "Not recorded"
    return escape(str(value)).replace("\n", "<br/>")


def _structured(value):
    if isinstance(value, dict):
        return "; ".join(f"{key}: {_structured(item)}" for key, item in value.items() if item not in (None, "", [], {})) or "Not recorded"
    if isinstance(value, (list, tuple)):
        return "; ".join(_structured(item) for item in value) or "Not recorded"
    return str(value)


def render_visit_pdf(visit, reports):
    """Return a private, on-demand PDF containing only this visit's clinical data."""
    regular, bold = _font_names()
    ink = colors.HexColor("#24243a")
    muted = colors.HexColor("#596477")
    styles = {
        "title": ParagraphStyle("VisitTitle", fontName=bold, fontSize=16, leading=21, textColor=ink, spaceAfter=8),
        "meta": ParagraphStyle("VisitMeta", fontName=regular, fontSize=9, leading=14, textColor=muted, spaceAfter=4),
        "section": ParagraphStyle("VisitSection", fontName=bold, fontSize=11, leading=15, textColor=ink, spaceBefore=15, spaceAfter=5, keepWithNext=True),
        "body": ParagraphStyle("VisitBody", fontName=regular, fontSize=9, leading=14, textColor=ink, spaceAfter=5),
        "item": ParagraphStyle("VisitItem", fontName=regular, fontSize=9, leading=14, textColor=ink, leftIndent=12, firstLineIndent=-9, spaceAfter=4),
        "footer": ParagraphStyle("VisitFooter", fontName=regular, fontSize=8, leading=12, textColor=muted, alignment=TA_CENTER),
    }
    story = []

    def line(value, style="body"):
        story.append(Paragraph(_text(value), styles[style]))

    def field(label, value):
        story.append(Paragraph(f"<b>{escape(label)}:</b> {_text(value)}", styles["body"]))

    def section(title):
        line(title, "section")

    patient = visit.patient
    doctor = visit.doctor
    visit_date = timezone.localtime(visit.created_at).strftime("%d %b %Y, %I:%M %p")
    line("Clinical visit record", "title")
    line(f"Patient: {patient.full_name}  |  UHID: {patient.uhid or '—'}", "meta")
    line(f"Visit: {visit_date}  |  Token: {visit.visit_token or '—'}  |  Type: {visit.get_visit_type_display()}", "meta")
    line(f"Doctor: {(doctor.get_full_name() or doctor.username) if doctor else 'Not recorded'}  |  Consultation ID: {visit.pk}", "meta")
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#d8dbe4")))

    section("Doctor assessment")
    field("Clinical note", visit.clinical_note)
    field("Examination", _structured(visit.examination))

    section("Diagnosis and treatment")
    primary = visit.diagnosis_primary or "Not recorded"
    if visit.diagnosis_primary_icd:
        primary += f" (ICD: {visit.diagnosis_primary_icd})"
    field("Primary diagnosis", primary)
    field("Secondary diagnoses", _structured(visit.diagnosis_secondary))
    field("Treatment plan", visit.treatment_plan)

    section("Orders and results")
    orders = list(visit.orders.all())
    if orders:
        for order in orders:
            details = f"{order.get_order_type_display()}: {order.name} — {order.status}"
            if order.result_summary:
                details += f"; result: {order.result_summary}"
            line("• " + details, "item")
    else:
        line("No orders recorded.")

    report_rows = list(reports)
    if report_rows:
        section("Published report summaries")
        for report in report_rows:
            date = timezone.localtime(report.report_date).strftime("%d %b %Y")
            line(f"• {report.title} ({date}): {report.summary or 'No summary recorded'}", "item")
            if report.details:
                field("Values", _structured(report.details))

    section("Prescription")
    prescriptions = list(visit.prescriptions.all())
    if prescriptions:
        for item in prescriptions:
            regimen = ", ".join(part for part in (
                item.dose, item.route, item.frequency, item.duration,
            ) if part)
            quantity = f"; quantity: {item.prescribed_quantity}" if item.prescribed_quantity is not None else ""
            instructions = f"; {item.instructions}" if item.instructions else ""
            line(f"• {item.medicine_name} — {regimen or 'Regimen not recorded'}{quantity}{instructions}", "item")
    else:
        line("No medicines prescribed.")

    section("Advice and follow-up")
    field("Special advice", visit.special_advice)
    field("Patient education", _structured(visit.patient_education))
    if visit.mark_follow_up:
        follow_up = visit.follow_up_date.strftime("%d %b %Y") if visit.follow_up_date else visit.follow_up_after or "Requested"
        field("Follow-up", follow_up)
    else:
        field("Follow-up", "Not requested")
    if visit.additional_orders:
        field("Additional orders", _structured(visit.additional_orders))

    section("Historical nurse assessment")
    line("Unavailable for this visit. Older nurse assessments are not stored per consultation.")
    story.append(Spacer(1, 18))
    story.append(Paragraph("Generated from the recorded consultation. Review before clinical use.", styles["footer"]))

    output = BytesIO()
    document = SimpleDocTemplate(
        output, pagesize=A4, rightMargin=42, leftMargin=42,
        topMargin=42, bottomMargin=42, title=f"Clinical visit {visit.pk}",
    )
    document.build(story)
    return output.getvalue()
