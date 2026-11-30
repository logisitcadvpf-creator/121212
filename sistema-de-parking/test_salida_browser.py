#!/usr/bin/env python3
"""
Script de prueba: simula el aviso al HTML de entrada-abonados
cuando la cámara de SALIDA detecta un abonado válido.

El HTML (entrada_abonados.html) escucha SSE en /api/abonados/events/,
que hace subscribe a los canales Redis de entrada Y salida.
Solo muestra eventos donde is_valid_subscriber=True.

Uso:
    python test_salida_browser.py
"""

import redis
import json
from datetime import datetime
from decouple import config

# ── Configuración Redis (igual que el pedestal) ──────────────────────────────
REDIS_HOST     = config('REDIS_HOST',     default='localhost')
REDIS_PORT     = config('REDIS_PORT',     default=6379, cast=int)
REDIS_DB       = config('REDIS_DB',       default=1,    cast=int)
REDIS_PASSWORD = config('REDIS_PASSWORD', default='CAMBIAR_CLAVE')

# Canal SSE de salida (AbonadosSSEView escucha ambos canales)
EVENT_CHANNEL = 'salida_abonados:events'
EVENT_KEY     = 'salida_abonados:latest_detection'
EVENT_TTL     = 30  # segundos

# ── Payload de prueba ────────────────────────────────────────────────────────
payload = {
    'license_plate':       'TESTEANDO SALIR',
    'camera_name':         'Salida abonado',
    'source_timestamp':    datetime.now().isoformat(),
    'published_at':        datetime.now().isoformat(),
    'subscriber_name':     'Abonado de Prueba',
    'subscription_end':    '2026-12-31',
    'subscription_status': 'active',
    'is_valid_subscriber': True,   # ← REQUERIDO para que el HTML lo muestre
    'is_permissive':       False,
    'ticket_number':       None,
    'is_open_ticket':      False,
    'is_expired_denied':   False,
}

# ── Publicar ─────────────────────────────────────────────────────────────────
try:
    r = redis.Redis(
        host=REDIS_HOST,
        port=REDIS_PORT,
        db=REDIS_DB,
        password=REDIS_PASSWORD,
        decode_responses=True,
        socket_timeout=5,
    )
    r.ping()
    print("Conectado a Redis OK")

    payload_json = json.dumps(payload)
    r.setex(EVENT_KEY, EVENT_TTL, payload_json)
    subscribers = r.publish(EVENT_CHANNEL, payload_json)

    print(f"Evento publicado en canal '{EVENT_CHANNEL}'")
    print(f"Receptores SSE activos: {subscribers}")
    print(f"Payload: {json.dumps(payload, indent=2)}")

except redis.exceptions.ConnectionError as e:
    print(f"ERROR: No se pudo conectar a Redis - {e}")
except Exception as e:
    print(f"ERROR inesperado: {e}")
