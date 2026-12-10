import json
import zipfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone

from appointments.models import Appointment
from core.backup import build_patient_backup, import_patient_backup
from core.models import UserProfile
from patients.models import Patient


class BackupDoctorRoundTripTests(TestCase):
    def test_export_import_with_and_without_doctor(self):
        doctor = get_user_model().objects.create_user(
            username="backup_doctor", first_name="Back", last_name="Up", email="back@example.com"
        )
        doctor.profile.designation = UserProfile.Designation.DOCTOR
        doctor.profile.specialty = "GEN"
        doctor.profile.save()
        patient = Patient.objects.create(first_name="Round", last_name="Trip", uhid="RT-1")
        tomorrow = timezone.localdate() + timedelta(days=1)
        Appointment.objects.create(
            patient=patient, doctor=doctor, date=tomorrow,
            start_time=timezone.localtime().time().replace(hour=9, minute=0, second=0, microsecond=0),
            duration_minutes=15, reason="With doctor",
        )
        Appointment.objects.create(
            patient=patient, doctor=None, date=tomorrow,
            start_time=timezone.localtime().time().replace(hour=10, minute=0, second=0, microsecond=0),
            duration_minutes=15, reason="No doctor",
        )

        archive = build_patient_backup()
        archive.seek(0)
        with zipfile.ZipFile(archive) as zf:
            record = json.loads(zf.read("patients/RT-1-%s.json" % patient.pk))
        by_reason = {a["appointment"]["reason"]: a["doctor"] for a in record["appointments"]}
        self.assertEqual(by_reason["With doctor"]["username"], "backup_doctor")
        self.assertIsNone(by_reason["No doctor"])

        patient.delete()
        archive.seek(0)
        result = import_patient_backup(SimpleUploadedFile("backup.zip", archive.read()))
        self.assertEqual(result["created"], 1)
        restored = Patient.objects.get(uhid="RT-1")
        with_doctor = restored.appointments.get(reason="With doctor")
        self.assertEqual(with_doctor.doctor_id, doctor.pk)
        self.assertIsNone(restored.appointments.get(reason="No doctor").doctor_id)
