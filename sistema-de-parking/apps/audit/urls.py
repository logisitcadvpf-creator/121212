from django.urls import path
from .views import (
    AuditLogsView,
    AuditLogsDataTableView,
    AuditLogDetailView,
    SystemEventsView,
    SystemEventsDataTableView,
)

urlpatterns = [
    # Vista principal
    path('', AuditLogsView.as_view(), name='audit_index'),

    # API DataTable para logs de auditoría
    path('api/logs/datatable/', AuditLogsDataTableView.as_view(), name='audit_logs_datatable'),
    path('api/logs/<int:log_id>/', AuditLogDetailView.as_view(), name='audit_log_detail'),

    # Eventos del sistema
    path('events/', SystemEventsView.as_view(), name='audit_system_events'),
    path('api/events/datatable/', SystemEventsDataTableView.as_view(), name='audit_events_datatable'),
]
