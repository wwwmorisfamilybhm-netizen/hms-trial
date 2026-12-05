"""One consultation rate shared by service and pharmacy billing."""

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import ValidationError


DIVISORS = {"c": 1, "c2": 2, "c3": 3, "c4": 4}
CENT = Decimal("0.01")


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


def charged_amount(base_amount, consultation):
    """Return the amount payable, rounded once per bill."""
    base = Decimal(str(base_amount))
    if consultation.charge_mode == "custom":
        amount = base * consultation.custom_charge_percent / Decimal("100")
    else:
        amount = base / DIVISORS[consultation.charge_mode]
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def charge_discount(base_amount, consultation):
    base = Decimal(str(base_amount))
    return base - charged_amount(base, consultation)
