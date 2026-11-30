from django.shortcuts import render, get_object_or_404, redirect
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.contrib.auth.decorators import login_required
from django.views.generic import TemplateView
from django.views import View
from django.http import JsonResponse
from django.contrib.auth.models import User
from django.db.models import Count, Q
from django.db import IntegrityError
from django.utils.timezone import now
from django.urls import reverse_lazy
from datetime import timedelta
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, DjangoModelPermissions, BasePermission
import traceback
import logging
import redis
import json
from django.conf import settings as django_settings
from core.redis_pool import get_redis

logger = logging.getLogger(__name__)


# Permisos personalizados para APIs
class HasManageUsersPermission(BasePermission):
    """Permiso personalizado para gestionar usuarios"""
    def has_permission(self, request, view):
        return request.user.has_perm('settings.manage_users')

from .models import UserProfile, HardwareDevice, ParkingSettings, Pedestal
from .serializers import UserSerializer, UserListSerializer, HardwareDeviceSerializer, PedestalSerializer
from apps.ticket.models import VehicleType, Tariff
from view_breadcrumbs import BaseBreadcrumbMixin
from apps.home.views import IndexView


class SettingsIndexView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """Vista principal del módulo de configuración"""
    template_name = 'settings/index.html'
    login_url = 'login'
    parent_breadcrumb = IndexView
    crumbs = [ ("Configuración", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Estadísticas rápidas
        context['total_users'] = User.objects.filter(is_active=True).count()
        context['total_devices'] = HardwareDevice.objects.filter(is_active=True).count()
        context['devices_online'] = HardwareDevice.objects.filter(status='ONLINE').count()
        context['total_tariffs'] = Tariff.objects.count()

        return context


# =====================================
# Usuarios y Roles
# =====================================
class UsersListView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Lista de usuarios del sistema"""
    template_name = 'settings/users/index.html'
    login_url = 'login'
    permission_required = 'settings.view_all_users'
    raise_exception = True
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Usuarios", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Rol Convenio: se elige su descuento entre los activos de Descuentos.
        from apps.ticket.models import Discount
        context['convenio_discounts'] = Discount.objects.filter(is_active=True).order_by('label')
        return context


class UsersDocumentationView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """Documentación del sistema de usuarios"""
    template_name = 'settings/users/documentation.html'
    login_url = 'login'
    parent_breadcrumb = UsersListView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Usuarios", reverse_lazy("settings_users")), ("Documentación", None)]


class UsersDataTableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para datatable de usuarios"""
    login_url = 'login'
    permission_required = 'settings.view_all_users'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "")

        # Query base
        queryset = User.objects.select_related('profile').filter(is_superuser=False)

        if search_value:
            queryset = queryset.filter(
                Q(username__icontains=search_value) |
                Q(email__icontains=search_value) |
                Q(first_name__icontains=search_value) |
                Q(last_name__icontains=search_value)
            )

        total_records = User.objects.filter(is_superuser=False).count()
        filtered_records = queryset.count()

        queryset = queryset[start:start + length]

        data = []
        for user in queryset:
            try:
                profile = user.profile
                role = profile.get_role_display()
                is_active = profile.is_active
            except UserProfile.DoesNotExist:
                role = 'Sin rol'
                is_active = user.is_active

            data.append({
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'full_name': f"{user.first_name} {user.last_name}".strip() or '-',
                'role': role,
                'is_active': is_active,
                'date_joined': user.date_joined.strftime('%Y-%m-%d'),
            })
        return JsonResponse({
            'draw': draw,
            'recordsTotal': total_records,
            'recordsFiltered': filtered_records,
            'data': data
        })


# =====================================
# Hardware/Periféricos
# =====================================
class HardwareListView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Dashboard de hardware conectado"""
    template_name = 'settings/hardware/index.html'
    login_url = 'login'
    permission_required = 'settings.change_hardwaredevice'
    raise_exception = True
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Hardware", None)]


class HardwareDocumentationView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """Documentación del sistema de hardware"""
    template_name = 'settings/hardware/documentation.html'
    login_url = 'login'
    parent_breadcrumb = HardwareListView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Hardware", reverse_lazy("settings_hardware")), ("Documentación", None)]


class HardwareDataTableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para datatable de dispositivos"""
    login_url = 'login'
    permission_required = 'settings.view_hardwaredevice'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "")

        queryset = HardwareDevice.objects.all()

        if search_value:
            queryset = queryset.filter(
                Q(name__icontains=search_value) |
                Q(ip_address__icontains=search_value) |
                Q(serial_number__icontains=search_value) |
                Q(location__icontains=search_value)
            )

        total_records = HardwareDevice.objects.count()
        filtered_records = queryset.count()

        queryset = queryset[start:start + length]

        data = []
        for device in queryset:
            data.append({
                'id': device.id,
                'name': device.name,
                'device_type': device.get_device_type_display(),
                'ip_address': device.ip_address or '-',
                'location': device.location or '-',
                'status': device.status,
                'is_active': device.is_active,
                'last_check': device.last_check.strftime('%Y-%m-%d %H:%M:%S'),
            })

        return JsonResponse({
            'draw': draw,
            'recordsTotal': total_records,
            'recordsFiltered': filtered_records,
            'data': data
        })


class HardwareStatsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Estadísticas de hardware en tiempo real"""
    login_url = 'login'
    permission_required = 'settings.view_hardwaredevice'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        # Contar dispositivos por tipo
        devices_by_type = HardwareDevice.objects.values('device_type').annotate(
            count=Count('id')
        )

        # Contar dispositivos por estado
        devices_by_status = HardwareDevice.objects.values('status').annotate(
            count=Count('id')
        )

        # Dispositivos offline por más de 5 minutos
        five_min_ago = now() - timedelta(minutes=5)
        offline_devices = HardwareDevice.objects.filter(
            last_check__lt=five_min_ago,
            is_active=True
        ).count()

        return JsonResponse({
            'devices_by_type': list(devices_by_type),
            'devices_by_status': list(devices_by_status),
            'offline_devices': offline_devices,
            'total_devices': HardwareDevice.objects.filter(is_active=True).count(),
        })


# =====================================
# API de Hardware (CRUD)
# =====================================
class HardwareCreateAPIView(APIView):
    """API para crear un nuevo dispositivo de hardware"""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """Crea un nuevo dispositivo de hardware"""
        try:
            serializer = HardwareDeviceSerializer(data=request.data)

            if serializer.is_valid():
                device = serializer.save()
                return Response({
                    'message': 'Dispositivo creado correctamente',
                    'device': HardwareDeviceSerializer(device).data
                }, status=status.HTTP_201_CREATED)

            return Response({
                'message': 'Error al crear el dispositivo',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        except IntegrityError as e:
            return Response({
                'message': 'Error de integridad en la base de datos',
                'error': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            logger.error(f"Error inesperado al crear dispositivo: {type(e).__name__}: {str(e)}", exc_info=True)

            return Response({
                'message': 'Error interno del servidor',
                'error': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class HardwareDetailAPIView(APIView):
    """API para obtener detalles de un dispositivo"""
    permission_classes = [IsAuthenticated]

    def get(self, request, device_id):
        """Obtiene los detalles de un dispositivo"""
        try:
            device = HardwareDevice.objects.get(id=device_id)
            serializer = HardwareDeviceSerializer(device)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except HardwareDevice.DoesNotExist:
            return Response({
                'message': 'Dispositivo no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)


class HardwareUpdateAPIView(APIView):
    """API para actualizar un dispositivo"""
    permission_classes = [IsAuthenticated]

    def put(self, request, device_id):
        """Actualiza un dispositivo existente"""
        try:
            device = HardwareDevice.objects.get(id=device_id)
        except HardwareDevice.DoesNotExist:
            return Response({
                'message': 'Dispositivo no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)

        serializer = HardwareDeviceSerializer(device, data=request.data, partial=True)

        if serializer.is_valid():
            device = serializer.save()
            return Response({
                'message': 'Dispositivo actualizado correctamente',
                'device': HardwareDeviceSerializer(device).data
            }, status=status.HTTP_200_OK)

        return Response({
            'message': 'Error al actualizar el dispositivo',
            'errors': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)


class HardwareDeleteAPIView(APIView):
    """API para eliminar un dispositivo"""
    permission_classes = [IsAuthenticated]

    def delete(self, request, device_id):
        """Elimina un dispositivo"""
        try:
            device = HardwareDevice.objects.get(id=device_id)
            device_name = device.name
            device.delete()

            return Response({
                'message': f'Dispositivo "{device_name}" eliminado correctamente'
            }, status=status.HTTP_200_OK)
        except HardwareDevice.DoesNotExist:
            return Response({
                'message': 'Dispositivo no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)


class HardwareTestConnectionAPIView(APIView):
    """API para verificar la conexión de un dispositivo"""
    permission_classes = [IsAuthenticated]

    def post(self, request, device_id):
        """Verifica la conexión de un dispositivo"""
        try:
            device = HardwareDevice.objects.get(id=device_id)

            # Por ahora solo verificamos si tiene heartbeat reciente
            is_alive = device.is_alive(timeout_seconds=30)

            if is_alive:
                return Response({
                    'message': f'Dispositivo "{device.name}" está en línea',
                    'status': 'ONLINE',
                    'last_heartbeat': device.last_heartbeat.isoformat() if device.last_heartbeat else None
                }, status=status.HTTP_200_OK)
            else:
                return Response({
                    'message': f'Dispositivo "{device.name}" no responde',
                    'status': 'OFFLINE',
                    'last_heartbeat': device.last_heartbeat.isoformat() if device.last_heartbeat else None
                }, status=status.HTTP_200_OK)

        except HardwareDevice.DoesNotExist:
            return Response({
                'message': 'Dispositivo no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)


# =====================================
# Configuración General
# =====================================
class GeneralSettingsView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Configuración general del parking"""
    template_name = 'settings/general/index.html'
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("General", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['settings'] = ParkingSettings.load()
        return context


class UpdateGeneralSettingsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Actualizar configuración general"""
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        settings = ParkingSettings.load()

        try:
            # Actualizar campos de información general
            settings.parking_name = request.POST.get('parking_name', settings.parking_name)
            settings.parking_address = request.POST.get('parking_address', settings.parking_address)
            settings.phone_number = request.POST.get('phone_number', settings.phone_number)
            settings.email = request.POST.get('email', settings.email)
            settings.total_spaces = int(request.POST.get('total_spaces', settings.total_spaces))

            # Configuración operativa
            settings.operates_24_7 = request.POST.get('operates_24_7') == 'on'

            # Solo actualizar horarios si NO opera 24/7
            if not settings.operates_24_7:
                opening_time = request.POST.get('opening_time')
                closing_time = request.POST.get('closing_time')

                if opening_time:
                    from datetime import datetime
                    settings.opening_time = datetime.strptime(opening_time, '%H:%M').time()
                if closing_time:
                    from datetime import datetime
                    settings.closing_time = datetime.strptime(closing_time, '%H:%M').time()
            else:
                # Si opera 24/7, limpiar los horarios
                settings.opening_time = None
                settings.closing_time = None

            # Configuración de tickets
            settings.ticket_prefix = request.POST.get('ticket_prefix', settings.ticket_prefix)
            settings.auto_print_ticket = request.POST.get('auto_print_ticket') == 'on'
            settings.send_email_receipt = request.POST.get('send_email_receipt') == 'on'

            # Configuración de alertas
            settings.alert_when_full = request.POST.get('alert_when_full') == 'on'
            if settings.alert_when_full:
                alert_threshold = request.POST.get('alert_threshold')
                if alert_threshold:
                    settings.alert_threshold = int(alert_threshold)

            # Manejo del logo
            if request.FILES.get('logo'):
                # Eliminar logo anterior si existe
                if settings.logo:
                    settings.logo.delete(save=False)
                settings.logo = request.FILES['logo']
            elif request.POST.get('remove_logo') == 'on':
                # Eliminar logo si se marcó el checkbox
                if settings.logo:
                    settings.logo.delete(save=False)
                    settings.logo = None

            settings.save()

            return JsonResponse({
                'message': 'Configuración actualizada correctamente',
                'success': True
            })

        except ValueError as e:
            return JsonResponse({
                'message': f'Error en los datos proporcionados: {str(e)}',
                'success': False
            }, status=400)
        except Exception as e:
            return JsonResponse({
                'message': f'Error al actualizar la configuración: {str(e)}',
                'success': False
            }, status=500)


# =====================================
# Puesta en marcha (checklist de configuración)
# =====================================
class SetupView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Página de puesta en marcha: junta todos los pasos de configuración de una
    máquina nueva en una checklist con estado (hecho / pendiente / opcional),
    cada uno linkeando a su panel. Meta: instalar y dejar operativo desde el
    navegador, sin tocar .env ni archivos."""
    template_name = 'settings/setup/index.html'
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Puesta en marcha", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['steps'] = self._build_steps()
        done = [s for s in context['steps'] if s['done'] is True]
        required = [s for s in context['steps'] if s['required']]
        required_done = [s for s in required if s['done'] is True]
        context['required_total'] = len(required)
        context['required_done'] = len(required_done)
        context['all_required_done'] = len(required_done) == len(required)
        return context

    def _build_steps(self):
        from .models import ParkingSettings, OCRCamera
        from apps.ticket.models import Tariff, VehicleType

        ps = ParkingSettings.load()

        # Facturación (módulo billing)
        try:
            from apps.billing.models import FiscalConfig
            fc = FiscalConfig.load()
            fiscal_done = bool(fc.cuit and fc.cert_file and fc.key_file)
        except Exception:
            fiscal_done = False

        try:
            tarifas = Tariff.objects.count()
        except Exception:
            tarifas = 0
        try:
            tipos = VehicleType.objects.count()
        except Exception:
            tipos = 0
        try:
            camaras = OCRCamera.objects.filter(is_active=True).count()
        except Exception:
            camaras = 0

        # done: True (hecho) / False (pendiente) / None (opcional, sin chequeo estricto)
        return [
            {
                'title': 'Datos del parking', 'icon': 'fa-building', 'color': 'primary',
                'desc': 'Nombre, dirección y capacidad.', 'url': 'settings_general',
                'required': True,
                'done': bool(ps.parking_name and ps.parking_name != 'Mi Parking'),
            },
            {
                'title': 'Tipos de vehículo', 'icon': 'fa-car', 'color': 'primary',
                'desc': 'Categorías de vehículo (auto, moto, etc.).', 'url': 'tariff.index',
                'required': True, 'done': tipos > 0,
            },
            {
                'title': 'Tarifas', 'icon': 'fa-dollar-sign', 'color': 'warning',
                'desc': 'Precios por tipo de vehículo.', 'url': 'tariff.index',
                'required': True, 'done': tarifas > 0,
            },
            {
                'title': 'Ticket impreso', 'icon': 'fa-receipt', 'color': 'secondary',
                'desc': 'Encabezado, textos, logo y tipo de código.', 'url': 'settings_ticket',
                'required': False, 'done': None,
            },
            {
                'title': 'Facturación AFIP', 'icon': 'fa-file-invoice-dollar', 'color': 'success',
                'desc': 'CUIT, punto de venta y certificados.', 'url': 'billing.fiscal_config',
                'required': False, 'done': fiscal_done,
            },
            {
                'title': 'Cámaras OCR', 'icon': 'fa-camera', 'color': 'info',
                'desc': 'Asignar cámaras del OCR a cada rol.', 'url': 'settings_ocr',
                'required': False, 'done': camaras > 0,
            },
            {
                'title': 'Usuarios', 'icon': 'fa-users', 'color': 'success',
                'desc': 'Operadores y administradores.', 'url': 'settings_users',
                'required': False, 'done': None,
            },
        ]


# =====================================
# Configuración del Ticket impreso
# =====================================
class TicketSettingsView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Configuración del contenido del ticket impreso (ESC/POS)."""
    template_name = 'settings/ticket/index.html'
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Ticket", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['settings'] = ParkingSettings.load()
        context['code_choices'] = ParkingSettings.TICKET_CODE_CHOICES
        return context


class UpdateTicketSettingsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Guarda la configuración del ticket impreso."""
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        cfg = ParkingSettings.load()
        try:
            cfg.parking_name = request.POST.get('parking_name', cfg.parking_name)
            cfg.parking_address = request.POST.get('parking_address', cfg.parking_address)
            cfg.ticket_header = request.POST.get('ticket_header', cfg.ticket_header)
            cfg.ticket_instructions = request.POST.get('ticket_instructions', cfg.ticket_instructions)
            cfg.ticket_legal_text = request.POST.get('ticket_legal_text', cfg.ticket_legal_text)
            cfg.ticket_footer = request.POST.get('ticket_footer', cfg.ticket_footer)

            code_type = request.POST.get('ticket_code_type', cfg.ticket_code_type)
            valid_codes = {c[0] for c in ParkingSettings.TICKET_CODE_CHOICES}
            if code_type not in valid_codes:
                return JsonResponse({'success': False, 'message': f'Tipo de código inválido: {code_type}'}, status=400)
            cfg.ticket_code_type = code_type

            # Logo (opcional): subir nuevo, o quitar el actual
            if request.FILES.get('logo'):
                if cfg.logo:
                    cfg.logo.delete(save=False)
                cfg.logo = request.FILES['logo']
            elif request.POST.get('remove_logo') == 'on':
                if cfg.logo:
                    cfg.logo.delete(save=False)
                    cfg.logo = None

            cfg.save()
            return JsonResponse({'success': True, 'message': 'Configuración del ticket actualizada correctamente'})
        except Exception as e:
            return JsonResponse({'success': False, 'message': f'Error al guardar: {str(e)}'}, status=500)


# =====================================
# API de Usuarios (CRUD)
# =====================================
class UserCreateAPIView(APIView):
    """API para crear un nuevo usuario"""
    permission_classes = [IsAuthenticated, HasManageUsersPermission]

    def post(self, request):
        """Crea un nuevo usuario con su perfil"""
        try:
            serializer = UserSerializer(data=request.data)

            if serializer.is_valid():
                user = serializer.save()
                return Response({
                    'message': 'Usuario creado correctamente',
                    'user': UserListSerializer(user).data
                }, status=status.HTTP_201_CREATED)

            return Response({
                'message': 'Error al crear el usuario',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        except IntegrityError as e:
            error_msg = str(e).lower()

            # Mensajes de error más específicos
            if 'username' in error_msg and 'unique' in error_msg:
                return Response({
                    'message': 'El nombre de usuario ya está en uso. Por favor, elige otro.',
                    'errors': {'username': ['Este nombre de usuario ya existe']}
                }, status=status.HTTP_400_BAD_REQUEST)
            elif 'email' in error_msg and 'unique' in error_msg:
                return Response({
                    'message': 'El email ya está registrado en el sistema.',
                    'errors': {'email': ['Este email ya está en uso']}
                }, status=status.HTTP_400_BAD_REQUEST)
            elif 'userprofile_user_id' in error_msg:
                return Response({
                    'message': 'Error: El perfil de usuario ya existe. Esto puede indicar un problema de configuración.',
                    'errors': {'profile': ['El perfil ya existe para este usuario']}
                }, status=status.HTTP_400_BAD_REQUEST)
            else:
                return Response({
                    'message': 'Error de integridad en la base de datos',
                    'error': str(e)
                }, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            logger.error(f"Error inesperado al crear usuario: {type(e).__name__}: {str(e)}", exc_info=True)

            return Response({
                'message': 'Error interno del servidor',
                'error': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class UserDetailAPIView(APIView):
    """API para obtener detalles de un usuario"""
    permission_classes = [IsAuthenticated, HasManageUsersPermission]

    def get(self, request, user_id):
        """Obtiene los detalles de un usuario"""
        try:
            user = User.objects.select_related('profile').get(id=user_id)
            serializer = UserSerializer(user)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except User.DoesNotExist:
            return Response({
                'message': 'Usuario no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)


class UserUpdateAPIView(APIView):
    """API para actualizar un usuario"""
    permission_classes = [IsAuthenticated, HasManageUsersPermission]

    def put(self, request, user_id):
        """Actualiza un usuario existente"""
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return Response({
                'message': 'Usuario no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)

        # Hacer la contraseña opcional en la actualización
        data = request.data.copy()
        if not data.get('password'):
            data.pop('password', None)
            data.pop('password_confirm', None)

        serializer = UserSerializer(user, data=data, partial=True)

        if serializer.is_valid():
            user = serializer.save()
            return Response({
                'message': 'Usuario actualizado correctamente',
                'user': UserListSerializer(user).data
            }, status=status.HTTP_200_OK)

        return Response({
            'message': 'Error al actualizar el usuario',
            'errors': serializer.errors
        }, status=status.HTTP_400_BAD_REQUEST)


class UserSoftDeleteAPIView(APIView):
    """API para realizar soft delete de un usuario"""
    permission_classes = [IsAuthenticated, HasManageUsersPermission]

    def delete(self, request, user_id):
        """Desactiva un usuario (soft delete)"""
        try:
            user = User.objects.get(id=user_id)
            profile = user.profile

            # Realizar soft delete
            profile.soft_delete(deleted_by_user=request.user)

            return Response({
                'message': 'Usuario desactivado correctamente'
            }, status=status.HTTP_200_OK)
        except User.DoesNotExist:
            return Response({
                'message': 'Usuario no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)
        except UserProfile.DoesNotExist:
            return Response({
                'message': 'Perfil de usuario no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)


class UserActivateAPIView(APIView):
    """API para activar un usuario desactivado"""
    permission_classes = [IsAuthenticated, HasManageUsersPermission]

    def post(self, request, user_id):
        """Activa un usuario previamente desactivado"""
        try:
            user = User.objects.get(id=user_id)
            profile = user.profile

            # Restaurar usuario
            profile.restore()

            return Response({
                'message': 'Usuario activado correctamente'
            }, status=status.HTTP_200_OK)
        except User.DoesNotExist:
            return Response({
                'message': 'Usuario no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)
        except UserProfile.DoesNotExist:
            return Response({
                'message': 'Perfil de usuario no encontrado'
            }, status=status.HTTP_404_NOT_FOUND)


# =====================================
# Sistema OCR
# =====================================
class OCRSystemStatusView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """Vista principal del sistema OCR: estado + asignación dinámica de cámaras a roles."""
    template_name = 'settings/ocr/index.html'
    login_url = 'login'
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Sistema OCR", None)]

    def get_context_data(self, **kwargs):
        from .models import OCRSystemStatus, OCRCamera, OCRRole

        ctx = super().get_context_data(**kwargs)
        ocr_status = OCRSystemStatus.get_status()

        # Cámaras que el OCR reporta en vivo (para sugerir nombres al agregar)
        available_cameras = sorted((ocr_status.cameras_status or {}).keys())

        # Asegurar que existan los roles de sistema (auto-cura en cada visita)
        OCRRole.ensure_system_roles()

        # Estado de migración: si la tabla aún no existe, avisamos en la UI
        table_ready = True
        cameras = []
        roles = []
        try:
            for cam in OCRCamera.objects.all():
                cameras.append({
                    'id': cam.id,
                    'name': cam.name,
                    'role': cam.role,
                    'is_active': cam.is_active,
                    'description': cam.description,
                })
            for r in OCRRole.objects.all():
                roles.append({
                    'key': r.key,
                    'label': r.label,
                    'description': r.description,
                    'is_active': r.is_active,
                    'is_system': r.is_system,
                    'order': r.order,
                })
        except Exception:
            table_ready = False

        # Opciones del selector de rol de cada cámara: "Sin rol" + roles activos del catálogo
        role_choices = [('', 'Sin rol (solo monitoreo)')]
        role_choices += [(r['key'], r['label']) for r in roles if r['is_active']]
        role_label = {r['key']: r['label'] for r in roles}

        # Resumen: qué cámara resuelve cada rol DE SISTEMA (los que el código consulta)
        role_summary = []
        for key, default_label in OCRRole.SYSTEM_ROLES:
            try:
                effective = OCRCamera.get_camera(key) or ''
            except Exception:
                effective = ''
            assigned = next((c['name'] for c in cameras if c['role'] == key and c['is_active']), '')
            role_summary.append({
                'role': key,
                'label': role_label.get(key, default_label),
                'effective': effective,
                'assigned': assigned,
                'default': (OCRCamera.default_for(key) or ''),
                'using_default': bool(effective) and not assigned,
            })

        ctx['available_cameras'] = available_cameras
        ctx['ocr_cameras'] = cameras
        ctx['ocr_roles'] = roles
        ctx['role_summary'] = role_summary
        ctx['role_choices'] = role_choices
        ctx['ocr_table_ready'] = table_ready
        ctx['ocr_enrichment_enabled'] = getattr(django_settings, 'OCR_ENRICHMENT_ENABLED', True)
        return ctx


class OCRCamerasSaveAPIView(LoginRequiredMixin, View):
    """
    Sincroniza la lista completa de cámaras del OCR desde el panel (CRUD en bloque).

    POST /settings/ocr/cameras/save/
    Body JSON: {"cameras": [{"name": "...", "role": "ENTRY_PLATE"|"", "is_active": true,
                             "description": "..."}, ...]}
    Reemplaza el set: crea las nuevas, actualiza las existentes (por name) y borra
    las que ya no estén en la lista. Valida nombres no vacíos/únicos y a lo sumo una
    cámara por rol del flujo.
    """
    login_url = 'login'

    def post(self, request, *args, **kwargs):
        from .models import OCRCamera, OCRRole

        try:
            try:
                payload = json.loads(request.body.decode('utf-8')) if request.body else {}
            except Exception:
                return JsonResponse({'success': False, 'error': 'JSON inválido'}, status=400)

            rows = payload.get('cameras', [])
            if not isinstance(rows, list):
                return JsonResponse({'success': False, 'error': 'Formato inválido: "cameras" debe ser lista'}, status=400)

            OCRRole.ensure_system_roles()
            valid_roles = set(OCRRole.objects.filter(is_active=True).values_list('key', flat=True))
            role_label = dict(OCRRole.objects.values_list('key', 'label'))

            # Normalizar + validar
            clean = []
            seen_names = set()
            role_to_name = {}
            for row in rows:
                name = (row.get('name') or '').strip()
                role = (row.get('role') or '').strip()
                is_active = bool(row.get('is_active', True))
                description = (row.get('description') or '').strip()[:200]

                if not name:
                    return JsonResponse({'success': False, 'error': 'Hay una cámara sin nombre.'}, status=400)
                key = name.lower()
                if key in seen_names:
                    return JsonResponse({'success': False, 'error': f'Cámara duplicada: "{name}".'}, status=400)
                seen_names.add(key)

                if role and role not in valid_roles:
                    return JsonResponse({'success': False, 'error': f'Rol inválido o inactivo: "{role}".'}, status=400)
                # Un rol no puede estar en dos cámaras activas
                if role and is_active:
                    if role in role_to_name:
                        label = role_label.get(role, role)
                        return JsonResponse({'success': False, 'error':
                            f'El rol "{label}" está asignado a dos cámaras activas '
                            f'("{role_to_name[role]}" y "{name}"). Debe ser una sola.'}, status=400)
                    role_to_name[role] = name

                clean.append({'name': name, 'role': role, 'is_active': is_active, 'description': description})

            # Sincronizar: borrar las que ya no están, upsert del resto
            keep_names = [c['name'] for c in clean]
            OCRCamera.objects.exclude(name__in=keep_names).delete()
            for c in clean:
                OCRCamera.objects.update_or_create(
                    name=c['name'],
                    defaults={'role': c['role'], 'is_active': c['is_active'], 'description': c['description']},
                )

            logger.info(f"Cámaras OCR sincronizadas ({len(clean)}) por {request.user.username}")
            return JsonResponse({'success': True, 'count': len(clean)})

        except Exception as e:
            logger.error(f"Error guardando cámaras OCR: {e}", exc_info=True)
            return JsonResponse({'success': False, 'error': str(e)}, status=500)


class OCRRolesSaveAPIView(LoginRequiredMixin, View):
    """
    Sincroniza el catálogo de roles del OCR desde el panel (CRUD en bloque).

    POST /settings/ocr/roles/save/
    Body JSON: {"roles": [{"key": "...", "label": "...", "is_active": true,
                           "description": "...", "order": N}, ...]}

    Reglas:
      - Los roles de sistema NO se borran y su key es inmutable (solo label/activo/
        descripción/orden). Si faltan en el payload, se preservan igual.
      - Roles propios: upsert por key; si la key viene vacía se deriva del label.
        Los propios ausentes del payload se borran (y las cámaras que los usaban
        quedan sin rol).
    """
    login_url = 'login'

    def post(self, request, *args, **kwargs):
        from .models import OCRCamera, OCRRole
        from django.utils.text import slugify

        try:
            try:
                payload = json.loads(request.body.decode('utf-8')) if request.body else {}
            except Exception:
                return JsonResponse({'success': False, 'error': 'JSON inválido'}, status=400)

            rows = payload.get('roles', [])
            if not isinstance(rows, list):
                return JsonResponse({'success': False, 'error': 'Formato inválido: "roles" debe ser lista'}, status=400)

            OCRRole.ensure_system_roles()
            system_keys = set(OCRRole.system_keys())

            def _derive_key(label, taken):
                base = slugify(label).replace('-', '_').upper()[:40] or 'ROL'
                k = base
                i = 2
                while k in taken:
                    k = f"{base}_{i}"[:40]
                    i += 1
                return k

            # Construir el set deseado
            taken_keys = set(system_keys)
            seen_labels = set()
            desired = {}  # key -> dict
            for idx, row in enumerate(rows):
                label = (row.get('label') or '').strip()
                if not label:
                    return JsonResponse({'success': False, 'error': 'Hay un rol sin nombre.'}, status=400)
                lk = label.lower()
                if lk in seen_labels:
                    return JsonResponse({'success': False, 'error': f'Rol con nombre repetido: "{label}".'}, status=400)
                seen_labels.add(lk)

                key = (row.get('key') or '').strip()
                if key not in system_keys:
                    # Rol propio: usar key provista (normalizada) o derivar del label
                    if key:
                        key = slugify(key).replace('-', '_').upper()[:40]
                    if not key:
                        key = _derive_key(label, taken_keys)
                taken_keys.add(key)

                desired[key] = {
                    'label': label,
                    'description': (row.get('description') or '').strip()[:200],
                    'is_active': bool(row.get('is_active', True)),
                    'order': int(row.get('order', idx) or idx),
                    'is_system': key in system_keys,
                }

            # Los roles de sistema siempre se preservan (aunque no vengan en el payload)
            for order, (key, default_label) in enumerate(OCRRole.SYSTEM_ROLES):
                if key not in desired:
                    existing = OCRRole.objects.filter(key=key).first()
                    desired[key] = {
                        'label': existing.label if existing else default_label,
                        'description': existing.description if existing else '',
                        'is_active': existing.is_active if existing else True,
                        'order': existing.order if existing else order,
                        'is_system': True,
                    }

            # Borrar roles propios que ya no están
            OCRRole.objects.filter(is_system=False).exclude(key__in=desired.keys()).delete()
            # Upsert
            for key, d in desired.items():
                OCRRole.objects.update_or_create(key=key, defaults=d)

            logger.info(f"Roles OCR sincronizados ({len(desired)}) por {request.user.username}")
            return JsonResponse({'success': True, 'count': len(desired)})

        except Exception as e:
            logger.error(f"Error guardando roles OCR: {e}", exc_info=True)
            return JsonResponse({'success': False, 'error': str(e)}, status=500)


class OCRSystemStatusAPIView(LoginRequiredMixin, View):
    """API para obtener el estado del sistema OCR"""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        from .models import OCRSystemStatus
        from django.conf import settings

        ocr_status = OCRSystemStatus.get_status()
        is_alive = ocr_status.is_alive(timeout_seconds=settings.OCR_HEARTBEAT_TIMEOUT)

        data = {
            'is_connected': is_alive,
            'last_heartbeat': ocr_status.last_heartbeat.isoformat() if ocr_status.last_heartbeat else None,
            'cameras_status': ocr_status.cameras_status,
            'updated_at': ocr_status.updated_at.isoformat() if ocr_status.updated_at else None,
        }

        return JsonResponse(data)


class OCRSystemDataTableView(LoginRequiredMixin, View):
    """API para datatable del sistema OCR (muestra cámaras)"""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        from .models import OCRSystemStatus
        from django.conf import settings

        draw = int(request.GET.get("draw", 1))

        ocr_status = OCRSystemStatus.get_status()
        is_alive = ocr_status.is_alive(timeout_seconds=settings.OCR_HEARTBEAT_TIMEOUT)

        data = []

        # Agregar el estado del sistema principal
        data.append({
            'id': 1,
            'name': 'Sistema OCR',
            'type': 'Sistema',
            'status': 'ONLINE' if is_alive else 'OFFLINE',
            'last_check': ocr_status.last_heartbeat.strftime('%Y-%m-%d %H:%M:%S') if ocr_status.last_heartbeat else '-',
            'info': f'{len(ocr_status.cameras_status)} cámaras configuradas'
        })

        # Agregar cada cámara
        if ocr_status.cameras_status:
            for idx, (camera_name, camera_info) in enumerate(ocr_status.cameras_status.items(), start=2):
                connected = camera_info.get('connected', False)
                error = camera_info.get('error')
                last_update = camera_info.get('last_update', '-')

                data.append({
                    'id': idx,
                    'name': camera_name,
                    'type': 'Cámara',
                    'status': 'ONLINE' if connected else 'OFFLINE',
                    'last_check': last_update,
                    'info': error if error else ('Conectada' if connected else 'Desconectada')
                })

        return JsonResponse({
            'draw': draw,
            'recordsTotal': len(data),
            'recordsFiltered': len(data),
            'data': data
        })


class BarrierStatusAPIView(APIView):
    """
    API para obtener el estado actual de la barrera

    GET /api/settings/barrier/status/?pedestal=entrada-hora
    Compat: acepta ?device_id=... directo si no se manda `pedestal`.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            from .models import Pedestal

            slug = request.query_params.get('pedestal')
            direction = (request.query_params.get('direction') or 'entry').lower()
            ped = Pedestal.resolve(slug=slug) if slug else None
            if ped:
                device_id = (ped.barrier_device_id_exit or ped.barrier_device_id) \
                    if direction == 'exit' else ped.barrier_device_id
            else:
                device_id = request.query_params.get('device_id', 'PEDESTAL_ENTRADA_HORA')

            # Conectar a Redis (cliente reutilizado vía fábrica central)
            r = get_redis()

            # Obtener estado actual de Redis
            state_key = f"barrier:state:{device_id}"
            state_data = r.get(state_key)

            if state_data:
                barrier_state = json.loads(state_data)
                return Response({
                    'success': True,
                    'device_id': device_id,
                    'status': barrier_state.get('status', 'UNKNOWN'),
                    'relay': barrier_state.get('relay', 'R1'),
                    'source': barrier_state.get('source', 'unknown'),
                    'timestamp': barrier_state.get('timestamp'),
                }, status=status.HTTP_200_OK)
            else:
                return Response({
                    'success': True,
                    'device_id': device_id,
                    'status': 'UNKNOWN',
                    'message': 'No hay información de estado disponible'
                }, status=status.HTTP_200_OK)

        except redis.ConnectionError as e:
            return Response({
                'success': False,
                'error': 'No se pudo conectar a Redis',
                'detail': str(e)
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except Exception as e:
            return Response({
                'success': False,
                'error': 'Error al obtener estado',
                'detail': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class BarrierControlAPIView(APIView):
    """
    API para controlar la barrera remotamente desde la caja o pedestal

    POST /api/settings/barrier/open/
    {
        "pedestal": "entrada-hora",  // slug del pedestal; el server resuelve el device_id
        "direction": "entry"          // entry|exit (exit solo en bidireccional)
    }
    Compat: si no se manda `pedestal`, acepta `device_id` + `relay` directos.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            from .models import Pedestal

            # Fuente de verdad: el pedestal (BD). El front manda el slug, el server
            # resuelve device_id/relay. `device_id` directo queda como compatibilidad.
            slug = request.data.get('pedestal')
            direction = (request.data.get('direction') or 'entry').lower()
            ped = Pedestal.resolve(slug=slug) if slug else None
            if ped:
                if direction == 'exit':
                    device_id = ped.barrier_device_id_exit or ped.barrier_device_id
                else:
                    device_id = ped.barrier_device_id
                relay = ped.barrier_relay or 'R1'
            else:
                device_id = request.data.get('device_id', 'PEDESTAL_ENTRADA_HORA')
                relay = request.data.get('relay', 'R1')

            # Conectar a Redis (cliente reutilizado vía fábrica central)
            r = get_redis()

            # Publicar comando de apertura
            command_data = {
                'command': 'OPEN',
                'relay': relay,
                'device_id': device_id,
                'timestamp': now().isoformat(),
                'requested_by': request.user.username
            }

            r.publish('barrier:command', json.dumps(command_data))

            return Response({
                'success': True,
                'message': f'Comando de apertura enviado a {device_id}',
                'relay': relay,
                'requested_by': request.user.username
            }, status=status.HTTP_200_OK)

        except redis.ConnectionError as e:
            return Response({
                'success': False,
                'error': 'No se pudo conectar a Redis',
                'detail': str(e)
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except Exception as e:
            return Response({
                'success': False,
                'error': 'Error al enviar comando',
                'detail': str(e)
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# =====================================
# Pedestales (CRUD — form de configuración)
# =====================================
class PedestalListView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Panel de configuración de pedestales (fuente de verdad del cableado)."""
    template_name = 'settings/pedestals/index.html'
    login_url = 'login'
    permission_required = 'settings.change_pedestal'
    raise_exception = True
    parent_breadcrumb = SettingsIndexView
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Pedestales", None)]


class PedestalDataTableView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """DataTable server-side de pedestales."""
    login_url = 'login'
    permission_required = 'settings.view_pedestal'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "")

        queryset = Pedestal.objects.all()

        if search_value:
            queryset = queryset.filter(
                Q(name__icontains=search_value) |
                Q(slug__icontains=search_value) |
                Q(barrier_device_id__icontains=search_value) |
                Q(camera_patente__icontains=search_value)
            )

        total_records = Pedestal.objects.count()
        filtered_records = queryset.count()
        queryset = queryset[start:start + length]

        data = []
        for ped in queryset:
            data.append({
                'id': ped.id,
                'name': ped.name,
                'slug': ped.slug,
                'kind': ped.get_kind_display(),
                'barrier_device_id': ped.barrier_device_id,
                'printer_station_id': ped.printer_station_id or '-',
                'camera_patente': ped.camera_patente or '-',
                'is_active': ped.is_active,
                'is_default': ped.is_default,
            })

        return JsonResponse({
            'draw': draw,
            'recordsTotal': total_records,
            'recordsFiltered': filtered_records,
            'data': data,
        })


class PedestalCreateAPIView(APIView):
    """Crea un pedestal."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = PedestalSerializer(data=request.data)
        if serializer.is_valid():
            ped = serializer.save()
            return Response({
                'message': 'Pedestal creado correctamente',
                'pedestal': PedestalSerializer(ped).data,
            }, status=status.HTTP_201_CREATED)
        return Response({
            'message': 'Error al crear el pedestal',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)


class PedestalDetailAPIView(APIView):
    """Detalle de un pedestal."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pedestal_id):
        try:
            ped = Pedestal.objects.get(id=pedestal_id)
        except Pedestal.DoesNotExist:
            return Response({'message': 'Pedestal no encontrado'}, status=status.HTTP_404_NOT_FOUND)
        return Response(PedestalSerializer(ped).data, status=status.HTTP_200_OK)


class PedestalUpdateAPIView(APIView):
    """Actualiza un pedestal."""
    permission_classes = [IsAuthenticated]

    def put(self, request, pedestal_id):
        try:
            ped = Pedestal.objects.get(id=pedestal_id)
        except Pedestal.DoesNotExist:
            return Response({'message': 'Pedestal no encontrado'}, status=status.HTTP_404_NOT_FOUND)

        serializer = PedestalSerializer(ped, data=request.data, partial=True)
        if serializer.is_valid():
            ped = serializer.save()
            return Response({
                'message': 'Pedestal actualizado correctamente',
                'pedestal': PedestalSerializer(ped).data,
            }, status=status.HTTP_200_OK)
        return Response({
            'message': 'Error al actualizar el pedestal',
            'errors': serializer.errors,
        }, status=status.HTTP_400_BAD_REQUEST)


class PedestalDeleteAPIView(APIView):
    """Elimina un pedestal."""
    permission_classes = [IsAuthenticated]

    def delete(self, request, pedestal_id):
        try:
            ped = Pedestal.objects.get(id=pedestal_id)
        except Pedestal.DoesNotExist:
            return Response({'message': 'Pedestal no encontrado'}, status=status.HTTP_404_NOT_FOUND)
        name = ped.name
        ped.delete()
        return Response({'message': f'Pedestal "{name}" eliminado correctamente'}, status=status.HTTP_200_OK)
