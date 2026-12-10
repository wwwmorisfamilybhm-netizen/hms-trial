from django.urls import path
from . import views

urlpatterns = [
    path('opd-assistant/inpatient/new/', views.new_admission, name='inpatient_new'),
    path('opd-assistant/inpatient/admissions/', views.dashboard, {'section': 'admissions'}, name='inpatient_admissions'),
    path('opd-assistant/inpatient/beds/', views.dashboard, {'section': 'beds'}, name='inpatient_beds'),
    path('opd-assistant/inpatient/tasks/', views.dashboard, {'section': 'tasks'}, name='inpatient_tasks'),
    path('opd-assistant/inpatient/handovers/', views.dashboard, {'section': 'handovers'}, name='inpatient_handovers'),
    path('opd-assistant/inpatient/discharges/', views.dashboard, {'section': 'discharges'}, name='inpatient_discharges'),
    path('opd-assistant/inpatient/<int:pk>/', views.detail, name='inpatient_detail'),
    path('opd-assistant/inpatient/<int:pk>/action/', views.action, name='inpatient_action'),
    path('opd-assistant/inpatient/<int:pk>/print/<str:kind>/', views.print_record, name='inpatient_print'),
    path('opd-assistant/inpatient/beds/<int:pk>/clean/', views.clean_bed, name='inpatient_bed_clean'),
    path('doctor/inpatient/', views.dashboard, {'section': 'admissions'}, name='doctor_inpatient'),
]
