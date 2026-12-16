from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models

CHARGE_MODE_CHOICES = [
    ("c", "C"),
    ("c2", "C/2"),
    ("c3", "C/3"),
    ("c4", "C/4"),
    ("custom", "Custom percentage"),
]

PERCENT_VALIDATORS = [MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))]

MODES = ("lab", "radiology", "procedures", "prescription")


def copy_legacy(apps, schema_editor):
    """Seed every category rate from the consultation's existing single rate."""
    from django.db.models import F

    ConsultationSession = apps.get_model("patients", "ConsultationSession")
    ConsultationSession.objects.update(
        **{f"{name}_charge_mode": F("charge_mode") for name in MODES},
        **{f"{name}_custom_charge_percent": F("custom_charge_percent") for name in MODES},
    )


def add_mode_field(name):
    return migrations.AddField(
        model_name="consultationsession",
        name=f"{name}_charge_mode",
        field=models.CharField(choices=CHARGE_MODE_CHOICES, default="c", max_length=8),
    )


def add_percent_field(name):
    return migrations.AddField(
        model_name="consultationsession",
        name=f"{name}_custom_charge_percent",
        field=models.DecimalField(
            decimal_places=2, max_digits=5, default=Decimal("100.00"),
            validators=PERCENT_VALIDATORS,
        ),
    )


class Migration(migrations.Migration):
    dependencies = [("patients", "0042_servicedefinition_lab_template")]

    operations = [
        add_mode_field("lab"),
        add_percent_field("lab"),
        add_mode_field("radiology"),
        add_percent_field("radiology"),
        add_mode_field("procedures"),
        add_percent_field("procedures"),
        add_mode_field("prescription"),
        add_percent_field("prescription"),
        migrations.RunPython(copy_legacy, migrations.RunPython.noop),
    ]
