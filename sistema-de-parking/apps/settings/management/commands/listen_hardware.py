"""
Management command unificado para escuchar todos los canales de Redis relacionados
con hardware y detecciones OCR.

Este comando escucha múltiples canales simultáneamente:
- hardware:heartbeat: Estado de dispositivos (OCR, impresoras, barreras, pedestales)
- ocr:detections: Detecciones de patentes en tiempo real

Uso:
    python manage.py listen_hardware
    python manage.py listen_hardware --host=192.168.1.10 --port=6379
"""

import json
import redis
import time
from core.redis_pool import get_redis_listener
import threading
import signal
import sys
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime
from django.core.management.base import BaseCommand
from django.conf import settings
from django.utils.timezone import now, make_aware
from django.utils.dateparse import parse_datetime
from django.core.cache import cache
from django.db import connection as db_connection
from apps.settings.models import HardwareDevice, OCRSystemStatus


class Command(BaseCommand):
    help = 'Escucha canales de Redis para hardware y detecciones OCR (comando unificado)'

    def __init__(self):
        super().__init__()
        self._heartbeat_counters = {}
        self._last_device_data = {}
        # Última asignación rol→cámara sincronizada por device (evita escribir BD
        # en cada heartbeat; solo sincroniza cuando cambia el mapeo).
        self._last_ocr_roles = {}
        self._shutdown = False
        self.logger = None
        self._setup_logging()

    def add_arguments(self, parser):
        parser.add_argument(
            '--host',
            type=str,
            default=settings.REDIS_HOST,
            help='Host de Redis'
        )
        parser.add_argument(
            '--port',
            type=int,
            default=settings.REDIS_PORT,
            help='Puerto de Redis'
        )

    def _setup_logging(self):
        """
        Configura el sistema de logging con archivo rotativo.
        Los logs se guardan en logs/listen_hardware.log
        """
        # Crear directorio de logs si no existe
        log_dir = Path(settings.BASE_DIR) / 'logs'
        log_dir.mkdir(exist_ok=True)

        log_file = log_dir / 'listen_hardware.log'

        # Configurar logger
        self.logger = logging.getLogger('listen_hardware')
        self.logger.setLevel(logging.DEBUG)

        # Evitar duplicar handlers si se reinicia el comando
        if self.logger.handlers:
            self.logger.handlers.clear()

        # Handler para archivo con rotación (max 10MB, 5 archivos)
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=10*1024*1024,  # 10MB
            backupCount=5,
            encoding='utf-8'
        )
        file_handler.setLevel(logging.DEBUG)

        # Handler para consola (solo INFO y superior)
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.INFO)

        # Formato detallado para archivo
        file_formatter = logging.Formatter(
            '%(asctime)s | %(levelname)-8s | %(threadName)-15s | %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )

        # Formato simple para consola
        console_formatter = logging.Formatter('%(levelname)s: %(message)s')

        file_handler.setFormatter(file_formatter)
        console_handler.setFormatter(console_formatter)

        self.logger.addHandler(file_handler)
        self.logger.addHandler(console_handler)

        self.logger.info('=' * 80)
        self.logger.info('Sistema de logging inicializado')
        self.logger.info(f'Archivo de log: {log_file}')
        self.logger.info('=' * 80)

    def handle(self, *args, **options):
        redis_host = options['host']
        redis_port = options['port']

        # Configurar handler para señales (Ctrl+C, kill, etc.)
        def signal_handler(signum, frame):
            signal_name = 'SIGINT' if signum == signal.SIGINT else 'SIGTERM'
            self.logger.warning(f'Señal {signal_name} recibida. Iniciando apagado...')
            self.stdout.write(self.style.WARNING(f'\n\n⏹ Señal {signal_name} recibida. Deteniendo listeners...'))
            self._shutdown = True

        # Registrar handlers de señales
        signal.signal(signal.SIGINT, signal_handler)
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, signal_handler)

        self.logger.info(f'Iniciando listen_hardware con Redis {redis_host}:{redis_port}')

        self.stdout.write(self.style.SUCCESS(
            f'🔗 Conectando a Redis en {redis_host}:{redis_port}...'
        ))

        try:
            # Conectar a Redis
            self.logger.debug(f'Intentando conexión a Redis: host={redis_host}, port={redis_port}, db={settings.REDIS_DB}')
            self.redis_client = get_redis_listener()

            # Test de conexión
            self.redis_client.ping()
            self.logger.info('✓ Conexión a Redis establecida exitosamente')
            self.stdout.write(self.style.SUCCESS('✓ Conexión a Redis exitosa\n'))

            # Listar canales a escuchar
            self.logger.info(f'Canales a escuchar: {settings.HARDWARE_REDIS_CHANNEL}, ocr:detections')
            self.stdout.write(self.style.SUCCESS('📡 Canales a escuchar:'))
            self.stdout.write(f'   • {settings.HARDWARE_REDIS_CHANNEL} (estado de hardware)')
            self.stdout.write(f'   • ocr:detections (detecciones de patentes)\n')

            # Listar dispositivos registrados
            self._list_registered_devices()

            # Crear threads para cada canal
            threads = []

            # Thread 1: Hardware heartbeat
            self.logger.debug('Creando thread para hardware heartbeat')
            hardware_thread = threading.Thread(
                target=self._listen_hardware_channel,
                daemon=True,
                name='HardwareListener'
            )
            threads.append(hardware_thread)

            # Thread 2: OCR detections
            self.logger.debug('Creando thread para OCR detections')
            detections_thread = threading.Thread(
                target=self._listen_detections_channel,
                daemon=True,
                name='DetectionsListener'
            )
            threads.append(detections_thread)

            # Iniciar threads
            self.logger.info(f'Iniciando {len(threads)} listener threads...')
            self.stdout.write(self.style.SUCCESS('🚀 Iniciando listeners...\n'))
            for thread in threads:
                thread.start()
                self.logger.debug(f'Thread {thread.name} iniciado')

            self.stdout.write(self.style.WARNING('Presiona Ctrl+C para detener\n'))
            self.logger.info('Todos los listeners están activos. Esperando mensajes...')

            # Mantener el proceso principal vivo
            try:
                while not self._shutdown:
                    for thread in threads:
                        thread.join(timeout=1.0)
                        if not thread.is_alive() and not self._shutdown:
                            self.logger.error(f'Thread {thread.name} se detuvo inesperadamente')
                            raise RuntimeError(f'Thread {thread.name} murió inesperadamente')
            except KeyboardInterrupt:
                self.logger.warning('KeyboardInterrupt capturado')
                self._shutdown = True

        except redis.ConnectionError as e:
            self.logger.error(f'Error de conexión a Redis: {e}', exc_info=True)
            self.stdout.write(self.style.ERROR(
                f'✗ No se pudo conectar a Redis: {e}'
            ))
        except redis.TimeoutError as e:
            self.logger.error(f'Timeout al conectar con Redis: {e}', exc_info=True)
            self.stdout.write(self.style.ERROR(
                f'✗ Timeout al conectar con Redis: {e}'
            ))
        except Exception as e:
            self.logger.error(f'Error inesperado: {e}', exc_info=True)
            self.stdout.write(self.style.ERROR(
                f'✗ Error inesperado: {e}'
            ))
        finally:
            self._shutdown = True
            self.logger.info('Apagando listeners...')

            # Dar tiempo a los threads para terminar
            if 'threads' in locals():
                for thread in threads:
                    if thread.is_alive():
                        self.logger.debug(f'Esperando que termine {thread.name}...')
                        thread.join(timeout=2.0)
                        if thread.is_alive():
                            self.logger.warning(f'Thread {thread.name} no terminó a tiempo')

            self.logger.info('Listeners detenidos. Comando finalizado.')
            self.stdout.write(self.style.SUCCESS('✓ Listeners detenidos'))

    def _list_registered_devices(self):
        """
        Lista todos los dispositivos de hardware registrados en la base de datos
        """
        try:
            devices = HardwareDevice.objects.filter(is_active=True).order_by('device_type', 'name')
            device_count = devices.count()

            self.stdout.write(self.style.SUCCESS(f'\n📋 Dispositivos registrados ({device_count}):'))
            self.logger.info(f'Listando {device_count} dispositivos registrados')

            if device_count == 0:
                self.stdout.write(self.style.WARNING('   ⚠ No hay dispositivos registrados'))
                self.logger.warning('No hay dispositivos de hardware registrados en la base de datos')
                return

            # Agrupar por tipo
            current_type = None
            for device in devices:
                if current_type != device.device_type:
                    current_type = device.device_type
                    self.stdout.write(f'\n   {device.get_device_type_display()}:')

                # Determinar color según estado
                if device.status == 'ONLINE':
                    status_color = self.style.SUCCESS
                    status_icon = '🟢'
                elif device.status == 'OFFLINE':
                    status_color = self.style.ERROR
                    status_icon = '🔴'
                elif device.status == 'ERROR':
                    status_color = self.style.ERROR
                    status_icon = '⚠️'
                else:
                    status_color = self.style.WARNING
                    status_icon = '🟡'

                # Info del dispositivo
                last_hb = ''
                if device.last_heartbeat:
                    time_since = (now() - device.last_heartbeat).total_seconds()
                    if time_since < 60:
                        last_hb = f' (hace {int(time_since)}s)'
                    elif time_since < 3600:
                        last_hb = f' (hace {int(time_since/60)}m)'
                    else:
                        last_hb = f' (hace {int(time_since/3600)}h)'

                device_info = f'     {status_icon} [{device.device_id}] {device.name} - {device.status}{last_hb}'
                self.stdout.write(status_color(device_info))

                # Log adicional si hay ubicación
                if device.location:
                    self.stdout.write(f'        📍 {device.location}')

            self.stdout.write('')  # Línea en blanco
            self.logger.info(f'Dispositivos listados: {device_count}')

        except Exception as e:
            self.logger.error(f'Error al listar dispositivos: {e}', exc_info=True)
            self.stdout.write(self.style.ERROR(f'✗ Error al listar dispositivos: {e}'))
        finally:
            # Cerrar conexión DB
            db_connection.close()

    def _interruptible_sleep(self, seconds):
        """Espera `seconds` pero corta apenas se pide _shutdown."""
        slept = 0
        while slept < seconds and not self._shutdown:
            time.sleep(1)
            slept += 1

    def _run_channel_listener(self, channel, handler, tag):
        """Escucha `channel` con reconexión automática hasta _shutdown.

        FIX: la versión anterior, ante redis.ConnectionError, hacía
        `self._shutdown = True; break` → el thread moría → el loop principal
        mataba el comando entero. Es decir, cualquier reinicio de Redis/Memurai
        (incluido el reinicio SEMANAL de los domingos 3am) tiraba listen_hardware.
        Ahora reconecta con backoff (5→60s) y sigue; nunca mata el comando.
        `handler(data: dict)` procesa cada mensaje; sus errores se tragan.
        """
        self.logger.info(f'[{tag}] Thread iniciado para {channel}')
        delay = 5
        max_delay = 60
        pubsub = None
        while not self._shutdown:
            try:
                pubsub = self.redis_client.pubsub()
                pubsub.subscribe(channel)
                self.logger.info(f'[{tag}] Suscripción exitosa a {channel}')
                self.stdout.write(self.style.SUCCESS(f'✓ [{tag}] Escuchando {channel}'))
                delay = 5  # reset backoff tras suscripción OK

                while not self._shutdown:
                    message = pubsub.get_message(timeout=1.0)
                    if message and message['type'] == 'message':
                        try:
                            handler(json.loads(message['data']))
                        except json.JSONDecodeError as e:
                            self.logger.error(f'[{tag}] JSON inválido: {e}. Data: {message.get("data")}')
                        except Exception as e:
                            self.logger.error(f'[{tag}] Error procesando mensaje: {e}', exc_info=True)

            except Exception as e:
                if self._shutdown:
                    break
                self.logger.error(f'[{tag}] Conexión/pubsub caído: {e}. Reconectando en {delay}s...', exc_info=True)
                self.stdout.write(self.style.WARNING(f'⚠️  [{tag}] Redis caído. Reconectando en {delay}s...'))
                try:
                    if pubsub:
                        pubsub.close()
                except Exception:
                    pass
                pubsub = None
                self._interruptible_sleep(delay)
                delay = min(delay * 2, max_delay)

        if pubsub:
            try:
                pubsub.close()
            except Exception:
                pass
        self.logger.info(f'[{tag}] Thread terminado')

    def _listen_hardware_channel(self):
        """Thread: canal de hardware (heartbeats), con reconexión automática."""
        self._run_channel_listener(
            settings.HARDWARE_REDIS_CHANNEL, self._process_hardware_message, 'Hardware'
        )

    def _listen_detections_channel(self):
        """Thread: canal de detecciones OCR, con reconexión automática."""
        self._run_channel_listener(
            'ocr:detections', self._process_detection_message, 'Detecciones'
        )

    def _process_hardware_message(self, data):
        """
        Procesa un mensaje recibido de un dispositivo de hardware

        Args:
            data: Diccionario con los datos del mensaje
                {
                    'device_id': 'ocr_entrada_01',
                    'action': 'started'|'stopped'|'heartbeat',
                    'status': 'running'|'stopped',
                    'timestamp': '2025-11-09T12:28:06.903947',
                    'device_data': {...}
                }
        """
        device_id = data.get('device_id')
        action = data.get('action', 'unknown')
        status = data.get('status', 'unknown')
        timestamp = data.get('timestamp')
        device_data = data.get('device_data', {})

        self.logger.debug(f'[Hardware] Procesando mensaje: device_id={device_id}, action={action}')

        # Validar que venga el device_id
        if not device_id:
            self.logger.warning('[Hardware] Mensaje sin device_id recibido')
            self.stdout.write(self.style.ERROR(
                '[Hardware] ✗ Mensaje sin device_id. Ignorando.'
            ))
            return

        # Buscar el dispositivo en la BD
        try:
            device = HardwareDevice.get_by_device_id(device_id)
        except Exception as e:
            self.logger.error(f'[Hardware] Error al buscar dispositivo {device_id}: {e}', exc_info=True)
            raise

        if not device:
            self.logger.warning(f'[Hardware] Dispositivo no encontrado en BD: {device_id}')
            self.stdout.write(self.style.WARNING(
                f'[Hardware] ⚠ Dispositivo no encontrado: {device_id}. Ignorando mensaje.'
            ))
            return

        # Determinar nuevo estado según la acción
        new_status = 'ONLINE' if action in ['started', 'heartbeat'] else 'OFFLINE'
        self.logger.debug(f'[Hardware] Nuevo estado para {device_id}: {new_status}')

        # Parsear timestamp
        parsed_timestamp = None
        if timestamp:
            try:
                parsed_timestamp = parse_datetime(timestamp)
                if parsed_timestamp and parsed_timestamp.tzinfo is None:
                    parsed_timestamp = make_aware(parsed_timestamp)
                self.logger.debug(f'[Hardware] Timestamp parseado: {parsed_timestamp}')
            except Exception as e:
                self.logger.warning(f'[Hardware] Error al parsear timestamp {timestamp}: {e}')
                self.stdout.write(self.style.WARNING(
                    f'[Hardware] ⚠ Error al parsear timestamp: {e}. Usando timestamp de Django.'
                ))

        # Actualizar el dispositivo
        try:
            self.logger.debug(f'[Hardware] Actualizando dispositivo {device_id} en BD')
            device.update_heartbeat(
                timestamp=parsed_timestamp,
                device_data=device_data,
                status=new_status
            )
            self.logger.debug(f'[Hardware] Dispositivo {device_id} actualizado exitosamente')
        except Exception as e:
            self.logger.error(f'[Hardware] Error al actualizar dispositivo {device_id}: {e}', exc_info=True)
            raise

        # Sincronizar estado global del sistema OCR para APIs/UX
        if device.device_type == 'OCR':
            try:
                self.logger.debug('[Hardware] Actualizando estado global OCR')
                ocr_status = OCRSystemStatus.get_status()
                ocr_status.last_heartbeat = parsed_timestamp or now()
                ocr_status.is_connected = new_status == 'ONLINE'
                if device_data:
                    ocr_status.cameras_status = device_data.get(
                        'cameras',
                        ocr_status.cameras_status
                    )
                ocr_status.save(update_fields=[
                    'last_heartbeat',
                    'is_connected',
                    'cameras_status',
                    'updated_at'
                ])
                self.logger.debug('[Hardware] Estado global OCR actualizado')
            except Exception as e:
                self.logger.error(f'[Hardware] Error al actualizar estado OCR: {e}', exc_info=True)
                raise

            # Autosync rol→cámara: el OCR publica el rol de cada cámara en el
            # heartbeat; acá poblamos/actualizamos OCRCamera sin tipear nombres.
            # Nunca rompe el loop de heartbeat (errores quedan en log).
            try:
                if device_data:
                    self._sync_ocr_camera_roles(device_id, device_data.get('cameras', {}))
            except Exception as e:
                self.logger.error(f'[Hardware] Error en autosync de roles OCR: {e}', exc_info=True)

        # Logs según la acción
        device_name = f"{device.get_device_type_display()} '{device.name}'"

        if action == 'started':
            self.stdout.write(self.style.SUCCESS(
                f'[Hardware] 🟢 {device_name} INICIADO - {timestamp}'
            ))

        elif action == 'stopped':
            self.stdout.write(self.style.WARNING(
                f'[Hardware] 🔴 {device_name} DETENIDO - {timestamp}'
            ))

        elif action == 'heartbeat':
            # Contadores individuales por dispositivo
            if device_id not in self._heartbeat_counters:
                self._heartbeat_counters[device_id] = 0

            self._heartbeat_counters[device_id] += 1

            # Mostrar solo cada 10 heartbeats para no saturar la consola
            if self._heartbeat_counters[device_id] % 10 == 0:
                self.stdout.write(
                    f'[Hardware] 💓 {device_name} Heartbeat #{self._heartbeat_counters[device_id]} - {timestamp}'
                )

        # Mostrar datos específicos del dispositivo si cambiaron
        if device_data:
            self._log_device_data(device_id, device_name, device_data)

        # IMPORTANTE: Cerrar la conexión de Django después de cada operación
        # Esto evita que se acumulen conexiones en threads de larga duración
        db_connection.close()
        self.logger.debug(f'[Hardware] Conexión DB cerrada después de procesar {device_id}')

    def _process_detection_message(self, data):
        """
        Procesa una detección OCR recibida desde Redis.

        Args:
            data: Diccionario con los datos de la detección
                {
                    'camera_name': 'ocr 1' | 'Categorizacion' | ...,
                    'tipo_deteccion': 'plate' | 'vehicle',
                    'deteccion': 'ABC123' | 'Auto',
                    'timestamp': '2025-12-15 10:30:45.123'
                }
        """
        camera_name = data.get('camera_name', '')
        tipo_deteccion = data.get('tipo_deteccion', '')
        deteccion = data.get('deteccion', '')
        timestamp_str = data.get('timestamp', '')

        # Validar datos básicos
        if not camera_name or not deteccion:
            self.stdout.write(self.style.WARNING(
                '[Detecciones] ⚠ Detección incompleta. Ignorando.'
            ))
            return

        if tipo_deteccion == 'plate':
            # Cámara pedestal ("OCR") usa cache especial; resto: cache general + log
            if camera_name.upper() == 'OCR':
                self._store_ocr_detection_for_pedestal(camera_name, deteccion, timestamp_str)
            else:
                normalized = deteccion.replace(' ', '').strip().upper()
                try:
                    cache.set('ocr:latest_plate', {
                        'license_plate': normalized,
                        'camera_name': camera_name,
                        'timestamp': timestamp_str,
                        'detected_at': now().isoformat()
                    }, timeout=60)
                except Exception as e:
                    self.logger.warning(f'[Detecciones] Error guardando patente en cache: {e}')
                self.stdout.write(
                    f'[Detecciones] 📷 {camera_name}: Patente {normalized} - {timestamp_str}'
                )

        elif tipo_deteccion == 'vehicle':
            self._store_vehicle_type_detection(camera_name, deteccion, timestamp_str)

        else:
            return

        # Publicar evento combinado al canal SSE para que /ticket y /ticket/panel lo muestren
        self._publish_ocr_detection_event(camera_name, tipo_deteccion, deteccion, timestamp_str)

        # IMPORTANTE: Cerrar la conexión de Django después de cada operación
        # El cache puede usar la DB según configuración
        db_connection.close()
        self.logger.debug('[Detecciones] Conexión DB cerrada después de procesar detección')

    def _store_ocr_detection_for_pedestal(self, camera_name, license_plate, timestamp_str):
        """
        Almacena la detección de la cámara OCR en cache para uso en el pedestal.

        La patente detectada estará disponible para el frontend del pedestal
        durante 60 segundos.

        Args:
            camera_name: Nombre de la cámara
            license_plate: Patente detectada
            timestamp_str: Timestamp de la detección
        """
        self.logger.debug(f'[Detecciones] Guardando patente en cache: {license_plate}')

        # Normalizar patente - eliminar TODOS los espacios (no solo los del inicio/final)
        license_plate = license_plate.replace(' ', '').strip().upper()
        self.logger.debug(f'[Detecciones] Patente normalizada: {license_plate}')

        # Guardar en cache con TTL de 60 segundos
        cache_key = 'ocr:latest_plate'
        cache_data = {
            'license_plate': license_plate,
            'camera_name': camera_name,
            'timestamp': timestamp_str,
            'detected_at': now().isoformat()
        }

        try:
            cache.set(cache_key, cache_data, timeout=60)
            self.logger.info(f'[Detecciones] Patente guardada en cache: {license_plate} (TTL: 60s)')
        except Exception as e:
            self.logger.error(f'[Detecciones] Error al guardar en cache: {e}', exc_info=True)
            raise

        self.stdout.write(self.style.SUCCESS(
            f'[Detecciones] 🎯 [PEDESTAL] Patente almacenada: {license_plate} - {timestamp_str}'
        ))

        # Log para debugging
        self.stdout.write(
            f'[Detecciones]    Cache key: {cache_key} | TTL: 60s'
        )

    def _store_vehicle_type_detection(self, camera_name, vehicle_type, timestamp_str):
        """Almacena el tipo de vehículo detectado en cache (TTL 30s)."""
        try:
            cache.set('ocr:latest_vehicle_type', {
                'vehicle_type': vehicle_type,
                'camera_name': camera_name,
                'timestamp': timestamp_str,
                'detected_at': now().isoformat()
            }, timeout=30)
            self.logger.info(f'[Detecciones] Tipo vehículo guardado: {vehicle_type} | cam: {camera_name}')
        except Exception as e:
            self.logger.warning(f'[Detecciones] Error guardando tipo vehículo en cache: {e}')
        self.stdout.write(
            f'[Detecciones] 🚗 {camera_name}: {vehicle_type} - {timestamp_str}'
        )

    def _publish_ocr_detection_event(self, camera_name, tipo_deteccion, deteccion, timestamp_str):
        """Publica evento ocr_detection a tickets:events para que el SSE lo reenvíe al frontend."""
        try:
            plate_data = cache.get('ocr:latest_plate') or {}
            vehicle_data = cache.get('ocr:latest_vehicle_type') or {}

            event = {
                'event': 'ocr_detection',
                'camera_name': camera_name,
                'tipo_deteccion': tipo_deteccion,
                'deteccion': deteccion,
                'timestamp': timestamp_str,
                'latest_plate': plate_data.get('license_plate'),
                'latest_vehicle_type': vehicle_data.get('vehicle_type'),
            }
            self.redis_client.publish('tickets:events', json.dumps(event))
            self.logger.debug(f'[Detecciones] Evento ocr_detection publicado: cam={camera_name} det={deteccion}')
        except Exception as e:
            self.logger.warning(f'[Detecciones] Error publicando ocr_detection a SSE: {e}')

    def _sync_ocr_camera_roles(self, device_id, cameras):
        """
        Sincroniza OCRCamera a partir de los roles que el OCR publica por cámara
        en el heartbeat. Hace al OCR la fuente de verdad del binding rol→cámara,
        evitando tipear nombres a mano en el panel.

        Comportamiento:
          - Cámara con rol no vacío → upsert OCRCamera(name) y set role.
          - Mantiene el invariante "un rol activo = una cámara": al asignar un rol
            a una cámara, lo quita de cualquier otra que lo tuviera.
          - Cámara con rol vacío → NO toca su asignación (respeta lo manual).
          - Garantiza que exista la OCRRole (catálogo) de cada key vista.
        Solo escribe cuando el mapeo cambió respecto del último heartbeat.
        """
        if not isinstance(cameras, dict) or not cameras:
            return

        # Mapeo actual nombre→rol (solo cámaras que reportan rol no vacío).
        current = {}
        for name, status in cameras.items():
            if not isinstance(status, dict):
                continue
            role = (status.get('role') or '').strip()
            if role:
                current[name.strip()] = role

        # Sin cambios respecto del último sync → no tocar BD.
        if self._last_ocr_roles.get(device_id) == current:
            return

        from apps.settings.models import OCRCamera, OCRRole

        for name, role in current.items():
            if not name:
                continue
            # Asegurar que el catálogo tenga la key (para que el panel la liste).
            try:
                OCRRole.objects.get_or_create(
                    key=role,
                    defaults={'label': role, 'is_active': True}
                )
            except Exception:
                pass

            # Mantener unicidad del rol: quitarlo de otras cámaras.
            try:
                OCRCamera.objects.filter(role=role).exclude(name=name).update(role=OCRCamera.ROLE_NONE)
            except Exception:
                pass

            cam, created = OCRCamera.objects.get_or_create(
                name=name,
                defaults={'role': role, 'is_active': True}
            )
            if not created and cam.role != role:
                cam.role = role
                cam.save(update_fields=['role', 'updated_at'])

            if created:
                self.stdout.write(self.style.SUCCESS(
                    f"[Hardware] 🎥 OCRCamera autodescubierta: '{name}' → rol '{role}'"
                ))
                self.logger.info(f"[Hardware] OCRCamera creada por autosync: '{name}' rol '{role}'")
            elif cam.role == role:
                self.logger.debug(f"[Hardware] OCRCamera '{name}' rol '{role}' (autosync)")

        self._last_ocr_roles[device_id] = current

    def _log_device_data(self, device_id, device_name, device_data):
        """
        Registra datos específicos del dispositivo (cámaras, sensores, etc.)

        Args:
            device_id: ID del dispositivo
            device_name: Nombre del dispositivo
            device_data: Diccionario con los datos del dispositivo
        """
        last_data = self._last_device_data.get(device_id, {})

        # Verificar si hay cámaras en device_data
        cameras = device_data.get('cameras', {})
        if cameras:
            last_cameras = last_data.get('cameras', {})

            for camera_name, status in cameras.items():
                last_camera_status = last_cameras.get(camera_name, {})

                # Solo mostrar si el estado cambió
                if status != last_camera_status:
                    connected = status.get('connected', False)
                    error = status.get('error')

                    if connected:
                        self.stdout.write(self.style.SUCCESS(
                            f'[Hardware]   📷 {camera_name}: Conectada'
                        ))
                    else:
                        error_msg = f' - {error}' if error else ''
                        self.stdout.write(self.style.ERROR(
                            f'[Hardware]   📷 {camera_name}: Desconectada{error_msg}'
                        ))

        # Guardar el último estado
        self._last_device_data[device_id] = device_data
