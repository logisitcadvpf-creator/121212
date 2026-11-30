from django.contrib import admin
from .models import AuditLog, SystemEvent


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = [
        'timestamp',
        'user',
        'action',
        'content_type',
        'object_repr',
        'ip_address',
    ]
    list_filter = ['action', 'content_type', 'timestamp']
    search_fields = [
        'object_repr',
        'user__username',
        'user__first_name',
        'user__last_name',
        'reason',
    ]
    readonly_fields = [
        'content_type',
        'object_id',
        'content_object',
        'object_repr',
        'user',
        'timestamp',
        'action',
        'changes',
        'reason',
        'ip_address',
        'user_agent',
    ]
    date_hierarchy = 'timestamp'
    ordering = ['-timestamp']

    def has_add_permission(self, request):
        # Los logs de auditoría no se deben crear manualmente
        return False

    def has_delete_permission(self, request, obj=None):
        # Los logs de auditoría no se deben eliminar
        return False

    def has_change_permission(self, request, obj=None):
        # Los logs de auditoría no se deben modificar
        return False


@admin.register(SystemEvent)
class SystemEventAdmin(admin.ModelAdmin):
    list_display = [
        'timestamp',
        'event_type',
        'severity',
        'title',
        'user',
    ]
    list_filter = ['event_type', 'severity', 'timestamp']
    search_fields = ['title', 'description', 'user__username']
    readonly_fields = [
        'event_type',
        'severity',
        'title',
        'description',
        'user',
        'timestamp',
        'metadata',
    ]
    date_hierarchy = 'timestamp'
    ordering = ['-timestamp']

    def has_add_permission(self, request):
        # Los eventos del sistema se generan automáticamente
        return False

    def has_delete_permission(self, request, obj=None):
        # Los eventos no se deben eliminar
        return False

    def has_change_permission(self, request, obj=None):
        # Los eventos no se deben modificar
        return False
