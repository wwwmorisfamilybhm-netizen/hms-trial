from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("patients", "0039_consultationtimingsettings_patient_consultation_date_and_more")]

    operations = [
        migrations.AddField(
            model_name="consultationsession",
            name="charge_mode",
            field=models.CharField(
                choices=[("c", "C"), ("c2", "C/2"), ("c3", "C/3"), ("c4", "C/4"), ("custom", "Custom percentage")],
                default="c", max_length=8,
            ),
        ),
        migrations.AddField(
            model_name="consultationsession",
            name="custom_charge_percent",
            field=models.DecimalField(
                decimal_places=2, max_digits=5, default=Decimal("100.00"),
                validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("100"))],
            ),
        ),
    ]
