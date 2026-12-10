from django import forms
from django.contrib.auth import get_user_model
from django.utils import timezone
from core.models import available_doctor_accounts
from patients.models import NurseTask, Patient, ConsultationSession
from .models import Admission, Ward, Observation, Handover


def assistants():
    return get_user_model().objects.filter(is_active=True, profile__designation__in=['opd_assistant', 'nurse'])


def doctors():
    return available_doctor_accounts()


class AdmissionForm(forms.ModelForm):
    request_key = forms.UUIDField(widget=forms.HiddenInput)
    patient = forms.ModelChoiceField(queryset=Patient.objects.none(), widget=forms.HiddenInput)
    source_consultation = forms.ModelChoiceField(queryset=ConsultationSession.objects.filter(admission__isnull=True), required=False, widget=forms.HiddenInput)

    class Meta:
        model = Admission
        fields = ['patient', 'source_consultation', 'doctor', 'requested_ward', 'reason', 'attendant_name', 'attendant_phone']
        widgets = {'reason': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['patient'].queryset = Patient.objects.all()
        self.fields['doctor'].queryset = doctors()
        self.fields['requested_ward'].queryset = Ward.objects.filter(is_active=True)

    def clean(self):
        data = super().clean()
        source = data.get('source_consultation')
        if source and source.patient_id != getattr(data.get('patient'), 'pk', None):
            raise forms.ValidationError('The consultation must belong to this patient.')
        return data


class ObservationForm(forms.ModelForm):
    class Meta:
        model = Observation
        fields = ['observed_at', 'temperature', 'pulse', 'respiratory_rate', 'bp_systolic', 'bp_diastolic', 'spo2', 'glucose', 'pain_score', 'correction_reason']
        widgets = {'observed_at': forms.DateTimeInput(format='%Y-%m-%dT%H:%M', attrs={'type': 'datetime-local'})}


class TaskForm(forms.ModelForm):
    class Meta:
        model = NurseTask
        fields = ['title', 'kind', 'priority', 'assigned_to', 'due_at', 'notes']
        widgets = {'due_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}), 'notes': forms.Textarea(attrs={'rows': 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['assigned_to'].queryset = assistants()
        # A task is not a medication administration record.
        self.fields['kind'].choices = [(v, l) for v, l in NurseTask.Kind.choices if v not in ('medication', 'injection')]


class HandoverForm(forms.ModelForm):
    class Meta:
        model = Handover
        fields = ['recipient', 'summary', 'next_actions']
        widgets = {'summary': forms.Textarea(attrs={'rows': 3}), 'next_actions': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['recipient'].queryset = assistants()
