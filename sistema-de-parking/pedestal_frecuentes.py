#!/usr/bin/env python3
"""
Script autónomo para Pedestales de Entrada — verificación de clientes frecuentes

Único propósito: detectar por OCR si el vehículo que llega a una ENTRADA es un
cliente frecuente y, en ese caso, abrir la barrera. El público sin abono saca
ticket con el botón (lo maneja Django, no este script). No interviene en la salida.

Flujo:
1. Escucha detecciones OCR en Redis (canal: ocr:detections)
2. Filtra las cámaras de patente de los pedestales de ENTRADA (ruteo desde la BD)
3. Valida patente contra base de datos PostgreSQL (tabla: ticket_frequentclient)
4. Si es cliente frecuente → abre barrera (relay R1)
5. Registra todos los eventos en logs

Dependencias:
    pip install redis psycopg2-binary python-decouple

Uso:
    python pedestal_frecuentes.py
"""

import redis
import psycopg2
import json
import time
import sys
import logging
import logging.handlers
import os
import threading
import ctypes
import base64
import uuid
from difflib import SequenceMatcher
from datetime import datetime, timezone, timedelta
from decouple import config

# Configurar Django para acceso a modelos
import django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from django.utils.timezone import localtime as django_localtime
from apps.ticket.models import FrequentClient, FrequentClientEvent
from apps.ticket.helpers import reentry
from apps.ticket.helpers import plate_match
from apps.ticket.helpers import autorizados


def _disable_quick_edit():
    """Deshabilita Quick Edit Mode en la ventana CMD para evitar congelamientos al hacer clic."""
    if sys.platform != 'win32':
        return
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_ulong(0)
        kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        mode.value &= ~0x0040  # quitar ENABLE_QUICK_EDIT_MODE
        mode.value |= 0x0080   # ENABLE_EXTENDED_FLAGS (requerido)
        kernel32.SetConsoleMode(handle, mode)
    except Exception:
        pass

_disable_quick_edit()

# ============================================================
# CONFIGURACIÓN
# ============================================================

# Redis
REDIS_HOST = config('REDIS_HOST', default='localhost')
REDIS_PORT = config('REDIS_PORT', default=6379, cast=int)
REDIS_DB = config('REDIS_DB', default=1, cast=int)
REDIS_PASSWORD = config('REDIS_PASSWORD', default='CAMBIAR_CLAVE')

# PostgreSQL (usar misma configuración que Django)
DB_NAME = config('DB_NAME', default='parking_db')
DB_USER = config('DB_USER', default='postgres')
DB_PASSWORD = config('DB_PASSWORD', default='postgres')
DB_HOST = config('DB_HOST', default='localhost')
DB_PORT = config('DB_PORT', default=5432, cast=int)

# Configuración del pedestal
# El cableado (device_id de barrera, canales, cámaras) se resuelve DINÁMICAMENTE
# desde la BD (modelo Pedestal) en _load_routing(), filtrando SOLO pedestales de
# ENTRADA. Estos valores LEGACY se usan como fallback cuando no hay pedestales
# configurados (compat con instalaciones previas).
LEGACY_DEVICE_ID = 'PEDESTAL_ABONADOS'

# Ruteo legacy: nombre de cámara -> {device, relay, canal de comando, canal de
# eventos browser, key de última detección}. Solo entrada — este script no ve salida.
LEGACY_ROUTING = {
    'Entrada abonado': {
        'slug': 'abonados',
        'device_id': LEGACY_DEVICE_ID, 'relay': 'R1', 'command_channel': 'barrier:command',
        'channel_events': 'entrada_abonados:events',
        'channel_latest': 'entrada_abonados:latest_detection',
    },
}
BROWSER_EVENT_TTL_SECONDS = 30

# Segundos que una patente queda congelada GLOBALMENTE tras abrir la barrera.
# Evita que cualquier cámara procese la misma patente durante el tránsito.
PLATE_FREEZE_SUCCESS_SECONDS = 120  # 2 minutos - freeze global tras apertura

# Segundos que una patente queda congelada POR CÁMARA tras un rechazo.
# Evita registrar eventos duplicados del mismo intento fallido.
PLATE_FREEZE_DENIED_SECONDS = 60  # 1 minuto - freeze por cámara tras rechazo

# Intervalo de refresco del cache de abonados (segundos)
CACHE_REFRESH_INTERVAL = 300  # 5 minutos

# Clave Redis para modo de apertura permisivo
PERMISSIVE_MODE_KEY = 'pedestal_abonados:permissive_mode'  # '1' = permisivo, '0' o ausente = normal

# Lecturas que no matchearon en cache antes de hacer una query puntual a la DB.
# Acumula hasta N patentes por cámara y lanza un único SELECT ... IN (...).
# Si alguna matchea → abre y actualiza el cache local.
# Cubre el caso de abonados recién dados de alta sin recargar el cache completo.
CACHE_MISS_DB_QUERY_AFTER = 5

# Vencimiento y estado (regla en apps/ticket/helpers/autorizados.py, issue #7):
# - PROPIETARIO / AUTORIZADO desactivados: NO abren.
# - AUTORIZADO con fecha límite pasada: NO abre (evento ENTRY_EXPIRED). Sin fecha
#   límite (altas viejas) abre como siempre.
# - PROPIETARIO activo: no vence nunca (estado 'valid', sin aviso).
# - FRECUENTE: sin cambios. Conserva su vencimiento; si está vencido ve un aviso
#   de cortesía ("renuévelo en caja") pero la barrera abre igual.
EXPIRING_SOON_DAYS = 7   # Aviso de "próximo a vencer" X días antes
GRACE_PERIOD_DAYS  = 10  # Días post-vencimiento antes de marcar 'expired' (solo aviso)
ALWAYS_OPEN_PROFILES = {'PROPIETARIO', 'AUTORIZADO'}

# Segundos de deduplicación por abonado: tras un match exitoso, lecturas OCR adicionales
# del mismo abonado (variantes de patente) se descartan. No afecta el re-ingreso legítimo
# pasado este tiempo.
SUBSCRIBER_DEDUP_SECONDS = 10

# Umbral de similitud OCR para la cámara de patente de entrada. Solo se usa con
# PLATE_MATCH_RULE=SIMILITUD (regla anterior); por defecto rige la regla C
# (exacta o un casillero distinto, ver apps/ticket/helpers/plate_match.py).
MATCH_THRESHOLD_ENTRADA = 0.75

# Segundos de cooldown global de la barrera para evitar múltiples comandos simultáneos.
# Mientras la barrera esté en cooldown, NO se envían nuevos comandos de apertura.
# Esto previene saturar el Arduino con señales redundantes.
BARRIER_COOLDOWN_SECONDS = 8

# Segundos de cooldown que aplica cuando la barrera se abrió manualmente (RFID/botón).
# Más corto que el freeze por OCR pero suficiente para que el OCR no registre
# un segundo evento mientras el vehículo cruza.
MANUAL_OPEN_COOLDOWN_SECONDS = 10

# Canal Redis en el que views.py notifica al pedestal que la barrera fue abierta
# externamente (RFID master, botón manual). El pedestal actualiza su cooldown.
MANUAL_OPEN_CHANNEL = 'pedestal_abonados:barrier_opened'

# Segundos que la cámara de ENTRADA ignora una patente específica tras abrirle la barrera.
ENTRADA_FREEZE_SECONDS = 8

# Directorio para guardar imágenes capturadas en cada match
CAPTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'captures')

# Timeout para solicitudes de frames al OCR (segundos)
FRAME_REQUEST_TIMEOUT = 3.0

# ============================================================
# LOGGING
# ============================================================

LOG_LEVEL = config('LOG_LEVEL', default='INFO').upper()
_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')


class _StartupConsoleFilter(logging.Filter):
    """
    Consola muestra solo:
    - WARNING y superior (errores, reconexiones)
    - INFO marcados con extra={'is_startup': True} (banner, conexiones, sistema activo)
    El bucle de detecciones (DETECCION, BARRERA, cache refresh) queda solo en archivos.
    """
    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        return bool(getattr(record, 'is_startup', False))


def _setup_logging() -> logging.Logger:
    os.makedirs(_LOG_DIR, exist_ok=True)
    root = logging.getLogger('frecuentes')
    if root.handlers:
        return root
    root.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        '%(asctime)s [%(levelname)s] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # INFO rotativo: diario, retiene 14 días
    info_h = logging.handlers.TimedRotatingFileHandler(
        os.path.join(_LOG_DIR, 'pedestal_frecuentes.log'),
        when='midnight', interval=1, backupCount=14,
        encoding='utf-8', utc=False
    )
    info_h.setLevel(logging.INFO)
    info_h.setFormatter(fmt)

    # WARNING/ERROR acumulativo: diario, retiene 30 días
    warn_h = logging.handlers.TimedRotatingFileHandler(
        os.path.join(_LOG_DIR, 'pedestal_frecuentes_warnings.log'),
        when='midnight', interval=1, backupCount=30,
        encoding='utf-8', utc=False
    )
    warn_h.setLevel(logging.WARNING)
    warn_h.setFormatter(fmt)

    # Consola: solo arranque + WARNING/ERROR
    console_h = logging.StreamHandler(sys.stdout)
    console_h.setLevel(logging.INFO)
    console_h.addFilter(_StartupConsoleFilter())
    console_h.setFormatter(fmt)

    root.addHandler(info_h)
    root.addHandler(warn_h)
    root.addHandler(console_h)
    return root


logger = _setup_logging()

# ============================================================
# CLASE PRINCIPAL
# ============================================================

class PedestalFrecuentes:
    """
    Pedestal de entrada autónomo: valida clientes frecuentes por OCR y abre la barrera.
    """

    def __init__(self):
        self.redis_client = None
        self.db_connection = None
        self.pubsub = None
        self.is_running = False

        # Cache de abonados en memoria: {patente_normalizada: subscriber_data}
        self.subscribers_cache = {}
        self.cache_loaded_at = 0.0
        self._cache_refresh_thread = None  # hilo de refresco en background

        # Cache de últimas detecciones para evitar duplicados
        self.last_detections = {}  # {license_plate: timestamp}

        # Buffer de misses por cámara para la query puntual a DB
        self._miss_buffers = {}  # {camera_name: [plate, ...]}

        # Ruteo por cámara (fuente de verdad: modelo Pedestal en BD). Se rearma
        # periódicamente para que editar el form aplique sin reiniciar el script.
        # Solo pedestales de ENTRADA.
        # {camera_name: {slug, device_id, relay, command_channel, channel_events, channel_latest}}
        self.routing = {}
        self.camera_names = set()   # cámaras que escuchamos (camera_patente de cada entrada)
        self.routing_loaded_at = 0.0

        # Cooldown de barrera POR device_id (cada entrada tiene su propia barrera,
        # así abrir entrada-1 no bloquea entrada-2).
        self.last_barrier_open_time = {}      # {device_id: timestamp}
        self._barrier_cooldown_duration = {}  # {device_id: duración_segundos}

        # Diccionario para freeze por cámara tras rechazos: {(patente, cámara): timestamp}
        self.denied_freeze = {}

        # Freeze de entrada por patente: {patente: timestamp} tras apertura exitosa en entrada.
        self.entrada_freeze = {}

        # Freeze por cliente: {subscriber_id: timestamp} — evita múltiples eventos del mismo
        # cliente cuando el OCR lee variantes de la misma patente en rápida sucesión.
        self.subscriber_freeze = {}

        # Crear directorio de capturas si no existe
        os.makedirs(CAPTURES_DIR, exist_ok=True)

        # Cargar el ruteo (cámaras/barreras/canales) desde la BD antes del banner.
        self._load_routing()

        _s = {'is_startup': True}
        logger.info("=" * 70, extra=_s)
        logger.info("  PEDESTALES ENTRADA - Clientes frecuentes - Inicializando", extra=_s)
        logger.info("=" * 70, extra=_s)
        for cam, r in sorted(self.routing.items()):
            logger.info("  Camara '%s' -> %s device=%s", cam, r['slug'], r['device_id'], extra=_s)
        if not self.routing:
            logger.warning("  Sin ruteo: no hay pedestales de entrada ni fallback legacy", extra=_s)
        logger.info("  Freeze global (apertura): %ss", PLATE_FREEZE_SUCCESS_SECONDS, extra=_s)
        logger.info("  Freeze por cámara (rechazo): %ss", PLATE_FREEZE_DENIED_SECONDS, extra=_s)
        logger.info("  Cooldown barrera: %ss", BARRIER_COOLDOWN_SECONDS, extra=_s)
        logger.info("  Capturas en: %s", CAPTURES_DIR, extra=_s)
        logger.info("=" * 70, extra=_s)

    # ============================================================
    # RUTEO POR PEDESTAL (BD: modelo Pedestal) — sin hardcodear
    # ============================================================
    _ENTRY_KINDS = {'ENTRADA_MIXTA', 'ENTRADA_ABONADOS', 'ENTRADA_HORA'}

    def _load_routing(self):
        """Arma el mapa cámara → ruteo desde los Pedestal de ENTRADA activos (BD).

        Cada pedestal de entrada con `camera_patente` aporta una cámara que
        escuchamos; el device/relay/canal de barrera + canales SSE salen del propio
        pedestal (por slug). Los pedestales de salida se ignoran: este script solo
        verifica clientes frecuentes en la entrada. Si no hay pedestales de entrada
        configurados, cae al LEGACY_ROUTING. Nunca rompe: ante error, conserva el
        ruteo previo o usa el legacy.
        """
        routing = {}
        try:
            from django.db import close_old_connections
            close_old_connections()  # proceso long-running: evita conexiones Django stale
            from apps.settings.models import Pedestal
            for ped in Pedestal.objects.filter(is_active=True):
                if ped.kind not in self._ENTRY_KINDS:
                    continue  # solo entradas
                cam = (ped.camera_patente or '').strip()
                if not cam:
                    continue
                routing[cam] = {
                    'slug': ped.slug,
                    'device_id': ped.barrier_device_id or LEGACY_DEVICE_ID,
                    'relay': ped.barrier_relay or 'R1',
                    'command_channel': ped.barrier_command_channel or 'barrier:command',
                    'channel_events': ped.channel_events,
                    'channel_latest': ped.channel_latest_detection,
                }
        except Exception as e:
            logger.warning("No se pudo cargar ruteo de pedestales desde BD: %s", e)
            if self.routing:
                return  # conservar el ruteo previo

        if not routing:
            routing = dict(LEGACY_ROUTING)

        self.routing = routing
        self.camera_names = set(routing.keys())
        self.routing_loaded_at = time.time()

    def _route(self, camera_name):
        """Ruteo de una cámara (o None si no la escuchamos)."""
        return self.routing.get(camera_name)

    def _is_entrada(self, camera_name):
        # Todas las cámaras ruteadas son de entrada (las de salida se filtran en _load_routing).
        return bool(self._route(camera_name))

    def connect_redis(self):
        """Conecta a Redis"""
        try:
            self.redis_client = redis.Redis(
                host=REDIS_HOST,
                port=REDIS_PORT,
                db=REDIS_DB,
                password=REDIS_PASSWORD,
                decode_responses=True,
                socket_timeout=5,          # evita bloqueos en publish/setex si TCP cae
                socket_connect_timeout=5,
                socket_keepalive=True,     # detecta conexiones TCP muertas
            )
            self.redis_client.ping()
            logger.info("Conectado a Redis: %s:%s (DB %s)", REDIS_HOST, REDIS_PORT, REDIS_DB, extra={'is_startup': True})
            return True
        except Exception as e:
            logger.error("Error conectando a Redis: %s", e)
            return False

    def connect_database(self):
        """Conecta a PostgreSQL"""
        try:
            self.db_connection = psycopg2.connect(
                dbname=DB_NAME,
                user=DB_USER,
                password=DB_PASSWORD,
                host=DB_HOST,
                port=DB_PORT,
                connect_timeout=10,
                options='-c statement_timeout=5000',
                keepalives=1,          # TCP keepalive: detecta conexiones muertas
                keepalives_idle=30,    # sondeo tras 30 s sin tráfico
                keepalives_interval=10,
                keepalives_count=5,    # tras 5 fallos → error en lugar de bloqueo eterno
            )
            logger.info("Conectado a PostgreSQL: %s:%s/%s", DB_HOST, DB_PORT, DB_NAME, extra={'is_startup': True})
            return True
        except Exception as e:
            logger.error("Error conectando a PostgreSQL: %s", e)
            return False

    def load_subscribers_cache(self):
        """
        Carga todos los abonados de la DB en un dict en memoria.
        Se llama al inicio y cada CACHE_REFRESH_INTERVAL segundos.
        La detección posterior es O(1) sin ninguna consulta a la DB.
        """
        try:
            if self.db_connection is None or self.db_connection.closed:
                logger.warning("Conexión PostgreSQL cerrada, reconectando para cargar cache...")
                if not self.connect_database():
                    return False

            cursor = self.db_connection.cursor()
            cursor.execute("""
                SELECT
                    id,
                    license_plate,
                    full_name,
                    subscription_start,
                    subscription_end,
                    is_active,
                    vehicle_type_id,
                    profile_type
                FROM ticket_frequentclient
            """)
            rows = cursor.fetchall()
            cursor.close()

            cache = {}
            for row in rows:
                key = row[1].upper().replace(' ', '')
                cache[key] = {
                    'id':                 row[0],
                    'license_plate':      row[1],
                    'full_name':          row[2],
                    'subscription_start': row[3],
                    'subscription_end':   row[4],
                    'is_active':          row[5],
                    'vehicle_type_id':    row[6],
                    'profile_type':       row[7],
                }

            self.subscribers_cache = cache
            self.cache_loaded_at = time.time()
            logger.info("Cache de abonados actualizada: %s registros", len(cache))
            return True

        except Exception as e:
            logger.error("Error cargando cache de abonados: %s", e)
            # Mantener el cache anterior si existía
            return False

    def query_subscriber_from_db(self, plates):
        """
        Busca en DB si alguna de las patentes dadas corresponde a un abonado.
        Usa un único SELECT ... IN (...) aprovechando el índice unique de license_plate.

        Si encuentra un match, lo inserta en el cache local y retorna los datos
        listos para procesar (con subscription_status calculado vía get_subscriber_info).

        Returns:
            dict | None: subscriber_data con 'subscription_status', o None si no matchea.
        """
        try:
            if self.db_connection is None or self.db_connection.closed:
                if not self.connect_database():
                    return None

            placeholders = ','.join(['%s'] * len(plates))
            cursor = self.db_connection.cursor()
            cursor.execute(f"""
                SELECT id, license_plate, full_name, subscription_start,
                       subscription_end, is_active, vehicle_type_id, profile_type
                FROM ticket_frequentclient
                WHERE license_plate IN ({placeholders})
            """, plates)
            row = cursor.fetchone()
            cursor.close()

            if not row:
                return None

            # Insertar en cache local para los próximos accesos
            normalized = row[1].upper().replace(' ', '')
            self.subscribers_cache[normalized] = {
                'id':                 row[0],
                'license_plate':      row[1],
                'full_name':          row[2],
                'subscription_start': row[3],
                'subscription_end':   row[4],
                'is_active':          row[5],
                'vehicle_type_id':    row[6],
                'profile_type':       row[7],
            }
            logger.info("DB QUERY HIT - patente=%s encontrada entre %s", row[1], plates)
            return self.get_subscriber_info(row[1])

        except Exception as e:
            logger.error("Error en query puntual a DB: %s", e)
            return None

    def query_subscriber_from_db_fuzzy(self, plates, similarity_threshold):
        """
        Busca en DB el mejor match por similitud para las patentes dadas.
        Se usa cuando no hubo match exacto en cache.

        Returns:
            tuple[dict | None, float]: subscriber_data y similitud del match.
        """
        try:
            if self.db_connection is None or self.db_connection.closed:
                if not self.connect_database():
                    return None, 0.0

            cursor = self.db_connection.cursor()
            cursor.execute("""
                SELECT id, license_plate, full_name, subscription_start,
                       subscription_end, is_active, vehicle_type_id, profile_type
                FROM ticket_frequentclient
            """)
            rows = cursor.fetchall()
            cursor.close()

            best_row = None
            best_input_plate = None
            best_similarity = 0.0

            if plate_match.rule_c_enabled():
                # Regla C sobre cada lectura del buffer. Si distintas lecturas apuntan
                # a abonados distintos, no se puede saber cuál es: no abre.
                matched = {}
                for input_plate in plates:
                    row, similarity, reason = plate_match.match_plate(input_plate, rows, key=lambda r: r[1])
                    if row:
                        if row[0] not in matched or similarity > matched[row[0]][2]:
                            matched[row[0]] = (row, input_plate, similarity)
                    elif reason:
                        logger.info("REGLA C - OCR=%s no abre: %s", input_plate, reason)
                if len(matched) == 1:
                    best_row, best_input_plate, best_similarity = next(iter(matched.values()))
                elif len(matched) > 1:
                    logger.info("REGLA C - lecturas %s apuntan a %s abonados distintos: no abre",
                                plates, len(matched))
            else:
                for input_plate in plates:
                    normalized_input = self.normalize_plate(input_plate)
                    for row in rows:
                        normalized_db_plate = self.normalize_plate(row[1])
                        similarity = self.calculate_similarity(normalized_input, normalized_db_plate)
                        if similarity >= similarity_threshold and similarity > best_similarity:
                            best_row = row
                            best_input_plate = input_plate
                            best_similarity = similarity

            if not best_row:
                return None, 0.0

            normalized = self.normalize_plate(best_row[1])
            self.subscribers_cache[normalized] = {
                'id':                 best_row[0],
                'license_plate':      best_row[1],
                'full_name':          best_row[2],
                'subscription_start': best_row[3],
                'subscription_end':   best_row[4],
                'is_active':          best_row[5],
                'vehicle_type_id':    best_row[6],
                'profile_type':       best_row[7],
            }
            logger.info(
                "DB QUERY HIT FUZZY - OCR=%s match=%s similitud=%.1f%%",
                best_input_plate, best_row[1], best_similarity * 100
            )
            return self.get_subscriber_info(best_row[1]), best_similarity

        except Exception as e:
            logger.error("Error en query fuzzy a DB: %s", e)
            return None, 0.0

    def normalize_plate(self, license_plate):
        """Normaliza una patente para comparaciones exactas o difusas."""
        return (license_plate or '').upper().replace(' ', '').strip()

    def calculate_similarity(self, plate1, plate2):
        """Calcula similitud entre dos patentes normalizadas."""
        return SequenceMatcher(None, plate1, plate2).ratio()

    def find_best_subscriber_in_cache(self, license_plate, similarity_threshold):
        """
        Busca el mejor abonado en cache por similitud (fuzzy match de entrada).

        Returns:
            tuple[dict | None, float]: subscriber_data y similitud del match.
        """
        if plate_match.rule_c_enabled():
            best_plate, best_similarity, reason = plate_match.match_plate(
                license_plate, list(self.subscribers_cache.keys())
            )
            if not best_plate:
                if reason:
                    logger.info("REGLA C - OCR=%s no abre: %s", license_plate, reason)
                return None, 0.0
            return self.get_subscriber_info(best_plate), best_similarity

        normalized_input = self.normalize_plate(license_plate)
        best_plate = None
        best_similarity = 0.0

        for cached_plate in self.subscribers_cache.keys():
            similarity = self.calculate_similarity(normalized_input, cached_plate)
            if similarity >= similarity_threshold and similarity > best_similarity:
                best_plate = cached_plate
                best_similarity = similarity

        if not best_plate:
            return None, 0.0

        return self.get_subscriber_info(best_plate), best_similarity

    def get_subscriber_info(self, license_plate):
        """
        Busca la patente en el cache. Si pertenece a uno de los tres perfiles
        (PROPIETARIO, AUTORIZADO, FRECUENTE) devuelve sus datos. Sin consulta a la
        DB — instantáneo.

        Además calcula 'acceso' (apps/ticket/helpers/autorizados.py): un
        PROPIETARIO/AUTORIZADO desactivado o un AUTORIZADO vencido no abre
        (process_detection lo rechaza). Para el FRECUENTE subscription_status es
        solo informativo (aviso en pantalla), nunca gatea la apertura:
          - 'valid'         → vigente (o perfil sin vencimiento)
          - 'expiring_soon' → vence en ≤ EXPIRING_SOON_DAYS días
          - 'grace_period'  → vencida hace ≤ GRACE_PERIOD_DAYS días
          - 'expired'       → vencida hace > GRACE_PERIOD_DAYS días

        Returns:
            dict | None: subscriber_data con 'subscription_status', o None si la
            patente no pertenece a ninguno de los tres perfiles.
        """
        normalized = self.normalize_plate(license_plate)
        cached = self.subscribers_cache.get(normalized)
        if not cached:
            return None

        subscriber_data = dict(cached)  # no mutar el cache

        # Regla de perfil (#7): desactivado o autorizado vencido → no abre.
        subscriber_data['acceso'] = autorizados.estado_acceso(
            subscriber_data.get('profile_type'),
            subscriber_data.get('is_active'),
            subscriber_data.get('subscription_end'),
        )
        if subscriber_data['acceso'] != autorizados.ACCESO_OK:
            subscriber_data['subscription_status'] = 'expired'
            return subscriber_data

        # Propietarios y autorizados activos no tienen abono mensual: el
        # autorizado vigente (o sin fecha límite) y el propietario → 'valid'.
        # Los frecuentes sin fecha de vencimiento tampoco se evalúan → 'valid'.
        if (subscriber_data.get('profile_type') in ALWAYS_OPEN_PROFILES
                or not subscriber_data.get('subscription_end')):
            subscriber_data['subscription_status'] = 'valid'
            return subscriber_data

        now = datetime.now(timezone.utc)
        sub_end = subscriber_data['subscription_end']
        if sub_end.tzinfo is None:
            sub_end = sub_end.replace(tzinfo=timezone.utc)

        grace_end          = sub_end + timedelta(days=GRACE_PERIOD_DAYS)
        expiring_threshold = sub_end - timedelta(days=EXPIRING_SOON_DAYS)

        if not subscriber_data['is_active'] or now > grace_end:
            subscriber_data['subscription_status'] = 'expired'
        elif now > sub_end:
            subscriber_data['subscription_status'] = 'grace_period'
        elif now >= expiring_threshold:
            subscriber_data['subscription_status'] = 'expiring_soon'
        else:
            subscriber_data['subscription_status'] = 'valid'

        return subscriber_data

    def denegar_entrada(self, license_plate, camera_name, subscriber_data, match_similarity=1.0):
        """
        Rechaza la entrada de un propietario/autorizado desactivado o de un
        autorizado vencido (#7). No abre, no publica al browser (el pedestal
        queda como con cualquier auto sin abono) y deja el evento en la base:
          - vencido   → ENTRY_EXPIRED
          - inactivo  → ENTRY_DENIED
        """
        acceso = subscriber_data.get('acceso')
        event_type = 'ENTRY_EXPIRED' if acceso == autorizados.ACCESO_VENCIDO else 'ENTRY_DENIED'
        logger.info(
            "ENTRADA RECHAZADA [%s] - OCR=%s match=%s nombre=%s perfil=%s",
            acceso, license_plate, subscriber_data.get('license_plate'),
            subscriber_data.get('full_name'), subscriber_data.get('profile_type'),
        )
        self.save_event_to_db(
            license_plate, camera_name, subscriber_data, False, None, match_similarity,
            event_type=event_type,
        )
        self.freeze_plate_denied(license_plate, camera_name)
        real_plate = subscriber_data.get('license_plate')
        if real_plate and real_plate != license_plate:
            self.freeze_plate_denied(real_plate, camera_name)

    def is_plate_frozen(self, license_plate, camera_name=None):
        """
        True si la patente está congelada. Todos los freezes son de entrada.

        Tipos de freeze:
        1. Freeze GLOBAL (tras apertura exitosa): 2 minutos, evita re-ingreso inmediato.
        2. Freeze POR CÁMARA (tras rechazo): 1 minuto en esa cámara.
        3. Freeze ENTRADA (tras apertura): ignora esa patente 8s.
        """
        now = time.time()

        # 1. Freeze global (evita re-ingreso por 2 minutos).
        global_freeze = self.last_detections.get(license_plate)
        if global_freeze is not None and (now - global_freeze) < PLATE_FREEZE_SUCCESS_SECONDS:
            return True

        # 2. Freeze por cámara (tras rechazo).
        if camera_name:
            key = (license_plate, camera_name)
            denied_freeze = self.denied_freeze.get(key)
            if denied_freeze is not None and (now - denied_freeze) < PLATE_FREEZE_DENIED_SECONDS:
                return True

        # 3. Freeze entrada: tras apertura exitosa, ignora la misma patente 8s.
        entrada_freeze_time = self.entrada_freeze.get(license_plate)
        if entrada_freeze_time is not None and (now - entrada_freeze_time) < ENTRADA_FREEZE_SECONDS:
            return True

        return False

    def is_barrier_in_cooldown(self, device_id):
        """
        True si la barrera del device dado está en cooldown (no enviar más comandos).
        Cooldown POR device_id: abrir una barrera no bloquea las otras.
        La duración puede ser BARRIER_COOLDOWN_SECONDS (OCR) o
        MANUAL_OPEN_COOLDOWN_SECONDS (RFID/manual), según quién abrió último.
        """
        last = self.last_barrier_open_time.get(device_id, 0.0)
        dur = self._barrier_cooldown_duration.get(device_id, BARRIER_COOLDOWN_SECONDS)
        return (time.time() - last) < dur

    def handle_manual_open(self, data):
        """
        Se llama cuando la barrera fue abierta externamente (RFID master o botón manual).
        Actualiza el cooldown de barrera con duración extendida para que el OCR
        no registre un segundo evento mientras el vehículo cruza.
        """
        source = data.get('source', 'manual')
        label  = data.get('label', '?')
        # El mensaje de apertura externa no trae device_id → aplicar cooldown a todas
        # las barreras conocidas (breve, 10s) para que el OCR no registre un 2º evento.
        now = time.time()
        devices = {r['device_id'] for r in self.routing.values()} or {LEGACY_DEVICE_ID}
        for dev in devices:
            self.last_barrier_open_time[dev] = now
            self._barrier_cooldown_duration[dev] = MANUAL_OPEN_COOLDOWN_SECONDS
        logger.info(
            "APERTURA EXTERNA [%s] '%s' — cooldown OCR activo %ss",
            source, label, MANUAL_OPEN_COOLDOWN_SECONDS
        )

    def freeze_plate_global(self, license_plate):
        """
        Congela la patente GLOBALMENTE por 2 minutos tras apertura exitosa.
        Aplica a todas las cámaras.
        """
        now = time.time()
        self.last_detections[license_plate] = now

        # Limpiar entradas expiradas
        stale = [p for p, t in self.last_detections.items() if now - t > PLATE_FREEZE_SUCCESS_SECONDS * 2]
        for p in stale:
            del self.last_detections[p]

    def freeze_plate_denied(self, license_plate, camera_name):
        """
        Congela la patente POR CÁMARA por 1 minuto tras un rechazo.
        Solo aplica a la cámara específica.
        """
        now = time.time()
        key = (license_plate, camera_name)
        self.denied_freeze[key] = now

        # Limpiar entradas expiradas
        stale = [k for k, t in self.denied_freeze.items() if now - t > PLATE_FREEZE_DENIED_SECONDS * 2]
        for k in stale:
            del self.denied_freeze[k]

    def freeze_plate_entrada(self, license_plate):
        """Congela la patente en la cámara de entrada por ENTRADA_FREEZE_SECONDS tras apertura."""
        now = time.time()
        self.entrada_freeze[license_plate] = now
        stale = [p for p, t in self.entrada_freeze.items() if now - t > ENTRADA_FREEZE_SECONDS * 2]
        for p in stale:
            del self.entrada_freeze[p]

    def is_subscriber_frozen(self, subscriber_id):
        """
        True si este abonado ya fue procesado recientemente (SUBSCRIBER_DEDUP_SECONDS).
        Evita registrar eventos duplicados cuando el OCR lee variantes de la misma patente
        y todas hacen fuzzy match al mismo abonado.
        """
        t = self.subscriber_freeze.get(subscriber_id)
        return t is not None and (time.time() - t) < SUBSCRIBER_DEDUP_SECONDS

    def freeze_subscriber(self, subscriber_id):
        """Congela el abonado por SUBSCRIBER_DEDUP_SECONDS tras un match exitoso."""
        now = time.time()
        self.subscriber_freeze[subscriber_id] = now
        stale = [sid for sid, t in self.subscriber_freeze.items()
                 if now - t > SUBSCRIBER_DEDUP_SECONDS * 2]
        for sid in stale:
            del self.subscriber_freeze[sid]

    def query_open_ticket_for_plate(self, license_plate):
        """
        Verifica si existe un ticket OPEN en la DB para la patente dada.

        Esto permite que vehículos que ya ingresaron por la playa de cobro
        (planta baja) puedan subir a pisos superiores (zona de abonados)
        cuando esa playa está llena.

        Returns:
            dict | None: {'ticket_id': int, 'ticket_number': str, 'entry_time': datetime}
                         o None si no hay ticket abierto para esa patente.
        """
        try:
            if self.db_connection is None or self.db_connection.closed:
                if not self.connect_database():
                    return None

            cursor = self.db_connection.cursor()
            cursor.execute("""
                SELECT id, ticket_number, entry_time
                FROM ticket_ticket
                WHERE license_plate = %s AND status = 'OPEN'
                ORDER BY entry_time DESC
                LIMIT 1
            """, (license_plate,))
            row = cursor.fetchone()
            cursor.close()

            if not row:
                return None

            ticket_id, ticket_number, entry_time = row
            # Fallback defensivo por si algún ticket viejo quedó sin numerar
            if not ticket_number:
                ticket_number = f"T{entry_time.strftime('%Y%m%d')}-{ticket_id:06d}"
            logger.info(
                "TICKET ABIERTO encontrado - patente=%s ticket=%s ingreso=%s",
                license_plate, ticket_number, entry_time.strftime('%H:%M')
            )
            return {
                'ticket_id': ticket_id,
                'ticket_number': ticket_number,
                'entry_time': entry_time,
            }

        except Exception as e:
            logger.error("Error consultando tickets abiertos - patente=%s: %s", license_plate, e)
            return None

    def capture_frame_from_ocr(self, camera_name):
        """
        Solicita el frame actual de una cámara al sistema OCR vía Redis.

        Protocolo:
        1. Publica request en canal 'ocr:frame:request' con camera_name y request_id
        2. Escucha respuesta en canal 'ocr:frame:response' con timeout
        3. Retorna imagen en base64 o None si falla

        Returns:
            str | None: Imagen en formato base64, o None si no se pudo capturar
        """
        if not self.redis_client:
            return None

        try:
            request_id = str(uuid.uuid4())
            request_payload = {
                'camera_name': camera_name,
                'request_id': request_id,
                'timestamp': datetime.now().isoformat(),
            }

            # Suscribirse al canal de respuestas antes de hacer el request
            temp_pubsub = self.redis_client.pubsub()
            temp_pubsub.subscribe('ocr:frame:response')

            # Publicar solicitud
            self.redis_client.publish('ocr:frame:request', json.dumps(request_payload))
            logger.debug("Frame solicitado - camara=%s request_id=%s", camera_name, request_id)

            # Esperar respuesta con timeout
            start_time = time.time()
            while (time.time() - start_time) < FRAME_REQUEST_TIMEOUT:
                message = temp_pubsub.get_message(timeout=0.5)
                if message and message['type'] == 'message':
                    try:
                        response = json.loads(message['data'])
                        if response.get('request_id') == request_id and response.get('success'):
                            temp_pubsub.unsubscribe()
                            temp_pubsub.close()
                            logger.debug("Frame recibido - camara=%s", camera_name)
                            return response.get('image_base64')
                    except json.JSONDecodeError:
                        continue

            temp_pubsub.unsubscribe()
            temp_pubsub.close()
            logger.warning("Timeout esperando frame - camara=%s", camera_name)
            return None

        except Exception as e:
            logger.error("Error capturando frame: %s", e)
            return None

    def save_capture(self, license_plate, camera_name, subscriber_data, image_base64):
        """
        Guarda la imagen capturada en el directorio de capturas.

        Nombre de archivo: YYYYMMDD_HHMMSS_PATENTE_CAMARA.jpg

        Args:
            license_plate: Patente detectada
            camera_name: Nombre de la cámara
            subscriber_data: Datos del abonado (para incluir en nombre)
            image_base64: Imagen en formato base64
        """
        if not image_base64:
            return

        try:
            # Decodificar imagen
            image_bytes = base64.b64decode(image_base64)

            # Generar nombre de archivo
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            normalized_plate = self.normalize_plate(license_plate)
            camera_slug = camera_name.replace(' ', '_').lower()
            filename = f"{timestamp}_{normalized_plate}_{camera_slug}.jpg"
            filepath = os.path.join(CAPTURES_DIR, filename)

            # Guardar archivo
            with open(filepath, 'wb') as f:
                f.write(image_bytes)

            logger.info(
                "CAPTURA GUARDADA - archivo=%s patente=%s nombre=%s",
                filename,
                subscriber_data['license_plate'],
                subscriber_data['full_name']
            )

        except Exception as e:
            logger.error("Error guardando captura: %s", e)

    def _determine_event_type(self, camera_name, subscriber_data, is_success, opened_by='ocr',
                              is_open_ticket=False):
        """Determina el tipo de evento de ENTRADA basado en contexto."""
        # Apertura manual (RFID o botón)
        if is_success and opened_by in ['rfid_master', 'manual_button']:
            return 'ENTRY_MANUAL'

        # Ticket abierto (no es cliente frecuente pero tiene ticket de cobro)
        if is_open_ticket:
            return 'ENTRY_OPEN_TICKET'

        if subscriber_data:
            return 'ENTRY_SUCCESS' if is_success else 'ENTRY_DENIED'
        return 'ENTRY_NO_SUBSCRIBER'

    def save_event_to_db(self, license_plate, camera_name, subscriber_data,
                         is_success, image_base64=None, match_similarity=1.0, opened_by='ocr',
                         is_open_ticket=False, event_type=None):
        """
        Guarda evento del pedestal en la base de datos.

        Args:
            license_plate: Patente detectada
            camera_name: cámara de patente de la entrada
            subscriber_data: Datos del cliente frecuente o None
            is_success: True si abrió barrera, False si denegó
            image_base64: Imagen capturada (opcional)
            match_similarity: Similitud del matching OCR (1.0 = exacto)
            opened_by: 'ocr', 'rfid_master', o 'manual_button'
            event_type: fuerza el tipo de evento (ej. ENTRY_EXPIRED); si es None
                se determina por contexto
        """
        try:
            from django.core.files.base import ContentFile
            from django.db import connection
            from django.utils.timezone import now
            from datetime import timedelta

            # Cerrar conexiones viejas para forzar reconexión (long-running process)
            # Esto es necesario porque el pedestal es un proceso de larga duración
            connection.close()
            if connection.connection is not None:
                connection.connection = None

            # Verificar si ya existe un evento reciente para esta patente en esta cámara
            # Esto evita múltiples registros del mismo "intento de paso"
            # Solo guardamos 1 evento por vehículo: cuando abre barrera o cuando definitivamente se rechaza
            time_threshold = now() - timedelta(seconds=PLATE_FREEZE_DENIED_SECONDS)
            recent_event = FrequentClientEvent.objects.filter(
                license_plate=license_plate,
                camera_name=camera_name,
                timestamp__gte=time_threshold
            ).first()

            if recent_event:
                # Si ya existe un evento reciente con el mismo resultado (éxito/denegado), ignorar
                if recent_event.is_success == is_success:
                    logger.debug(f"Evento duplicado ignorado - patente={license_plate} cámara={camera_name} resultado={is_success} (ya registrado)")
                    return
                else:
                    # Si cambió el resultado (ej: primero denegado, luego abrió con RFID/botón), actualizar el evento existente
                    logger.info(f"Actualizando evento existente - patente={license_plate} resultado cambió a is_success={is_success} opened_by={opened_by}")
                    recent_event.event_type = self._determine_event_type(camera_name, subscriber_data, is_success, opened_by)
                    recent_event.opened_by = opened_by
                    recent_event.timestamp = now()
                    recent_event.save(update_fields=['event_type', 'opened_by', 'timestamp'])
                    self._publish_event_to_redis(recent_event.event_type, recent_event.id)
                    return

            # Determinar tipo de evento (salvo que venga forzado)
            if event_type is None:
                event_type = self._determine_event_type(
                    camera_name, subscriber_data, is_success, opened_by,
                    is_open_ticket=is_open_ticket
                )

            # NO_SUBSCRIBER son lecturas OCR sin coincidencia — no tienen valor de negocio
            # y generan ruido masivo en la DB (la barrera de salida abre en modo permisivo
            # igualmente, por lo que tampoco hace falta auditarlas)
            if event_type == 'ENTRY_NO_SUBSCRIBER':
                logger.debug(f"NO_SUBSCRIBER ignorado — no se guarda en DB: plate={license_plate} cam={camera_name}")
                return

            # Buscar subscriber en DB si existe
            subscriber_instance = None
            if subscriber_data:
                try:
                    subscriber_instance = FrequentClient.objects.get(id=subscriber_data['id'])
                except FrequentClient.DoesNotExist:
                    pass

            # Crear evento
            event = FrequentClientEvent(
                event_type=event_type,
                camera_name=camera_name,
                license_plate=license_plate,
                subscriber=subscriber_instance,
                subscriber_name=subscriber_data['full_name'] if subscriber_data else None,
                subscription_status=subscriber_data.get('subscription_status') if subscriber_data else None,
                subscription_end=django_localtime(subscriber_data['subscription_end']).date() if subscriber_data and subscriber_data.get('subscription_end') else None,
                ocr_confidence=match_similarity,
                matched_plate=subscriber_data['license_plate'] if subscriber_data and subscriber_data['license_plate'] != license_plate else None,
                opened_by=opened_by,
            )

            # Guardar imagen si existe
            if image_base64:
                try:
                    image_data = base64.b64decode(image_base64)
                    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
                    filename = f"{timestamp}_{self.normalize_plate(license_plate)}.jpg"
                    event.capture_image.save(filename, ContentFile(image_data), save=False)
                except Exception as img_error:
                    logger.warning(f"Error guardando imagen del evento: {img_error}")

            event.save()
            logger.debug(f"Evento guardado en DB - ID: {event.id}, tipo: {event_type}")

            # Publicar evento a Redis para notificar al panel en tiempo real
            self._publish_event_to_redis(event_type, event.id)

        except Exception as e:
            logger.error(f"Error guardando evento en DB: {e}", exc_info=True)

    def _publish_event_to_redis(self, event_type, event_id):
        """
        Publica evento a Redis para SSE (Server-Sent Events).
        """
        if not self.redis_client:
            return

        try:
            # NO_SUBSCRIBER son lecturas OCR sin coincidencia — no se muestran en el panel
            if event_type == 'ENTRY_NO_SUBSCRIBER':
                return

            # Determinar el tipo de evento SSE y canal (solo entrada)
            event_map = {
                'ENTRY_SUCCESS':      ('subscriber_entry',  'entrada_abonados:events'),
                'ENTRY_DENIED':       ('subscriber_denied', 'entrada_abonados:events'),
                'ENTRY_EXPIRED':      ('subscriber_denied', 'entrada_abonados:events'),
                'ENTRY_OPEN_TICKET':  ('subscriber_entry',  'entrada_abonados:events'),
            }

            sse_event, channel = event_map.get(event_type, ('subscriber_event', 'entrada_abonados:events'))

            payload = {
                'event': sse_event,
                'event_id': event_id,
                'timestamp': time.time()
            }

            self.redis_client.publish(channel, json.dumps(payload))
            logger.debug(f"Evento publicado a Redis - canal: {channel}, evento: {sse_event}")

        except Exception as e:
            logger.warning(f"Error publicando evento a Redis: {e}")

    def publish_browser_detection(self, license_plate, camera_name, source_timestamp,
                                   subscriber_data=None, permissive=False,
                                   ticket_number=None, is_reentry=False):
        """
        Publica la detección en Redis para que la vista del browser la muestre en tiempo real.

        Usa claves diferenciadas por dirección (entrada / salida).
        Si se provee subscriber_data (abonado válido), incluye nombre y vencimiento.
        Si permissive=True, fuerza is_valid_subscriber=True aunque no haya abonado.
        """
        if not self.redis_client:
            return

        route = self._route(camera_name) or LEGACY_ROUTING.get(camera_name)
        if not route:
            return

        try:
            payload = {
                'license_plate': license_plate,
                'camera_name': camera_name,
                'source_timestamp': source_timestamp,
                'published_at': datetime.now().isoformat(),
                'subscriber_name': subscriber_data['full_name'] if subscriber_data else None,
                'subscription_end': (
                    django_localtime(subscriber_data['subscription_end']).strftime('%Y-%m-%d')
                    if subscriber_data and subscriber_data.get('subscription_end') else None
                ),
                'subscription_status': (
                    subscriber_data.get('subscription_status')
                    if subscriber_data else None
                ),
                'is_valid_subscriber': subscriber_data is not None or permissive or (ticket_number is not None),
                'is_permissive': permissive,
                'ticket_number': ticket_number,
                'is_open_ticket': ticket_number is not None,
                'is_reentry': is_reentry,
            }
            payload_json = json.dumps(payload)

            self.redis_client.setex(
                route['channel_latest'],
                BROWSER_EVENT_TTL_SECONDS,
                payload_json
            )
            self.redis_client.publish(route['channel_events'], payload_json)

            logger.debug("Browser actualizado - cámara: %s, patente: %s", camera_name, license_plate)
        except Exception as e:
            logger.warning("Error publicando detección para browser: %s", e)

    def open_barrier(self, license_plate, subscriber_data=None, camera_name=None):
        """
        Envía comando Redis para abrir la barrera del pedestal de `camera_name`.
        El device_id/relay/canal salen del ruteo (BD). Cooldown POR device_id.

        Returns:
            bool: True si el comando se envió exitosamente
        """
        route = self._route(camera_name) or LEGACY_ROUTING.get(camera_name) or {}
        device_id = route.get('device_id', LEGACY_DEVICE_ID)
        relay = route.get('relay', 'R1')
        command_channel = route.get('command_channel', 'barrier:command')

        # Verificar cooldown de ESTA barrera (por device_id)
        if self.is_barrier_in_cooldown(device_id):
            elapsed = time.time() - self.last_barrier_open_time.get(device_id, 0.0)
            remaining = self._barrier_cooldown_duration.get(device_id, BARRIER_COOLDOWN_SECONDS) - elapsed
            logger.debug(
                "BARRERA EN COOLDOWN - device=%s patente=%s (esperar %.1fs)",
                device_id, license_plate, remaining
            )
            return False

        try:
            barrier_command = {
                'command': 'OPEN',
                'relay': relay,
                'device_id': device_id,
                'timestamp': datetime.now().isoformat(),
                'requested_by': 'sistema_abonados',
                'license_plate': license_plate,
                'subscriber_id':   subscriber_data['id']       if subscriber_data else None,
                'subscriber_name': subscriber_data['full_name'] if subscriber_data else None,
                'reason': 'ocr_detection',
            }

            subscribers = self.redis_client.publish(command_channel, json.dumps(barrier_command))

            if subscribers > 0:
                # Actualizar timestamp y restaurar duración OCR (puede haber sido extendida por RFID)
                self.last_barrier_open_time[device_id] = time.time()
                self._barrier_cooldown_duration[device_id] = BARRIER_COOLDOWN_SECONDS
                logger.info("Comando OPEN enviado a %s suscriptor(es) [device=%s]", subscribers, device_id)
                return True
            else:
                logger.warning("Comando OPEN publicado pero no hay suscriptores escuchando [device=%s]", device_id)
                return False

        except Exception as e:
            logger.error("Error enviando comando de barrera: %s", e)
            return False

    def reingreso_con_pase(self, license_plate, camera_name, timestamp):
        """Si la lectura corresponde a un pase vigente abre la barrera y devuelve True."""
        from django.db import close_old_connections
        close_old_connections()
        pase = reentry.pase_vigente_por_patente(license_plate)
        if pase is None:
            return False
        if self.open_barrier(license_plate, None, camera_name):
            self.publish_browser_detection(license_plate, camera_name, timestamp, ticket_number=pase.ticket_number,
                                           is_reentry=True)
            self.freeze_plate_global(license_plate)
            self.freeze_plate_entrada(license_plate)
            logger.info("PASE RE-ENTRANTE - %s entra con %s", license_plate, pase.ticket_number)
            reentry.registrar_movimiento(pase, entrada=True, camera_name=camera_name,
                                         patente=license_plate, opened_by='ocr')
        return True

    def process_detection(self, detection_data):
        """
        Procesa una detección OCR. Abre la barrera a los abonados, salvo al
        propietario/autorizado desactivado y al autorizado vencido (#7). Para el
        FRECUENTE el estado del abono solo determina el mensaje en pantalla.
        La patente queda congelada PLATE_FREEZE_SECONDS segundos en ambas cámaras
        tras la apertura, para evitar lecturas espurias del vehículo cruzando.
        """
        try:
            camera_name   = detection_data.get('camera_name', '')
            license_plate = self.normalize_plate(detection_data.get('deteccion', ''))
            timestamp     = detection_data.get('timestamp', '')
            match_similarity = 1.0

            if camera_name not in self.camera_names or not license_plate:
                return

            if self.is_plate_frozen(license_plate, camera_name):
                logger.debug("CONGELADA - patente=%s ignorada (camara=%s)", license_plate, camera_name)
                return

            logger.info("DETECCION [%s] patente=%s camara=%s", timestamp, license_plate, camera_name)

            if self.reingreso_con_pase(license_plate, camera_name, timestamp):
                return

            # ENTRADA: match exacto, luego fuzzy si no hay resultado.
            subscriber_data = self.get_subscriber_info(license_plate)
            if not subscriber_data:
                subscriber_data, match_similarity = self.find_best_subscriber_in_cache(
                    license_plate, MATCH_THRESHOLD_ENTRADA
                )
                if subscriber_data:
                    logger.info(
                        "MATCH FUZZY CACHE - OCR=%s abonado=%s similitud=%.1f%%",
                        license_plate, subscriber_data['license_plate'], match_similarity * 100
                    )

            if not subscriber_data:
                # Nota: NO se abre barrera ni se registra evento por "ticket de cobro
                # abierto". Ese camino (ENTRY_OPEN_TICKET) fue diseñado para un parking
                # de varios pisos, donde un auto con ticket común sube por una barrera
                # aparte cuando la playa de abajo está llena. Este parking no
                # tiene pisos: sus entradas atienden tickets comunes y abonados por igual,
                # así que un no-abonado con ticket abierto simplemente cae al flujo normal
                # (buffer de misses → NO_SUBSCRIBER), sin reabrir barrera ni generar una
                # fila fantasma "Desconocido / Ingresó" en el panel.

                # ── Buffer de misses para fallback de abonados en DB ─────────────────
                buf = self._miss_buffers.setdefault(camera_name, [])
                buf.append(license_plate)
                buf_len = len(buf)

                if buf_len >= CACHE_MISS_DB_QUERY_AFTER:
                    plates = list(set(buf))  # dedup antes de la query
                    self._miss_buffers[camera_name] = []
                    logger.info(
                        "SIN ABONO - buffer lleno, consultando DB con patentes=%s", plates
                    )
                    subscriber_data, match_similarity = self.query_subscriber_from_db_fuzzy(
                        plates, MATCH_THRESHOLD_ENTRADA
                    )
                    if not subscriber_data:
                        logger.info("SIN ABONO DB - ninguna de %s es abonado", plates)
                        image_base64 = self.capture_frame_from_ocr(camera_name)
                        self.save_event_to_db(license_plate, camera_name, None, False, image_base64, match_similarity)
                        self.freeze_plate_denied(license_plate, camera_name)
                        return
                    # subscriber_data ya viene con subscription_status calculado → sigue el flujo normal
                else:
                    logger.info(
                        "SIN ABONO - patente=%s (buffer %d/%d)",
                        license_plate, buf_len, CACHE_MISS_DB_QUERY_AFTER,
                    )
                    return

            # ── A partir de aquí: subscriber_data existe (es abonado) ────────────────

            # Freeze por abonado: dedup por variantes OCR (10s)
            if self.is_subscriber_frozen(subscriber_data['id']):
                logger.debug(
                    "ABONADO CONGELADO - id=%s nombre=%s OCR=%s (ya procesado recientemente)",
                    subscriber_data['id'], subscriber_data['full_name'], license_plate
                )
                return
            self.freeze_subscriber(subscriber_data['id'])

            sub_status  = subscriber_data['subscription_status']
            _sub_end    = subscriber_data['subscription_end']
            sub_end_str = _sub_end.strftime('%Y-%m-%d') if _sub_end else '—'
            logger.info(
                "ABONADO [%s] - OCR=%s match=%s nombre=%s vencimiento=%s similitud=%.1f%%",
                sub_status.upper(),
                license_plate,
                subscriber_data['license_plate'],
                subscriber_data['full_name'],
                sub_end_str,
                match_similarity * 100,
            )

            # Propietario o autorizado desactivado, o autorizado vencido: no abre (#7).
            if subscriber_data.get('acceso', autorizados.ACCESO_OK) != autorizados.ACCESO_OK:
                self.denegar_entrada(license_plate, camera_name, subscriber_data, match_similarity)
                return

            # El vencimiento del FRECUENTE NO gatea la apertura: si está vencido,
            # abre y el aviso de cortesía lo muestra el browser vía subscription_status.

            # ── Publicar al browser para actualizar pantalla ──────────────────────────
            self.publish_browser_detection(license_plate, camera_name, timestamp, subscriber_data)

            # Capturar imagen del momento del match
            image_base64 = self.capture_frame_from_ocr(camera_name)
            if image_base64:
                self.save_capture(license_plate, camera_name, subscriber_data, image_base64)

            # Guardar evento en base de datos
            self.save_event_to_db(license_plate, camera_name, subscriber_data, True, image_base64, match_similarity)

            real_plate = subscriber_data['license_plate']

            # ── Abrir barrera ────────────────────────────────────────────────────────
            if self.open_barrier(license_plate, subscriber_data, camera_name):
                self.freeze_plate_global(real_plate)
                self.freeze_plate_entrada(real_plate)
                if license_plate != real_plate:
                    self.freeze_plate_global(license_plate)
                    self.freeze_plate_entrada(license_plate)

                self._miss_buffers.pop(camera_name, None)

                logger.info(
                    "BARRERA ABIERTA - OCR=%s cliente=%s camara=%s (congelada globalmente %ss, cooldown %ss)",
                    license_plate, real_plate, camera_name, PLATE_FREEZE_SUCCESS_SECONDS, BARRIER_COOLDOWN_SECONDS
                )
            else:
                logger.debug("Comando barrera no enviado (cooldown activo) - patente=%s", license_plate)

        except Exception as e:
            logger.error("Error procesando detección: %s", e)

    def _reconnect_redis(self):
        """Reconecta redis_client y pubsub tras un fallo de conexión."""
        logger.warning("Reconectando a Redis...")
        try:
            if self.pubsub:
                try:
                    self.pubsub.close()
                except Exception:
                    pass
            if self.redis_client:
                try:
                    self.redis_client.close()
                except Exception:
                    pass
        except Exception:
            pass

        if not self.connect_redis():
            return False

        self.pubsub = self.redis_client.pubsub()
        self.pubsub.subscribe('ocr:detections', MANUAL_OPEN_CHANNEL)
        logger.warning("Reconectado a Redis. Escuchando canal: ocr:detections")
        return True

    def listen_detections(self):
        """
        Escucha el canal Redis de detecciones OCR.
        Si la conexión TCP cae silenciosamente (firewall/router), socket_timeout=5
        hace que get_message / publish lancen TimeoutError en lugar de bloquearse.
        """
        try:
            self.pubsub = self.redis_client.pubsub()
            self.pubsub.subscribe('ocr:detections', MANUAL_OPEN_CHANNEL)

            logger.info("Escuchando canal: ocr:detections", extra={'is_startup': True})
            logger.info("Filtrando cámaras: %s", ", ".join(sorted(self.camera_names)), extra={'is_startup': True})
            logger.info("Sistema ACTIVO - Esperando detecciones... (Ctrl+C para detener)", extra={'is_startup': True})

            self.is_running = True

            while self.is_running:
                # Refrescar cache en background para no bloquear el loop de detecciones
                if time.time() - self.cache_loaded_at >= CACHE_REFRESH_INTERVAL:
                    if self._cache_refresh_thread is None or not self._cache_refresh_thread.is_alive():
                        self._cache_refresh_thread = threading.Thread(
                            target=self.load_subscribers_cache, daemon=True
                        )
                        self._cache_refresh_thread.start()

                # Recargar ruteo de pedestales (cámaras/barreras/canales) → editar el
                # form aplica sin reiniciar el script.
                if time.time() - self.routing_loaded_at >= CACHE_REFRESH_INTERVAL:
                    self._load_routing()

                try:
                    message = self.pubsub.get_message(timeout=1.0)

                    if message and message['type'] == 'message':
                        try:
                            data = json.loads(message['data'])
                            if message.get('channel') == MANUAL_OPEN_CHANNEL:
                                self.handle_manual_open(data)
                            else:
                                self.process_detection(data)
                        except json.JSONDecodeError:
                            logger.warning("Error decodificando mensaje JSON")
                        except Exception as e:
                            logger.error("Error procesando mensaje: %s", e)

                except KeyboardInterrupt:
                    logger.info("Interrupción detectada...")
                    break
                except (redis.exceptions.TimeoutError,
                        redis.exceptions.ConnectionError) as e:
                    logger.warning("Conexión Redis perdida: %s. Reintentando en 5s...", e)
                    time.sleep(5)
                    if not self._reconnect_redis():
                        logger.error("No se pudo reconectar a Redis. Reintentando en 30s...")
                        time.sleep(30)

        except KeyboardInterrupt:
            logger.info("Deteniendo pedestal...")
        except Exception as e:
            logger.error("Error en listener: %s", e)
        finally:
            self.is_running = False

    def start(self):
        """Inicia el pedestal"""
        if not self.connect_redis():
            logger.error("No se pudo conectar a Redis. Abortando.")
            return False

        if not self.connect_database():
            logger.error("No se pudo conectar a PostgreSQL. Abortando.")
            return False

        if not self.load_subscribers_cache():
            logger.warning("No se pudo cargar el cache inicial de abonados; se reintentará en el loop.")

        try:
            self.listen_detections()
        except KeyboardInterrupt:
            logger.info("Interrupción por usuario")
        finally:
            self.stop()

        return True

    def stop(self):
        """Detiene el pedestal"""
        logger.info("Deteniendo pedestal...")

        self.is_running = False

        if self.pubsub:
            try:
                self.pubsub.unsubscribe()
                self.pubsub.close()
                logger.info("Desconectado de Redis PubSub")
            except Exception:
                pass

        if self.redis_client:
            try:
                self.redis_client.close()
                logger.info("Desconectado de Redis")
            except Exception:
                pass

        if self.db_connection:
            try:
                self.db_connection.close()
                logger.info("Desconectado de PostgreSQL")
            except Exception:
                pass

        logger.info("Pedestal detenido correctamente", extra={'is_startup': True})


# ============================================================
# EJECUCIÓN PRINCIPAL
# ============================================================

def main():
    pedestal = PedestalFrecuentes()

    try:
        pedestal.start()
    except Exception as e:
        logger.critical("Error fatal: %s", e, exc_info=True)
        return 1

    return 0


if __name__ == '__main__':
    sys.exit(main())
