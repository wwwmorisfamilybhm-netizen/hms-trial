import django.db.models
from django.db import migrations, models


def backfill_tokens(apps, schema_editor):
    """Give existing appointments tokens in booking order per doctor/day."""
    Appointment = apps.get_model("appointments", "Appointment")
    groups = (
        Appointment.objects.filter(doctor__isnull=False)
        .order_by()
        .values_list("doctor_id", "date")
        .distinct()
    )
    for doctor_id, day in groups:
        appointments = Appointment.objects.filter(
            doctor_id=doctor_id, date=day
        ).order_by("created_at", "pk")
        for token, pk in enumerate(
            appointments.values_list("pk", flat=True), start=1
        ):
            Appointment.objects.filter(pk=pk).update(token_number=token)


def reverse_noop(apps, schema_editor):
    """Tokens are not removed on reverse; the column is dropped instead."""
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("appointments", "0002_alter_appointment_doctor"),
    ]

    operations = [
        migrations.AddField(
            model_name="appointment",
            name="token_number",
            field=models.PositiveIntegerField(
                blank=True, null=True, verbose_name="Token"
            ),
        ),
        migrations.RunPython(backfill_tokens, reverse_noop),
        migrations.AddConstraint(
            model_name="appointment",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("doctor__isnull", False),
                    ("token_number__isnull", False),
                ),
                fields=("doctor", "date", "token_number"),
                name="unique_doctor_day_token",
            ),
        ),
    ]
