from django.urls import path

from . import views

urlpatterns = [
    path("", views.appointment_list, name="appointment_list"),
    path("new/", views.appointment_create, name="appointment_create"),
    path("slots/", views.appointment_slots, name="appointment_slots"),
    path("patient-search/", views.appointment_patient_search, name="appointment_patient_search"),
    path("<int:pk>/edit/", views.appointment_edit, name="appointment_edit"),
    path("<int:pk>/payment/", views.appointment_payment, name="appointment_payment"),
]
