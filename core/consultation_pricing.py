"""One consultation rate shared by service and pharmacy billing."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError


DIVISORS = {"c": 1, "c2": 2, "c3": 3, "c4": 4}
CENT = Decimal("0.01")

CATEGORY_FIELDS = {
    "lab": ("lab_charge_mode", "lab_custom_charge_percent"),
    "radiology": ("radiology_charge_mode", "radiology_custom_charge_percent"),
    "procedures": ("procedures_charge_mode", "procedures_custom_charge_percent"),
    "prescription": ("prescription_charge_mode", "prescription_custom_charge_percent"),
}
ORDER_TYPE_CATEGORY = {"laboratory": "lab", "radiology": "radiology", "other": "procedures"}


def parse_charge_selection(mode, custom_percent):
    """Validate a doctor-selected share of the normal cost."""
    if mode not in (*DIVISORS, "custom"):
        raise ValidationError("Choose C, C/2, C/3, C/4, or a custom percentage.")
    try:
        percent = Decimal(str(custom_percent))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Enter a valid percentage.")
    if not percent.is_finite() or not 0 <= percent <= 100 or percent.as_tuple().exponent < -2:
        raise ValidationError("Percentage must be from 0 to 100 with at most two decimal places.")
    return mode, percent


def order_category(order_type):
    """Map a clinical order type to its charge category."""
    return ORDER_TYPE_CATEGORY.get(order_type, "procedures")


def category_selection(consultation, category):
    """Return the (mode, percent) pair saved for a charge category."""
    mode_field, percent_field = CATEGORY_FIELDS[category]
    return getattr(consultation, mode_field), getattr(consultation, percent_field)


def charged_amount(base_amount, consultation, category=None):
    """Return the amount payable, rounded once per bill."""
    base = Decimal(str(base_amount))
    if category in CATEGORY_FIELDS:
        mode, percent = category_selection(consultation, category)
    else:
        mode, percent = consultation.charge_mode, consultation.custom_charge_percent
    if mode == "custom":
        amount = base * Decimal(str(percent)) / Decimal("100")
    else:
        amount = base / DIVISORS.get(mode, 1)
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def charge_discount(base_amount, consultation, category=None):
    base = Decimal(str(base_amount))
    return base - charged_amount(base, consultation, category=category)
