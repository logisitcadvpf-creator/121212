from django.shortcuts import render
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.views.generic import TemplateView
from django.views import View
from django.http import JsonResponse
from django.db.models import Q, Count
from django.urls import reverse_lazy
from django.contrib.contenttypes.models import ContentType
from view_breadcrumbs import BaseBreadcrumbMixin
from apps.home.views import IndexView

from .models import AuditLog, SystemEvent


class AuditLogsView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista principal del registro de actividad"""
    template_name = 'audit/index.html'
    login_url = 'login'
    permission_required = 'audit.view_auditlog'
    raise_exception = True
    parent_breadcrumb = IndexView
    crumbs = [("Registro de Actividad", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Estadísticas rápidas
        from datetime import timedelta
        from django.utils.timezone import now

        today = now().date()
        week_ago = today - timedelta(days=7)

        context['total_logs'] = AuditLog.objects.count()
        context['logs_today'] = AuditLog.objects.filter(timestamp__date=today).count()
        context['logs_week'] = AuditLog.objects.filter(timestamp__date__gte=week_ago).count()
        context['total_users_active'] = AuditLog.objects.values('user').distinct().count()

        # Tipos de contenido más modificados
        context['most_modified'] = (
            AuditLog.objects
            .values('content_type__model')
            .annotate(count=Count('id'))
            .order_by('-count')[:5]
        )

        return context


class AuditLogsDataTableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para datatable de logs de auditoría"""
    login_url = 'login'
    permission_required = 'audit.view_auditlog'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "")

        # Filtros adicionales
        action_filter = request.GET.get("action", "")
        content_type_filter = request.GET.get("content_type", "")
        date_from = request.GET.get("date_from", "")
        date_to = request.GET.get("date_to", "")

        # Query base
        queryset = AuditLog.objects.select_related(
            'user', 'content_type'
        ).all()

        # Búsqueda general
        if search_value:
            queryset = queryset.filter(
                Q(object_repr__icontains=search_value) |
                Q(user__username__icontains=search_value) |
                Q(user__first_name__icontains=search_value) |
                Q(user__last_name__icontains=search_value) |
                Q(reason__icontains=search_value)
            )

        # Filtros específicos
        if action_filter:
            queryset = queryset.filter(action=action_filter)

        if content_type_filter:
            queryset = queryset.filter(content_type__model=content_type_filter)

        if date_from:
            queryset = queryset.filter(timestamp__date__gte=date_from)

        if date_to:
            queryset = queryset.filter(timestamp__date__lte=date_to)

        total_records = AuditLog.objects.count()
        filtered_records = queryset.count()

        # Ordenamiento (por defecto: más reciente primero)
        queryset = queryset.order_by('-timestamp')[start:start + length]

        data = []
        for log in queryset:
            user_name = log.user.get_full_name() or log.user.username

            # Formatear cambios para mostrar
            changes_summary = ""
            if log.changes:
                changes_list = []
                for field, values in log.changes.items():
                    if isinstance(values, dict) and 'old' in values and 'new' in values:
                        changes_list.append(f"{field}: {values['old']} → {values['new']}")
                    else:
                        changes_list.append(f"{field}: {values}")
                changes_summary = "; ".join(changes_list[:3])  # Mostrar máximo 3 cambios
                if len(log.changes) > 3:
                    changes_summary += f" (+{len(log.changes) - 3} más)"

            data.append({
                'id': log.id,
                'timestamp': log.timestamp.strftime('%d/%m/%Y %H:%M:%S'),
                'user': user_name,
                'action': log.get_action_display(),
                'action_code': log.action,
                'object_type': log.content_type.model,
                'object_repr': log.object_repr,
                'changes': changes_summary,
                'reason': log.reason or '-',
                'ip_address': log.ip_address or '-',
            })

        return JsonResponse({
            'draw': draw,
            'recordsTotal': total_records,
            'recordsFiltered': filtered_records,
            'data': data
        })


class AuditLogDetailView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para obtener detalles completos de un log específico"""
    login_url = 'login'
    permission_required = 'audit.view_auditlog'
    raise_exception = True

    def get(self, request, log_id, *args, **kwargs):
        try:
            log = AuditLog.objects.select_related('user', 'content_type').get(id=log_id)

            data = {
                'id': log.id,
                'timestamp': log.timestamp.strftime('%d/%m/%Y %H:%M:%S'),
                'user': {
                    'username': log.user.username,
                    'full_name': log.user.get_full_name() or log.user.username,
                    'email': log.user.email,
                },
                'action': log.get_action_display(),
                'object': {
                    'type': log.content_type.model,
                    'type_verbose': log.content_type.name,
                    'id': log.object_id,
                    'repr': log.object_repr,
                },
                'changes': log.changes,
                'reason': log.reason,
                'ip_address': log.ip_address,
                'user_agent': log.user_agent,
            }

            return JsonResponse(data)
        except AuditLog.DoesNotExist:
            return JsonResponse({'error': 'Registro no encontrado'}, status=404)


class SystemEventsView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista de eventos del sistema"""
    template_name = 'audit/system_events.html'
    login_url = 'login'
    permission_required = 'audit.view_systemevent'
    raise_exception = True
    parent_breadcrumb = AuditLogsView
    crumbs = [("Registro de Actividad", reverse_lazy("audit_index")), ("Eventos del Sistema", None)]


class SystemEventsDataTableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para datatable de eventos del sistema"""
    login_url = 'login'
    permission_required = 'audit.view_systemevent'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "")

        # Filtros
        event_type_filter = request.GET.get("event_type", "")
        severity_filter = request.GET.get("severity", "")

        # Query base
        queryset = SystemEvent.objects.select_related('user').all()

        if search_value:
            queryset = queryset.filter(
                Q(title__icontains=search_value) |
                Q(description__icontains=search_value)
            )

        if event_type_filter:
            queryset = queryset.filter(event_type=event_type_filter)

        if severity_filter:
            queryset = queryset.filter(severity=severity_filter)

        total_records = SystemEvent.objects.count()
        filtered_records = queryset.count()

        queryset = queryset.order_by('-timestamp')[start:start + length]

        data = []
        for event in queryset:
            data.append({
                'id': event.id,
                'timestamp': event.timestamp.strftime('%d/%m/%Y %H:%M:%S'),
                'event_type': event.get_event_type_display(),
                'severity': event.get_severity_display(),
                'severity_code': event.severity,
                'title': event.title,
                'description': event.description[:100] + ('...' if len(event.description) > 100 else ''),
                'user': event.user.get_full_name() or event.user.username if event.user else 'Sistema',
            })

        return JsonResponse({
            'draw': draw,
            'recordsTotal': total_records,
            'recordsFiltered': filtered_records,
            'data': data
        })
