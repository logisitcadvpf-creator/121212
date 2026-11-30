from django.shortcuts import render, redirect
from django.http import JsonResponse, HttpResponse, HttpResponseBadRequest, StreamingHttpResponse
from django.utils.timezone import localtime, now as timezone_now
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView
from django.views import View
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect, csrf_exempt
from django.conf import settings

from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from rest_framework_simplejwt.tokens import RefreshToken

import io
import json
import logging
import time
import redis
from core.redis_pool import get_redis

from apps.ticket.models import Ticket, VehicleType
from view_breadcrumbs import BaseBreadcrumbMixin

# Logger para pedestal
logger = logging.getLogger('apps.home.pedestal')


# -------------------------
# Autenticación (sesiones)
# -------------------------
@method_decorator(csrf_protect, name="dispatch")
class CustomLoginView(View):
    template_name = "home/login.html"

    def get(self, request, *args, **kwargs):
        return render(request, self.template_name)

    def post(self, request, *args, **kwargs):
        # Acepta 'user' (tu HTML actual) o 'username'
        username = request.POST.get("user") or request.POST.get("username")
        password = request.POST.get("password")

        user = authenticate(request, username=username, password=password)
        if user is not None:
            auth_login(request, user)  # crea sesión

            # Convenio (desde el celular): sesión larga que sobrevive al
            # cierre del navegador, y directo a su página. El resto, como siempre.
            from apps.settings.models import es_usuario_convenio
            if es_usuario_convenio(user):
                request.session.set_expiry(settings.CONVENIO_SESSION_HORAS * 3600)
                return redirect("convenio")

            # Redirigir según el rol del usuario
            if user.groups.filter(name='Cajero').exists():
                # Si es cajero, redirigir al dashboard de caja
                return redirect("cashier:dashboard")
            else:
                # Si no es cajero, redirigir al dashboard general
                return redirect("index")
        return render(request, self.template_name, {"error": "Usuario o contraseña incorrectos."})


class SessionLogoutView(View):
    """
    Logout de sesión tradicional para panel HTML.
    GET o POST -> cierra sesión y redirige al login.
    """
    def get(self, request, *args, **kwargs):
        auth_logout(request)
        return redirect("login")

    def post(self, request, *args, **kwargs):
        auth_logout(request)
        return redirect("login")


# -------------------------
# Vistas de plantilla
# -------------------------
class IndexView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):

    template_name = "home/index.html"
    login_url = "login"
    crumbs = []
    breadcrumb_title = "Home"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Determinar si el usuario es cajero (no admin)
        is_cashier = (
            self.request.user.groups.filter(name='Cajero').exists()
            and not self.request.user.is_staff
        )
        context['is_cashier'] = is_cashier
        return context


class ProfileView(LoginRequiredMixin, TemplateView):
    template_name = "home/profile.html"
    login_url = "login"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["bienvenido"] = "Hola desde django"
        return ctx


class SetStationView(LoginRequiredMixin, View):
    """
    Vista para configurar el station_id en la sesión del usuario.
    POST /set-station/ con {station_id: "PEDESTAL"} o {station_id: "CAJA_01"}
    """
    login_url = "login"

    def post(self, request, *args, **kwargs):
        station_id = request.POST.get('station_id') or request.GET.get('station_id')

        if not station_id:
            return JsonResponse({
                "success": False,
                "error": "station_id es requerido"
            }, status=400)

        # Guardar en sesión
        request.session['station_id'] = station_id
        request.session.modified = True

        return JsonResponse({
            "success": True,
            "message": f"Estación configurada como {station_id}",
            "station_id": station_id
        })

    def get(self, request, *args, **kwargs):
        """Ver el station_id actual"""
        station_id = request.session.get('station_id', None)
        return JsonResponse({
            "station_id": station_id,
            "message": "No configurado" if not station_id else f"Configurado como {station_id}"
        })


class EntradaHoraView(TemplateView):
    """Vista del pedestal de entrada por hora (emite e imprime el ticket).

    Identificada por slug en la URL (/entrada-por-hora/<slug>) → soporta N pedestales,
    cada uno con su cableado (impresora/barrera) en el modelo Pedestal. Sin slug usa
    el pedestal por defecto del tipo. El slug se inyecta en la página y el JS lo manda
    en cada llamada (create / rfid) para que el backend use el cableado correcto.
    """
    template_name = "home/entrada_hora.html"

    def get_context_data(self, **kwargs):
        from apps.settings.models import Pedestal
        ctx = super().get_context_data(**kwargs)
        Pedestal.ensure_defaults()
        ped = Pedestal.resolve(slug=kwargs.get('slug'), kind=Pedestal.KIND_ENTRADA_HORA)
        ctx['pedestal_slug'] = ped.slug if ped else (kwargs.get('slug') or 'entrada-hora')
        ctx['pedestal_name'] = ped.name if ped else 'Entrada por hora'
        return ctx


class PedestalAbonadosView(TemplateView):
    """Vista del pedestal de abonados (bidireccional: entrada y salida)"""
    template_name = "home/pedestal_abonados.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['debug'] = settings.DEBUG
        return ctx


class EntradaMixtaView(TemplateView):
    """Vista del pedestal de ENTRADA MIXTA: fusiona público por hora
    (botón → emite e imprime ticket) con abonados (OCR/RFID → barrera sola).

    Identificada por slug en la URL (/entrada/<slug>) → soporta N entradas, cada
    una con su cableado (barrera/impresora/cámaras) en el modelo Pedestal. El slug
    se inyecta en la página y el JS lo manda en cada llamada (create / rfid) y lo
    usa para suscribirse a su canal SSE (pedestal:<slug>:events).
    """
    template_name = "home/entrada_mixta.html"

    def get_context_data(self, **kwargs):
        from apps.settings.models import Pedestal
        ctx = super().get_context_data(**kwargs)
        Pedestal.ensure_defaults()
        ped = Pedestal.resolve(slug=kwargs.get('slug'), kind=Pedestal.KIND_ENTRADA_MIXTA)
        ctx['pedestal_slug'] = ped.slug if ped else (kwargs.get('slug') or 'entrada-mixta')
        ctx['pedestal_name'] = ped.name if ped else 'Entrada'
        ctx['debug'] = settings.DEBUG
        return ctx


class SalidaHoraView(TemplateView):
    """Vista del pedestal de salida por hora (ticket QR/barcode + RFID + abonados).

    Resuelve el Pedestal de salida (por slug en la URL, o el default del tipo) e
    inyecta su slug para que el JS lo mande en cada validación RFID → el backend usa
    el cableado correcto (device_id de barrera). Sin pedestal configurado cae a la
    key histórica 'SALIDA'.
    """
    template_name = "home/salida_hora.html"

    def get_context_data(self, **kwargs):
        from apps.settings.models import Pedestal
        ctx = super().get_context_data(**kwargs)
        Pedestal.ensure_defaults()
        ped = Pedestal.resolve(slug=kwargs.get('slug'), kind=Pedestal.KIND_SALIDA_HORA)
        ctx['pedestal_slug'] = ped.slug if ped else 'SALIDA'
        return ctx


@method_decorator(csrf_exempt, name='dispatch')
class EntradaAbonadosLatestPlateView(APIView):
    """
    Endpoint para consultar la última patente detectada por OCR
    para la pantalla de entrada de abonados.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    REDIS_KEY = 'entrada_abonados:latest_detection'

    def get(self, request, *args, **kwargs):
        configured_db = int(getattr(settings, 'REDIS_DB', 0))
        db_candidates = []
        for db in [configured_db, 1, 0]:
            if db not in db_candidates:
                db_candidates.append(db)

        last_redis_error = None
        reached_redis = False

        for db in db_candidates:
            try:
                redis_client = get_redis(db=db, socket_connect_timeout=1, socket_timeout=1)
                raw_data = redis_client.get(self.REDIS_KEY)
                reached_redis = True

                if not raw_data:
                    continue

                payload = json.loads(raw_data)
                return JsonResponse({
                    'success': True,
                    'has_detection': True,
                    'license_plate': payload.get('license_plate', ''),
                    'camera_name': payload.get('camera_name', ''),
                    'source_timestamp': payload.get('source_timestamp', ''),
                    'published_at': payload.get('published_at', ''),
                    'subscriber_name': payload.get('subscriber_name'),
                    'subscription_end': payload.get('subscription_end'),
                    'subscription_status': payload.get('subscription_status'),
                    'is_valid_subscriber': payload.get('is_valid_subscriber', False),
                    'redis_db': db,
                })

            except redis.exceptions.RedisError as e:
                last_redis_error = e
                continue
            except json.JSONDecodeError as e:
                logger.error(f"JSON inválido en key {self.REDIS_KEY}: {e}", exc_info=True)
                return JsonResponse({
                    'success': False,
                    'has_detection': False,
                    'error': 'invalid_payload'
                })
            except Exception as e:
                logger.error(f"Error obteniendo patente de entrada abonados: {e}", exc_info=True)
                return JsonResponse({
                    'success': False,
                    'has_detection': False,
                    'error': 'unexpected_error'
                })

        if last_redis_error and not reached_redis:
            logger.error(
                f"Redis no disponible consultando {self.REDIS_KEY} (DBs probadas: {db_candidates}): {last_redis_error}",
                exc_info=True
            )
            return JsonResponse({
                'success': False,
                'has_detection': False,
                'error': 'redis_unavailable'
            })

        return JsonResponse({
            'success': True,
            'has_detection': False
        })


@method_decorator(csrf_exempt, name='dispatch')
class SalidaAbonadosLatestPlateView(APIView):
    """
    Endpoint para consultar la última patente detectada por OCR
    para la pantalla de salida de abonados.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    REDIS_KEY = 'salida_abonados:latest_detection'

    def get(self, request, *args, **kwargs):
        configured_db = int(getattr(settings, 'REDIS_DB', 0))
        db_candidates = []
        for db in [configured_db, 1, 0]:
            if db not in db_candidates:
                db_candidates.append(db)

        last_redis_error = None
        reached_redis = False

        for db in db_candidates:
            try:
                redis_client = get_redis(db=db, socket_connect_timeout=1, socket_timeout=1)
                raw_data = redis_client.get(self.REDIS_KEY)
                reached_redis = True

                if not raw_data:
                    continue

                payload = json.loads(raw_data)
                return JsonResponse({
                    'success': True,
                    'has_detection': True,
                    'license_plate': payload.get('license_plate', ''),
                    'camera_name': payload.get('camera_name', ''),
                    'source_timestamp': payload.get('source_timestamp', ''),
                    'published_at': payload.get('published_at', ''),
                    'subscriber_name': payload.get('subscriber_name'),
                    'subscription_end': payload.get('subscription_end'),
                    'subscription_status': payload.get('subscription_status'),
                    'is_valid_subscriber': payload.get('is_valid_subscriber', False),
                    'redis_db': db,
                })

            except redis.exceptions.RedisError as e:
                last_redis_error = e
                continue
            except json.JSONDecodeError as e:
                logger.error(f"JSON inválido en key {self.REDIS_KEY}: {e}", exc_info=True)
                return JsonResponse({
                    'success': False,
                    'has_detection': False,
                    'error': 'invalid_payload'
                })
            except Exception as e:
                logger.error(f"Error obteniendo patente de salida abonados: {e}", exc_info=True)
                return JsonResponse({
                    'success': False,
                    'has_detection': False,
                    'error': 'unexpected_error'
                })

        if last_redis_error and not reached_redis:
            logger.error(
                f"Redis no disponible consultando {self.REDIS_KEY} (DBs probadas: {db_candidates}): {last_redis_error}",
                exc_info=True
            )
            return JsonResponse({
                'success': False,
                'has_detection': False,
                'error': 'redis_unavailable'
            })

        return JsonResponse({
            'success': True,
            'has_detection': False
        })


@method_decorator(csrf_exempt, name='dispatch')
class SalidaAbonadosBarrierEventView(APIView):
    """
    Endpoint de polling para la pantalla salida_abonados.html.
    Lee y elimina atómicamente la key Redis 'salida_abonados:barrier_event'
    que escribe auto_exit_barrier.py al abrir la barrera por OCR.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    REDIS_KEY = 'salida_abonados:barrier_event'

    def get(self, request, *args, **kwargs):
        configured_db = int(getattr(settings, 'REDIS_DB', 0))
        db_candidates = []
        for db in [configured_db, 1, 0]:
            if db not in db_candidates:
                db_candidates.append(db)

        for db in db_candidates:
            try:
                redis_client = get_redis(db=db, socket_connect_timeout=1, socket_timeout=1)
                # GETDEL consume el evento atómicamente: solo un poll lo recibe
                raw_data = redis_client.getdel(self.REDIS_KEY)

                if not raw_data:
                    continue

                payload = json.loads(raw_data)
                return JsonResponse({
                    'success': True,
                    'has_event': True,
                    'event_id': payload.get('event_id', ''),
                    'license_plate_ocr': payload.get('license_plate_ocr', ''),
                    'license_plate_ticket': payload.get('license_plate_ticket', ''),
                    'ticket_number': payload.get('ticket_number', ''),
                    'similarity': payload.get('similarity', 0),
                    'triggered_at': payload.get('triggered_at', ''),
                })

            except redis.exceptions.RedisError:
                continue
            except json.JSONDecodeError as e:
                logger.error(f"JSON inválido en key {self.REDIS_KEY}: {e}", exc_info=True)
                return JsonResponse({'success': False, 'has_event': False, 'error': 'invalid_payload'})
            except Exception as e:
                logger.error(f"Error leyendo barrier event: {e}", exc_info=True)
                return JsonResponse({'success': False, 'has_event': False, 'error': 'unexpected_error'})

        return JsonResponse({'success': True, 'has_event': False})


@method_decorator(csrf_exempt, name='dispatch')
class PedestalHeartbeatView(APIView):
    """
    API para reportar el estado del pedestal (heartbeat).
    Permite que el pedestal informe que está online periódicamente.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        from apps.home.pedestal_redis_client import get_pedestal_client

        try:
            # Obtener información del pedestal
            pedestal_id = request.data.get('pedestal_id', 'pedestal_default')
            client_ip = request.META.get('REMOTE_ADDR')

            metadata = {
                'ip': client_ip,
                'user_agent': request.META.get('HTTP_USER_AGENT', 'unknown'),
                'last_seen': timezone_now().isoformat()
            }

            # Reportar estado online (modo degradado si falla)
            try:
                pedestal_client = get_pedestal_client(pedestal_id=pedestal_id)
                success = pedestal_client.report_online(metadata=metadata)

                # También verificar estado de impresora para informar al frontend
                printer_online = pedestal_client.is_printer_online()
            except Exception as redis_error:
                # Si Redis falla, informar pero no romper
                logger.warning(f"Redis no disponible en heartbeat: {redis_error}")
                success = False
                printer_online = False  # Asumir offline si no podemos verificar

            return JsonResponse({
                "success": True,  # Siempre retornar success=True para el heartbeat
                "redis_available": success,
                "pedestal_id": pedestal_id,
                "printer_online": printer_online,
                "timestamp": timezone_now().isoformat()
            })

        except Exception as e:
            # Error crítico (no relacionado a Redis)
            logger.error(f"Error crítico en heartbeat del pedestal: {e}", exc_info=True)

            # Aún así retornar success para no bloquear el frontend
            return JsonResponse({
                "success": True,
                "redis_available": False,
                "pedestal_id": request.data.get('pedestal_id', 'pedestal_default'),
                "printer_online": False,
                "error": str(e),
                "timestamp": timezone_now().isoformat()
            })


# -------------------------
# API: SSE — detecciones de abonados en tiempo real
# -------------------------
class PedestalSSEView(View):
    """
    Server-Sent Events por pedestal (por slug): streamea las detecciones OCR del
    canal pedestal:<slug>:events. Lo consume la pantalla de entrada mixta para
    mostrar al abonado en tiempo real. El script OCR publica en ese canal.
    """
    KEEPALIVE_INTERVAL = 20

    def get(self, request, slug, *args, **kwargs):
        channel = f'pedestal:{slug}:events'
        response = StreamingHttpResponse(
            self._event_stream(channel),
            content_type='text/event-stream',
        )
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'
        return response

    def _event_stream(self, channel):
        from django.db import close_old_connections
        close_old_connections()

        configured_db = int(getattr(settings, 'REDIS_DB', 0))
        db_candidates = []
        for db in [configured_db, 1, 0]:
            if db not in db_candidates:
                db_candidates.append(db)

        r = None
        for db in db_candidates:
            try:
                candidate = get_redis(db=db, socket_connect_timeout=5, socket_timeout=5)
                candidate.ping()
                r = candidate
                break
            except Exception:
                continue

        if r is None:
            yield 'data: {"error":"redis_unavailable"}\n\n'
            return

        pubsub = r.pubsub()
        pubsub.subscribe(channel)
        last_keepalive = time.time()

        try:
            while True:
                try:
                    msg = pubsub.get_message(timeout=1.0)
                except Exception:
                    break

                if msg and msg['type'] == 'message':
                    yield f'data: {msg["data"]}\n\n'

                if time.time() - last_keepalive >= self.KEEPALIVE_INTERVAL:
                    yield ': keepalive\n\n'
                    last_keepalive = time.time()
        except GeneratorExit:
            pass
        finally:
            try:
                pubsub.unsubscribe()
                pubsub.close()
            except Exception:
                pass
            try:
                r.close()
            except Exception:
                pass


class AbonadosSSEView(View):
    """
    Server-Sent Events: streamea detecciones OCR de entrada/salida de abonados.
    El script pedestal_entrada_abonados.py publica en estos canales Redis.
    El browser se suscribe aquí en lugar de hacer polling.
    """
    CHANNELS = ['entrada_abonados:events', 'salida_abonados:events']
    KEEPALIVE_INTERVAL = 20  # segundos entre keepalives

    def get(self, request, *args, **kwargs):
        response = StreamingHttpResponse(
            self._event_stream(),
            content_type='text/event-stream',
        )
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'  # desactiva buffering en Nginx
        return response

    def _event_stream(self):
        # El stream solo relaya pubsub (no usa DB). Liberamos la conexión DB del
        # request para no retenerla idle durante toda la duración del stream.
        from django.db import close_old_connections
        close_old_connections()

        configured_db = int(getattr(settings, 'REDIS_DB', 0))
        db_candidates = []
        for db in [configured_db, 1, 0]:
            if db not in db_candidates:
                db_candidates.append(db)

        r = None
        for db in db_candidates:
            try:
                candidate = get_redis(db=db, socket_connect_timeout=5, socket_timeout=5)
                candidate.ping()
                r = candidate
                break
            except Exception:
                continue

        if r is None:
            yield 'data: {"error":"redis_unavailable"}\n\n'
            return

        pubsub = r.pubsub()
        pubsub.subscribe(*self.CHANNELS)
        last_keepalive = time.time()

        try:
            while True:
                try:
                    msg = pubsub.get_message(timeout=1.0)
                except Exception:
                    break

                if msg and msg['type'] == 'message':
                    yield f'data: {msg["data"]}\n\n'

                if time.time() - last_keepalive >= self.KEEPALIVE_INTERVAL:
                    yield ': keepalive\n\n'
                    last_keepalive = time.time()

        except GeneratorExit:
            pass
        finally:
            try:
                pubsub.unsubscribe()
                pubsub.close()
            except Exception:
                pass
            try:
                r.close()
            except Exception:
                pass


# -------------------------
# API: logout JWT (blacklist)
# -------------------------
class JWTLogoutView(APIView):
    """
    POST { "refresh": "<token>" }
    Hace blacklist del refresh token (si tenés habilitado el app de blacklist).
    """
    permission_classes = [AllowAny]
    authentication_classes = []  # no requiere auth

    def post(self, request, *args, **kwargs):
        try:
            refresh_token = request.data.get("refresh")
            if not refresh_token:
                return JsonResponse({"error": "Falta refresh token"}, status=400)
            token = RefreshToken(refresh_token)
            token.blacklist()
            return JsonResponse({"message": "Logout exitoso"}, status=200)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def get(self, request, *args, **kwargs):
        return JsonResponse({"detail": "Método no permitido"}, status=405)


# -------------------------
# API: generar QR y PDF
# -------------------------
