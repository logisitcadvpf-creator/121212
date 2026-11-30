"""
Fábrica central de clientes Redis con pools de conexión reutilizados.

CONTEXTO (P2 reestructuración):
Antes había 20+ `redis.Redis(...)` dispersos por todo el código, cada uno
creando su propio pool de conexiones (overhead de TCP por request) y con
parámetros inconsistentes: timeouts distintos, DB distinta (0 vs 1), password
a veces hardcodeada ('CAMBIAR_CLAVE'), y hasta `home/views.py` escaneando DBs
[configured_db, 1, 0] porque no había una fuente de verdad de en qué DB vive
el dato del OCR/pedestal.

Este módulo unifica todo en un único punto:
  - `get_redis()`         -> DB de la app Django (settings.REDIS_DB)
  - `get_ocr_redis()`     -> DB del OCR/pedestal (settings.REDIS_OCR_DB)

Ambos reutilizan el cliente (y por ende el pool de conexiones) por
combinación (db, decode_responses), y aplican timeouts de socket por defecto
para que una operación no bloquee un thread de Waitress si Memurai está caído.

NO renombrar canales ni cambiar el contrato Redis con los procesos externos
(OCR, pedestal, impresora, barrera). Esto solo unifica CÓMO se crea el cliente.
"""
import threading

import redis
from django.conf import settings

# Timeouts por defecto (segundos). Evitan bloqueos indefinidos si Redis cae.
_DEFAULT_SOCKET_TIMEOUT = 3
_DEFAULT_CONNECT_TIMEOUT = 2

# Cache de clientes por (db, decode_responses). Reutiliza el pool de conexiones.
_clients = {}
_lock = threading.Lock()


def _build_client(db, decode_responses, **overrides):
    params = dict(
        host=getattr(settings, 'REDIS_HOST', 'localhost'),
        port=getattr(settings, 'REDIS_PORT', 6379),
        db=db,
        password=getattr(settings, 'REDIS_PASSWORD', None),
        decode_responses=decode_responses,
        socket_connect_timeout=_DEFAULT_CONNECT_TIMEOUT,
        socket_timeout=_DEFAULT_SOCKET_TIMEOUT,
        health_check_interval=30,
    )
    params.update(overrides)
    return redis.Redis(**params)


def get_redis(db=None, decode_responses=True, **overrides):
    """Cliente Redis para la app Django.

    Args:
        db: número de DB. Por defecto settings.REDIS_DB.
        decode_responses: True para texto (str), False para bytes (imágenes/PDF).
        overrides: parámetros extra de redis.Redis (no se cachean si se pasan).

    Returns:
        redis.Redis reutilizado (pool compartido) salvo que se pasen overrides.
    """
    if db is None:
        db = int(getattr(settings, 'REDIS_DB', 0))

    # Con overrides puntuales no cacheamos (evita devolver un cliente con otra config).
    if overrides:
        return _build_client(db, decode_responses, **overrides)

    key = (db, decode_responses)
    client = _clients.get(key)
    if client is None:
        with _lock:
            client = _clients.get(key)
            if client is None:
                client = _build_client(db, decode_responses)
                _clients[key] = client
    return client


def get_ocr_redis(decode_responses=True, **overrides):
    """Cliente Redis para el OCR/pedestal (DB potencialmente distinta a la de Django).

    La DB sale de settings.REDIS_OCR_DB. Históricamente algunas rutas usaban
    DB 1 y otras DB 0 para el mismo dato; REDIS_OCR_DB centraliza ese valor.
    """
    db = int(getattr(settings, 'REDIS_OCR_DB', getattr(settings, 'REDIS_DB', 0)))
    return get_redis(db=db, decode_responses=decode_responses, **overrides)


def get_redis_listener(db=None, decode_responses=True, **overrides):
    """Cliente Redis para consumidores pubsub de larga vida (listen() / get_message).

    A diferencia de get_redis(), NO fija socket_timeout: un timeout cortaría el
    listen() bloqueante de pubsub con TimeoutError cada pocos segundos. Usa
    socket_keepalive + health_check_interval para detectar conexiones muertas, y
    socket_connect_timeout para no colgarse en el connect inicial.

    NO se cachea: cada listener maneja su propia conexión (y suelen correr en
    procesos separados). Los callers pueden pasar overrides (p.ej. socket_timeout
    para listeners que hacen polling con get_message(timeout=...)).
    """
    if db is None:
        db = int(getattr(settings, 'REDIS_DB', 0))
    params = dict(
        host=getattr(settings, 'REDIS_HOST', 'localhost'),
        port=getattr(settings, 'REDIS_PORT', 6379),
        db=db,
        password=getattr(settings, 'REDIS_PASSWORD', None),
        decode_responses=decode_responses,
        socket_timeout=None,            # no cortar el listen() bloqueante
        socket_connect_timeout=5,
        socket_keepalive=True,
        health_check_interval=30,
    )
    params.update(overrides)
    return redis.Redis(**params)
