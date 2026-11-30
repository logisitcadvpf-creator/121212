"""
Management command para apertura automática de barrera en salida.

Funcionalidad:
- Escucha detecciones OCR de la cámara "salida por hora" desde Redis
- Compara patentes detectadas con tickets cerrados dentro de la tolerancia (SALIDA_TOLERANCIA_MINUTOS)
- Si hay match >= 50%, envía comando para abrir la barrera automáticamente

Uso:
    python manage.py auto_exit_barrier

Para correr como servicio:
    python manage.py auto_exit_barrier --daemon
"""

from django.core.management.base import BaseCommand
from django.utils import timezone
from django.conf import settings
from django.db import close_old_connections, connection
from apps.ticket.models import Ticket, FrequentClient, FrequentClientEvent
from apps.ticket.helpers import reentry
import redis
from core.redis_pool import get_redis_listener
import json
import time
import logging
import logging.handlers
import os
from datetime import timedelta
from difflib import SequenceMatcher
from apps.ticket.helpers import plate_match
from apps.ticket.helpers.salida_real import registrar_salida

# Logger de archivo: startup + bucle van al log, solo arranque y errores a consola
_LOG_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),  # commands/
    '..', '..', '..', '..',                      # commands→management→ticket→apps→parking
    'logs'
)
_LOG_DIR = os.path.normpath(_LOG_DIR)


def _get_logger() -> logging.Logger:
    log = logging.getLogger('auto_exit_barrier')
    if log.handlers:
        return log
    log.setLevel(logging.DEBUG)
    os.makedirs(_LOG_DIR, exist_ok=True)
    fmt = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s',
                            datefmt='%Y-%m-%d %H:%M:%S')
    # INFO rotativo 14 días
    info_h = logging.handlers.TimedRotatingFileHandler(
        os.path.join(_LOG_DIR, 'auto_exit_barrier.log'),
        when='midnight', interval=1, backupCount=14, encoding='utf-8'
    )
    info_h.setLevel(logging.INFO)
    info_h.setFormatter(fmt)
    # WARNING/ERROR 30 días
    warn_h = logging.handlers.TimedRotatingFileHandler(
        os.path.join(_LOG_DIR, 'auto_exit_barrier_warnings.log'),
        when='midnight', interval=1, backupCount=30, encoding='utf-8'
    )
    warn_h.setLevel(logging.WARNING)
    warn_h.setFormatter(fmt)
    log.addHandler(info_h)
    log.addHandler(warn_h)
    # NO añadimos console handler: self.stdout.write() cubre el arranque
    return log


class Command(BaseCommand):
    help = 'Servicio de apertura automática de barrera basado en OCR y tickets cerrados'

    def add_arguments(self, parser):
        parser.add_argument(
            '--daemon',
            action='store_true',
            help='Correr en modo daemon (loop infinito)',
        )
        parser.add_argument(
            '--check-interval',
            type=int,
            default=2,
            help='Intervalo de verificación en segundos (default: 2)',
        )
        parser.add_argument(
            '--match-threshold',
            type=float,
            default=0.8,
            help='Umbral de similitud (default: 0.8 = 80%%). Solo con PLATE_MATCH_RULE=SIMILITUD; por defecto rige la regla C',
        )
        parser.add_argument(
            '--ticket-window',
            type=int,
            default=settings.SALIDA_TOLERANCIA_MINUTOS,
            help='Minutos para salir después de pagar (default: SALIDA_TOLERANCIA_MINUTOS)',
        )
        parser.add_argument(
            '--camera-name',
            type=str,
            default=None,
            help='Nombre de la cámara OCR a monitorear. Si se omite, se resuelve '
                 'desde el Pedestal SALIDA_HORA activo (camera_patente).',
        )
        parser.add_argument(
            '--pedestal-device-id',
            type=str,
            default=None,
            help='Device ID del pedestal de salida. Si se omite, se resuelve '
                 'desde el Pedestal SALIDA_HORA activo (barrier_device_id).',
        )

        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Modo seco para todas las salidas: registra "abriría X" sin mandar OPEN.',
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.redis_client = None
        self.pubsub = None
        self.last_processed_plates = {}  # Cache en memoria: anti-spam de variaciones OCR idénticas (60s)
        self.cache_ttl = 60
        self.log = _get_logger()
        self.routes = {}
        self._route = {}
        self.dry_run = False

    def handle(self, *args, **options):
        self.stdout.write(self.style.SUCCESS('🚀 Iniciando servicio de apertura automática de barrera...'))

        # Obtener configuración
        daemon_mode = options['daemon']
        check_interval = options['check_interval']
        self.match_threshold = options['match_threshold']
        self.ticket_window = options['ticket_window']

        # camera_name y pedestal_device_id: flag CLI explícito tiene prioridad;
        # si vienen en None, se resuelven desde el Pedestal SALIDA_HORA de la DB.
        self.dry_run = bool(options.get('dry_run'))
        if options['camera_name'] is None and options['pedestal_device_id'] is None:
            # Una ruta por cada Pedestal SALIDA_HORA activo con cámara
            # (cámara → su barrera). Una cámara nunca abre la barrera de otra salida.
            self.routes = self._resolve_exit_routes()
        else:
            self.routes = {}
        if self.routes:
            first = next(iter(self.routes.values()))
            self.camera_name, self.pedestal_device_id = first['camera'], first['device_id']
        else:
            # Comportamiento original: una sola salida (flags CLI o Pedestal SALIDA_HORA por defecto)
            self.camera_name, self.pedestal_device_id = self._resolve_exit_config(
                options['camera_name'], options['pedestal_device_id']
            )
            self.routes = {self.camera_name: {'camera': self.camera_name, 'device_id': self.pedestal_device_id,
                                              'slug': '-', 'relay': 'R1', 'channel': 'barrier:command',
                                              'dry': self.dry_run}}
        self._route = next(iter(self.routes.values()))
        for r in self.routes.values():
            modo = 'SECO (solo registra)' if r['dry'] else 'REAL'
            self.log.info('Ruta salida: cámara "%s" → %s [%s] relay=%s modo=%s',
                          r['camera'], r['device_id'], r['slug'], r['relay'], modo)
            self.stdout.write(f'  🚧 Cámara "{r["camera"]}" → {r["device_id"]} ({r["slug"]}) {modo}')

        # Conectar a Redis
        if not self.connect_redis():
            self.stdout.write(self.style.ERROR('❌ No se pudo conectar a Redis. Abortando.'))
            return

        self.stdout.write(self.style.SUCCESS(f'✓ Conectado a Redis'))
        self.stdout.write(f'  📹 Cámara: {self.camera_name}')
        self.stdout.write(f'  🎯 Umbral de match: {self.match_threshold * 100}%')
        self.stdout.write(f'  ⏱️  Ventana de tickets: {self.ticket_window} minutos')
        self.stdout.write(f'  🚧 Pedestal ID: {self.pedestal_device_id}')

        # Suscribirse al canal de detecciones OCR
        try:
            self.pubsub = self.redis_client.pubsub()
            self.pubsub.subscribe('ocr:detections')
            self.stdout.write(self.style.SUCCESS('✓ Suscrito al canal ocr:detections'))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'❌ Error al suscribirse a Redis: {e}'))
            return

        if daemon_mode:
            self.stdout.write(self.style.WARNING('🔄 Modo daemon activado. Presiona Ctrl+C para detener.'))
            self.run_daemon()
        else:
            self.stdout.write('🔍 Modo single-check. Ejecutando verificación única...')
            self.check_once()

    def _resolve_exit_routes(self):
        """{camera_patente: ruta} de cada Pedestal SALIDA_HORA activo con cámara y barrera.

        AUTO_EXIT_DRY_RUN_SLUGS (.env, lista por comas, o '*') marca salidas en modo
        seco: se registra "abriría X" pero no se manda el OPEN ni se marca el ticket.
        """
        routes = {}
        try:
            from apps.settings.models import Pedestal
            dry_slugs = {s.strip() for s in str(getattr(settings, 'AUTO_EXIT_DRY_RUN_SLUGS', '') or '').split(',') if s.strip()}
            for ped in Pedestal.objects.filter(kind=Pedestal.KIND_SALIDA_HORA, is_active=True).order_by('id'):
                cam = (ped.camera_patente or '').strip()
                dev = (ped.barrier_device_id or '').strip()
                if not cam or not dev:
                    self.log.warning('Pedestal %s sin camera_patente/barrier_device_id: sin apertura automática', ped.slug)
                    continue
                if cam in routes:
                    self.log.error('Cámara "%s" asignada a dos salidas (%s y %s): se usa solo la primera',
                                   cam, routes[cam]['slug'], ped.slug)
                    continue
                routes[cam] = {
                    'camera': cam, 'device_id': dev, 'slug': ped.slug,
                    'relay': (getattr(ped, 'barrier_relay', '') or 'R1').strip() or 'R1',
                    'channel': (getattr(ped, 'barrier_command_channel', '') or 'barrier:command').strip() or 'barrier:command',
                    'dry': self.dry_run or '*' in dry_slugs or ped.slug in dry_slugs,
                }
        except Exception as e:
            self.log.warning('No se pudieron resolver las salidas desde la DB: %s', e)
        return routes

    def _resolve_exit_config(self, camera_name_opt, device_id_opt):
        """Resuelve (camera_name, device_id) de la barrera de salida.

        Prioridad por campo:
          1. Flag CLI explícito (override manual).
          2. Pedestal SALIDA_HORA activo en la DB (camera_patente / barrier_device_id).
          3. Defaults históricos ("Salida" / "PEDESTAL_SALIDA_HORA") con warning,
             para no romper en una DB sin pedestales configurados.
        """
        DEFAULT_CAMERA = 'Salida'
        DEFAULT_DEVICE = 'PEDESTAL_SALIDA_HORA'

        camera_name = camera_name_opt
        device_id = device_id_opt

        if camera_name is None or device_id is None:
            ped = None
            try:
                from apps.settings.models import Pedestal
                ped = Pedestal.resolve(kind=Pedestal.KIND_SALIDA_HORA)
            except Exception as e:
                self.log.warning('No se pudo resolver Pedestal SALIDA_HORA desde la DB: %s', e)

            if camera_name is None:
                cam = (getattr(ped, 'camera_patente', '') or '').strip()
                if cam:
                    camera_name = cam
                else:
                    camera_name = DEFAULT_CAMERA
                    self.log.warning(
                        'Pedestal SALIDA_HORA sin camera_patente; usando default "%s"', DEFAULT_CAMERA)
                    self.stdout.write(self.style.WARNING(
                        f'⚠️  camera_name no configurado en la DB; usando default "{DEFAULT_CAMERA}"'))

            if device_id is None:
                dev = (getattr(ped, 'barrier_device_id', '') or '').strip()
                if dev:
                    device_id = dev
                else:
                    device_id = DEFAULT_DEVICE
                    self.log.warning(
                        'Pedestal SALIDA_HORA sin barrier_device_id; usando default "%s"', DEFAULT_DEVICE)
                    self.stdout.write(self.style.WARNING(
                        f'⚠️  device_id no configurado en la DB; usando default "{DEFAULT_DEVICE}"'))

        return camera_name, device_id

    def connect_redis(self):
        """Conecta a Redis usando configuración de Django"""
        try:
            # Obtener configuración de Redis desde settings o usar defaults
            redis_host = getattr(settings, 'REDIS_HOST', 'localhost')
            redis_port = getattr(settings, 'REDIS_PORT', 6379)
            redis_db = getattr(settings, 'REDIS_DB', 1)
            redis_password = getattr(settings, 'REDIS_PASSWORD', None)

            self.redis_client = get_redis_listener(db=redis_db, socket_timeout=5)

            # Test de conexión
            self.redis_client.ping()
            return True
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Error conectando a Redis: {e}'))
            return False

    def _ensure_subscribed(self):
        """(Re)conecta a Redis y suscribe el pubsub a ocr:detections.
        Devuelve True solo si quedó conectado Y suscrito."""
        try:
            if self.pubsub:
                try:
                    self.pubsub.close()
                except Exception:
                    pass
                self.pubsub = None
            if not self.connect_redis():
                return False
            self.pubsub = self.redis_client.pubsub()
            self.pubsub.subscribe('ocr:detections')
            return True
        except Exception as e:
            self.log.error('Error al (re)suscribirse a Redis: %s', e)
            self.pubsub = None
            return False

    def _reconnect_loop(self):
        """Reintenta reconectar+suscribir con backoff hasta lograrlo.
        Solo sale cuando quedó listo, o propaga KeyboardInterrupt para frenar.
        Clave del fix: NO se rinde tras un intento; si Redis todavía no levantó
        (connect_redis()==False) sigue reintentando en vez de dejar el pubsub
        cerrado y matar el daemon."""
        delay = 5
        max_delay = 60
        while True:
            if self._ensure_subscribed():
                self.stdout.write(self.style.SUCCESS('✓ Reconectado a Redis'))
                self.log.info('Reconectado a Redis y resuscrito a ocr:detections')
                return
            self.log.warning('Redis no disponible todavía. Reintentando en %ds...', delay)
            self.stdout.write(self.style.WARNING(f'⚠️  Redis no disponible. Reintentando en {delay}s...'))
            time.sleep(delay)
            delay = min(delay * 2, max_delay)

    def run_daemon(self):
        """Loop infinito resiliente.

        Ninguna excepción salvo KeyboardInterrupt mata el daemon: ante cualquier
        error de Redis/pubsub se reconecta y resuscribe (con backoff) y continúa.
        process_ocr_detection ya traga sus propios errores, así que lo único que
        llega acá son fallas de conexión/pubsub.
        """
        while True:
            try:
                while True:
                    if self.pubsub is None:
                        # Forzar el camino de reconexión en vez de explotar con AttributeError
                        raise redis.ConnectionError('pubsub no inicializado')
                    message = self.pubsub.get_message(timeout=1)
                    if message and message['type'] == 'message':
                        self.process_ocr_detection(message['data'])
            except KeyboardInterrupt:
                self.stdout.write(self.style.WARNING('\n⚠️  Interrupción detectada. Cerrando...'))
                self.cleanup()
                return
            except Exception as e:
                # ConnectionError o el error genérico de un pubsub cerrado: NO se
                # mata el daemon, se reconecta y se sigue.
                self.log.error('Error en daemon (se reintenta reconexión): %s', e, exc_info=True)
                self.stdout.write(self.style.WARNING('⚠️  Error de Redis. Reconectando...'))
                self._reconnect_loop()

    def check_once(self):
        """Ejecuta una verificación única y termina"""
        # Obtener última detección de la cámara desde Redis (si existe)
        # Este modo es más para testing
        self.stdout.write('Este modo requiere ejecutar en daemon. Use --daemon')

    def process_ocr_detection(self, message_data):
        """
        Procesa una detección OCR y verifica si debe abrir la barrera

        Args:
            message_data: JSON string con datos de la detección OCR
        """
        try:
            # Parsear mensaje
            detection = json.loads(message_data)

            camera_name = detection.get('camera_name')
            detection_type = detection.get('tipo_deteccion')
            detected_plate = detection.get('deteccion')
            timestamp = detection.get('timestamp')
            is_average = detection.get('is_average', False)

            # Filtrar solo detecciones de la cámara objetivo, tipo 'plate' y que sean PROMEDIOS
            if detection_type != 'plate' or not is_average:
                return
            route = self.routes.get(camera_name)
            if route is None:
                # Sin rutas cargadas (uso directo, sin handle): una sola salida, la de self.camera_name.
                if self.routes or camera_name != self.camera_name:
                    return
                route = {'camera': self.camera_name, 'device_id': self.pedestal_device_id, 'slug': '-',
                         'relay': 'R1', 'channel': 'barrier:command', 'dry': self.dry_run}
            # La salida de ESTA cámara: todo lo que sigue (apertura, foto, eventos)
            # usa solo su barrera. El bucle es de un solo hilo.
            self._route = route
            self.camera_name, self.pedestal_device_id = route['camera'], route['device_id']

            # Verificar si ya procesamos esta patente recientemente (cache anti-duplicados)
            if self.is_recently_processed(detected_plate):
                return

            self.log.info('[%s] Patente detectada: %s', timestamp, detected_plate)

            # Cerrar conexiones viejas antes de hacer queries
            close_old_connections()

            # ── 0) Pase re-entrante vigente de esa patente exacta.
            if self.salida_con_pase(detected_plate):
                return

            # ── 1) Abonado: si la patente está listada como abonado ACTIVO, abre.
            # El vencimiento del frecuente no se contempla; el autorizado vencido
            # no está en la lista (get_active_subscribers, #7).
            # Se evalúa ANTES que el flujo por hora para no perderse cuando no hay
            # tickets cerrados recientes (ese camino hace return temprano más abajo).
            subscriber_match = self.find_subscriber_match(detected_plate, self.get_active_subscribers())
            if subscriber_match and subscriber_match[1] < 1.0 and \
                    Ticket.objects.filter(license_plate=self.normalize_plate(detected_plate), status='OPEN').exists():
                # La lectura no es exacta y esa patente tiene un ticket por hora abierto:
                # es otro auto parecido al abonado, no el abonado.
                self.log.info(
                    'IGNORADO abonado: %s se parece a %s pero tiene ticket OPEN — es otro auto',
                    detected_plate, subscriber_match[0].license_plate
                )
                subscriber_match = None
            if subscriber_match:
                subscriber, similarity = subscriber_match
                self.log.info(
                    'MATCH abonado: %s → %s (%s) similitud %.1f%%',
                    detected_plate, subscriber.license_plate, subscriber.profile_type, similarity * 100
                )
                self.open_barrier_subscriber(subscriber, detected_plate, similarity)
                self.mark_as_processed(detected_plate)
                return

            # ── 2) Por hora: match contra tickets cerrados (flujo original).
            # Buscar tickets cerrados en los últimos N minutos
            closed_tickets = self.get_recent_closed_tickets()

            if not closed_tickets:
                self.log.info('Sin tickets cerrados en los últimos %s minutos', self.ticket_window)
                return

            self.log.info('Comparando contra %s tickets cerrados...', len(closed_tickets))

            # Comparar patente detectada con tickets cerrados
            best_match = self.find_best_match(detected_plate, closed_tickets)

            if best_match:
                ticket, similarity = best_match
                self.log.info(
                    'MATCH: %s → ticket %s (similitud: %.1f%%)',
                    ticket.license_plate, ticket.ticket_number, similarity * 100
                )

                # Un ticket de salida se usa una sola vez
                if self.is_ticket_already_used(ticket.ticket_number):
                    return

                # Verificar que no haya ticket OPEN para la patente del ticket cerrado:
                # cubre el caso en que el mismo auto re-ingresó dentro de la ventana de 20 min.
                if Ticket.objects.filter(license_plate=ticket.license_plate, status='OPEN').exists():
                    self.log.info(
                        'IGNORADO: %s (patente del ticket) tiene un OPEN activo — re-ingreso del mismo auto',
                        ticket.license_plate
                    )
                    return

                # Verificar que la patente DETECTADA por el OCR tampoco tenga ticket OPEN:
                # cubre el caso en que el OCR vio a un auto diferente cuya patente era
                # suficientemente similar (falso positivo por umbral bajo).
                if Ticket.objects.filter(license_plate=detected_plate, status='OPEN').exists():
                    self.log.info(
                        'IGNORADO: %s (patente detectada) tiene un OPEN activo — auto diferente con patente similar',
                        detected_plate
                    )
                    return

                # Abrir barrera
                self.open_barrier(ticket, detected_plate, similarity)

                # Marcar en cache y en Redis como ya usado
                self.mark_as_processed(detected_plate)
                self.mark_ticket_as_used(ticket.ticket_number)
            else:
                self.log.info('Sin match para %s (umbral >= %.0f%%)',
                              detected_plate, self.match_threshold * 100)

        except json.JSONDecodeError as e:
            self.log.error('Error parseando JSON: %s', e)
        except Exception as e:
            self.log.error('Error procesando detección: %s', e, exc_info=True)
            # Cerrar conexión problemática
            if connection.connection:
                connection.close()

    def get_recent_closed_tickets(self):
        """
        Obtiene tickets cerrados (pagados o anulados) en los últimos N minutos.
        En un anulado, exit_time es la hora de la anulación.

        Returns:
            QuerySet de tickets cerrados con patentes
        """
        cutoff_time = timezone.now() - timedelta(minutes=self.ticket_window)

        tickets = Ticket.objects.filter(
            status__in=Ticket.ESTADOS_SALIDA,
            exit_time__gte=cutoff_time,
            license_plate__isnull=False,
            reentry_until__isnull=True,  # los pases tienen su propio camino
        ).exclude(
            license_plate=''
        ).order_by('-exit_time')

        return tickets

    def get_active_subscribers(self):
        """Abonados activos. Query en vivo por detección promediada (poco
        frecuentes) → un alta de abonado aplica sin reiniciar el daemon.

        El vencimiento del FRECUENTE no se contempla (abre igual). El AUTORIZADO
        con fecha límite pasada queda afuera (#7) y sigue por la lógica de tickets;
        el autorizado sin fecha límite (NULL) abre como siempre."""
        return (
            FrequentClient.objects.filter(is_active=True)
            .exclude(license_plate='')
            .exclude(
                profile_type=FrequentClient.PROFILE_AUTHORIZED,
                subscription_end__lt=timezone.now(),
            )
        )

    def find_subscriber_match(self, detected_plate, subscribers):
        """Mejor abonado por similitud de patente (mismo criterio y umbral que tickets).

        Returns:
            Tuple (subscriber, similarity) si hay match >= threshold, None si no.
        """
        if plate_match.rule_c_enabled():
            return self._match_rule_c(detected_plate, subscribers, 'abonado')

        best_match = None
        best_similarity = 0.0

        detected_normalized = self.normalize_plate(detected_plate)

        for sub in subscribers:
            if not sub.license_plate:
                continue

            sub_normalized = self.normalize_plate(sub.license_plate)
            similarity = self.calculate_similarity(detected_normalized, sub_normalized)

            if similarity >= self.match_threshold and similarity > best_similarity:
                best_similarity = similarity
                best_match = (sub, similarity)

        return best_match

    def find_best_match(self, detected_plate, tickets):
        """
        Encuentra el mejor match entre la patente detectada y los tickets

        Args:
            detected_plate: Patente detectada por OCR
            tickets: QuerySet de tickets cerrados

        Returns:
            Tuple (ticket, similarity) si hay match >= threshold, None si no
        """
        if plate_match.rule_c_enabled():
            return self._match_rule_c(detected_plate, tickets, 'ticket')

        best_match = None
        best_similarity = 0.0

        # Normalizar patente detectada
        detected_normalized = self.normalize_plate(detected_plate)

        for ticket in tickets:
            if not ticket.license_plate:
                continue

            # Normalizar patente del ticket
            ticket_normalized = self.normalize_plate(ticket.license_plate)

            # Calcular similitud
            similarity = self.calculate_similarity(detected_normalized, ticket_normalized)

            if similarity >= self.match_threshold and similarity > best_similarity:
                best_similarity = similarity
                best_match = (ticket, similarity)

        return best_match

    def _match_rule_c(self, detected_plate, candidates, label):
        """Regla C (exacta o un casillero distinto) contra abonados o tickets.

        Returns:
            Tuple (candidato, similarity) o None.
        """
        match, similarity, reason = plate_match.match_plate(
            detected_plate, candidates, key=lambda c: c.license_plate
        )
        if match:
            return match, similarity
        if reason:
            self.log.info('REGLA C - %s no abre como %s: %s', detected_plate, label, reason)
        return None

    def normalize_plate(self, plate):
        """
        Normaliza una patente para comparación
        - Convierte a mayúsculas
        - Elimina espacios y caracteres especiales

        Args:
            plate: Patente a normalizar

        Returns:
            Patente normalizada
        """
        if not plate:
            return ''

        # Convertir a mayúsculas y eliminar espacios/guiones
        normalized = plate.upper().replace(' ', '').replace('-', '')

        # Eliminar caracteres no alfanuméricos
        normalized = ''.join(c for c in normalized if c.isalnum())

        return normalized

    def calculate_similarity(self, plate1, plate2):
        """
        Calcula la similitud entre dos patentes usando SequenceMatcher

        Args:
            plate1: Primera patente (normalizada)
            plate2: Segunda patente (normalizada)

        Returns:
            Float entre 0.0 y 1.0 indicando similitud
        """
        return SequenceMatcher(None, plate1, plate2).ratio()

    def open_barrier(self, ticket, detected_plate, similarity):
        """
        Envía comando para abrir la barrera vía Redis

        Args:
            ticket: Ticket que hizo match
            detected_plate: Patente detectada por OCR
            similarity: Nivel de similitud
        """
        abierta = False
        try:
            import uuid
            now_iso = timezone.now().isoformat()

            command_data = {
                'device_id': self.pedestal_device_id,
                'command': 'OPEN',
                'relay': self._route.get('relay', 'R1'),
                'reason': 'auto_exit_ocr',
                'ticket_id': ticket.id,
                'ticket_number': ticket.ticket_number,
                'license_plate_ocr': detected_plate,
                'license_plate_ticket': ticket.license_plate,
                'similarity': float(similarity),
                'timestamp': now_iso
            }

            if self._route.get('dry'):
                self.log.info('SECO: abriría %s [%s] por cámara "%s" (ticket %s, OCR %s)',
                              self.pedestal_device_id, self._route.get('slug'), self.camera_name,
                              ticket.ticket_number, detected_plate)
                return False

            # Publicar comando a Redis
            self.redis_client.publish(self._route.get('channel', 'barrier:command'), json.dumps(command_data))

            self.log.info('BARRERA ABIERTA → %s (ticket %s)', self.pedestal_device_id, ticket.ticket_number)
            abierta = True
            registrar_salida(ticket.id, self.camera_name)

            # Escribir evento para la pantalla HTML (salida_abonados.html lo consume vía polling)
            event_data = {
                'event_id': str(uuid.uuid4()),
                'license_plate_ocr': detected_plate,
                'license_plate_ticket': ticket.license_plate,
                'ticket_number': ticket.ticket_number,
                'similarity': float(similarity),
                'triggered_at': now_iso,
            }
            self.redis_client.setex(
                'salida_abonados:barrier_event',
                15,  # TTL 15 segundos — suficiente para que el HTML lo pesque
                json.dumps(event_data)
            )
            self.log.info('Evento publicado en Redis para pantalla HTML')

            # Opcional: Registrar en log o crear evento de auditoría
            self.log_barrier_event(ticket, detected_plate, similarity)
            return True

        except Exception as e:
            self.log.error('Error enviando comando de apertura: %s', e, exc_info=True)
            return abierta

    def salida_con_pase(self, detected_plate):
        """Si la lectura corresponde a un pase vigente abre la barrera y devuelve True."""
        pase = reentry.pase_vigente_por_patente(self.normalize_plate(detected_plate))
        if pase is None:
            return False
        self.log.info('PASE RE-ENTRANTE: %s sale con %s', detected_plate, pase.ticket_number)
        if self.open_barrier(pase, detected_plate, 1.0):
            reentry.registrar_movimiento(pase, entrada=False, camera_name='Salida',
                                         patente=self.normalize_plate(detected_plate), opened_by='ocr')
        self.mark_as_processed(detected_plate)
        return True

    def open_barrier_subscriber(self, subscriber, detected_plate, similarity):
        """Envía el comando OPEN para un abonado que sale.

        Misma barrera (device_id) que la salida por hora — es la salida mixta — pero
        sin ticket asociado. Premisa: si es abonado activo, abre siempre.
        """
        try:
            import uuid
            now_iso = timezone.now().isoformat()

            command_data = {
                'device_id': self.pedestal_device_id,
                'command': 'OPEN',
                'relay': self._route.get('relay', 'R1'),
                'reason': 'auto_exit_subscriber',
                'subscriber_id': subscriber.id,
                'subscriber_name': getattr(subscriber, 'full_name', ''),
                'profile_type': subscriber.profile_type,
                'license_plate_ocr': detected_plate,
                'license_plate_subscriber': subscriber.license_plate,
                'similarity': float(similarity),
                'timestamp': now_iso,
            }

            if self._route.get('dry'):
                self.log.info('SECO: abriría %s [%s] por cámara "%s" (abonado %s, OCR %s)',
                              self.pedestal_device_id, self._route.get('slug'), self.camera_name,
                              subscriber.license_plate, detected_plate)
                return

            # Publicar comando a Redis
            self.redis_client.publish(self._route.get('channel', 'barrier:command'), json.dumps(command_data))

            self.log.info('BARRERA ABIERTA (abonado) → %s (%s)',
                          self.pedestal_device_id, subscriber.license_plate)

            # Evento para la pantalla HTML de salida (misma key/polling que por hora)
            event_data = {
                'event_id': str(uuid.uuid4()),
                'source': 'subscriber',
                'license_plate_ocr': detected_plate,
                'license_plate_subscriber': subscriber.license_plate,
                'subscriber_name': getattr(subscriber, 'full_name', ''),
                'similarity': float(similarity),
                'triggered_at': now_iso,
            }
            self.redis_client.setex(
                'salida_abonados:barrier_event',
                15,  # TTL 15s — suficiente para que el HTML lo pesque
                json.dumps(event_data)
            )

            # Registrar en la tabla + panel (FrequentClientEvent + SSE salida_abonados:events)
            self.register_exit_event(subscriber, detected_plate, similarity)

        except Exception as e:
            self.log.error('Error enviando comando de apertura (abonado): %s', e, exc_info=True)

    def register_exit_event(self, subscriber, detected_plate, similarity):
        """Registra la salida del abonado como FrequentClientEvent y notifica al panel.

        Es el equivalente de salida a lo que hace pedestal_frecuentes en la entrada:
        crea la fila (event_type='EXIT_SUCCESS') que consume el panel y publica el SSE
        'subscriber_exit' en salida_abonados:events para el refresco en vivo. El
        anti-duplicado global (is_recently_processed, 60s) ya evita filas repetidas.
        """
        try:
            close_old_connections()

            matched = subscriber.license_plate if subscriber.license_plate != detected_plate else None
            event = FrequentClientEvent.objects.create(
                event_type='EXIT_SUCCESS',
                camera_name=self.camera_name,
                license_plate=detected_plate,
                subscriber=subscriber,
                subscriber_name=getattr(subscriber, 'full_name', None),
                ocr_confidence=float(similarity),
                matched_plate=matched,
                opened_by='ocr',
            )

            # Notificar al panel en tiempo real (mismo contrato que la entrada)
            self.redis_client.publish(
                'salida_abonados:events',
                json.dumps({'event': 'subscriber_exit', 'event_id': event.id, 'timestamp': time.time()})
            )
            self.log.info('Evento EXIT_SUCCESS registrado (id=%s) y notificado al panel', event.id)

        except Exception as e:
            # No es crítico: si falla el registro, la barrera ya abrió igual.
            self.log.error('Error registrando evento de salida de abonado: %s', e, exc_info=True)
            if connection.connection:
                connection.close()

    def log_barrier_event(self, ticket, detected_plate, similarity):
        """
        Registra el evento de apertura automática para auditoría

        Args:
            ticket: Ticket asociado
            detected_plate: Patente detectada
            similarity: Similitud del match
        """
        # Aquí podrías crear un modelo de auditoría si lo necesitas
        # Por ahora solo lo logueamos en consola
        pass

    def is_recently_processed(self, plate):
        """
        Verifica si una patente fue procesada recientemente

        Args:
            plate: Patente a verificar

        Returns:
            True si fue procesada en los últimos cache_ttl segundos
        """
        normalized = self.normalize_plate(plate)
        current_time = time.time()

        # Limpiar cache de entradas viejas
        self.last_processed_plates = {
            p: t for p, t in self.last_processed_plates.items()
            if current_time - t < self.cache_ttl
        }

        return normalized in self.last_processed_plates

    def mark_as_processed(self, plate):
        """
        Marca una patente como procesada

        Args:
            plate: Patente a marcar
        """
        normalized = self.normalize_plate(plate)
        self.last_processed_plates[normalized] = time.time()

    def is_ticket_already_used(self, ticket_number):
        """
        Verifica en Redis si este ticket ya abrió la barrera de salida.
        Un ticket de salida se usa una sola vez: aunque el OCR lo siga viendo,
        no debe volver a abrir la barrera.

        Returns:
            True si el ticket ya fue usado (existe la clave en Redis)
        """
        key = f'auto_exit_barrier:used:{ticket_number}'
        if self.redis_client.exists(key):
            self.log.info('IGNORADO: ticket %s ya usado para abrir salida', ticket_number)
            return True
        return False

    def mark_ticket_as_used(self, ticket_number):
        """
        Marca en Redis que este ticket ya abrió la barrera.
        TTL 24h: cubre el día de operación y se limpia solo.
        """
        if getattr(self, '_route', {}).get('dry'):
            return  # modo seco: no consumir el ticket (la apertura real tiene que poder usarlo)
        key = f'auto_exit_barrier:used:{ticket_number}'
        self.redis_client.setex(key, 86400, '1')

    def cleanup(self):
        """Limpia recursos al terminar"""
        if self.pubsub:
            try:
                self.pubsub.unsubscribe()
                self.pubsub.close()
            except:
                pass

        if self.redis_client:
            try:
                self.redis_client.close()
            except:
                pass

        self.stdout.write(self.style.SUCCESS('✓ Recursos liberados correctamente'))
