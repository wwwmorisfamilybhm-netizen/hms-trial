from django.contrib import admin
from django.db import transaction
from .models import Ward, Bed, Admission, BedStay, Observation, CareNote, Handover, AuditEvent


class ConfigurationAdmin(admin.ModelAdmin):
    @transaction.atomic
    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        if request.method == 'POST' and object_id and str(object_id).isdigit():
            self.model.objects.select_for_update().filter(pk=object_id).first()
        return super().changeform_view(request, object_id, form_url, extra_context)


@admin.register(Ward)
class WardAdmin(ConfigurationAdmin):
    list_display = ['name', 'is_active']


@admin.register(Bed)
class BedAdmin(ConfigurationAdmin):
    list_display = ['name', 'ward', 'state', 'is_active']
    list_filter = ['ward', 'state', 'is_active']


class RecordAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


for model in (Admission, BedStay, Observation, CareNote, Handover, AuditEvent):
    admin.site.register(model, RecordAdmin)
