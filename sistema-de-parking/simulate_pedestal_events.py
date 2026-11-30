"""
simulate_pedestal_events.py
Genera eventos de muestra del pedestal de abonados para ver en /ticket/panel/.

Uso:
    python simulate_pedestal_events.py [--count N] [--clear]

Opciones:
    --count N   Cantidad de eventos a generar (default: 10)
    --clear     Eliminar todos los FrequentClientEvent antes de generar nuevos
"""

import os
import sys
import json
import random
import argparse
from datetime import timedelta

# ── Setup Django ──────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

import django
django.setup()

from django.utils.timezone import now
from django.conf import settings
from apps.ticket.models import FrequentClient, FrequentClientEvent

# ── Redis (opcional, para SSE en tiempo real) ──────────────────────────────────
def get_redis():
    try:
        import redis
        r = redis.Redis(
            host=getattr(settings, 'REDIS_HOST', 'localhost'),
            port=getattr(settings, 'REDIS_PORT', 6379),
            db=getattr(settings, 'REDIS_DB', 1),
            password=getattr(settings, 'REDIS_PASSWORD', None),
            decode_responses=True,
            socket_connect_timeout=2,
        )
        r.ping()
        return r
    except Exception as e:
        print(f"  [REDIS] No disponible: {e} — los eventos no se publicarán en tiempo real")
        return None


def publish_event(r, event):
    """Publica el evento al canal Redis del panel SSE."""
    if not r:
        return
    event_map = {
        'ENTRY_SUCCESS':       ('subscriber_entry',  'entrada_abonados:events'),
        'EXIT_SUCCESS':        ('subscriber_exit',   'salida_abonados:events'),
        'ENTRY_DENIED':        ('subscriber_denied', 'entrada_abonados:events'),
        'EXIT_DENIED':         ('subscriber_denied', 'salida_abonados:events'),
        'ENTRY_NO_SUBSCRIBER': ('subscriber_denied', 'entrada_abonados:events'),
        'EXIT_NO_SUBSCRIBER':  ('subscriber_denied', 'salida_abonados:events'),
        'ENTRY_MANUAL':        ('subscriber_manual', 'entrada_abonados:events'),
        'EXIT_MANUAL':         ('subscriber_manual', 'salida_abonados:events'),
        'ENTRY_OPEN_TICKET':   ('subscriber_entry',  'entrada_abonados:events'),
        'ENTRY_EXPIRED':       ('subscriber_denied', 'entrada_abonados:events'),
    }
    sse_event, channel = event_map.get(event.event_type, ('subscriber_event', 'entrada_abonados:events'))
    payload = json.dumps({'event': sse_event, 'event_id': event.id, 'timestamp': event.timestamp.isoformat()})
    try:
        r.publish(channel, payload)
    except Exception as e:
        print(f"  [REDIS] Error publicando: {e}")


def create_event(event_type, subscriber=None, license_plate=None, subscription_status=None,
                 subscription_end=None, opened_by='ocr', camera_name=None, offset_minutes=0):
    """Crea un FrequentClientEvent en la BD."""
    if camera_name is None:
        camera_name = 'Entrada abonado' if 'ENTRY' in event_type else 'Salida abonado'

    subscriber_name = None
    if subscriber:
        subscriber_name = subscriber.full_name
        if license_plate is None:
            license_plate = subscriber.license_plate
        if subscription_status is None and subscriber.subscription_end:
            from django.utils.timezone import localtime
            sub_end = localtime(subscriber.subscription_end).date() if subscriber.subscription_end else None
            today = now().date()
            if sub_end:
                days_left = (sub_end - today).days
                if days_left < 0:
                    subscription_status = 'expired'
                elif days_left <= 7:
                    subscription_status = 'expiring_soon'
                else:
                    subscription_status = 'valid'
        if subscription_end is None and subscriber.subscription_end:
            from django.utils.timezone import localtime
            subscription_end = localtime(subscriber.subscription_end).date()

    ts = now() - timedelta(minutes=offset_minutes)

    event = FrequentClientEvent.objects.create(
        event_type=event_type,
        camera_name=camera_name,
        license_plate=license_plate,
        timestamp=ts,
        subscriber=subscriber,
        subscriber_name=subscriber_name,
        subscription_status=subscription_status,
        subscription_end=subscription_end,
        opened_by=opened_by,
        ocr_confidence=round(random.uniform(0.82, 1.0), 2),
    )
    return event


def main():
    parser = argparse.ArgumentParser(description='Simula eventos del pedestal de abonados')
    parser.add_argument('--count', type=int, default=10, help='Cantidad de eventos a generar')
    parser.add_argument('--clear', action='store_true', help='Eliminar eventos existentes antes de generar')
    args = parser.parse_args()

    if args.clear:
        deleted = FrequentClientEvent.objects.all().delete()
        print(f"[CLEAR] {deleted[0]} eventos eliminados.")

    r = get_redis()

    # Obtener abonados disponibles
    subscribers = list(FrequentClient.objects.filter(is_active=True)[:10])
    has_subscribers = bool(subscribers)

    if not has_subscribers:
        print("[INFO] No hay abonados activos en la BD. Se generarán eventos sin abonado asociado.")

    # Definir escenarios de simulación
    from datetime import date
    today = date.today()

    scenarios = [
        # (event_type, subscription_status, subscription_end, opened_by, description)
        ('ENTRY_SUCCESS',       'valid',         today + timedelta(days=20), 'ocr',         'Entrada abonado vigente'),
        ('ENTRY_SUCCESS',       'expiring_soon', today + timedelta(days=5),  'ocr',         'Entrada — abono por vencer'),
        ('ENTRY_SUCCESS',       'grace_period',  today - timedelta(days=2),  'ocr',         'Entrada — período de gracia'),
        ('ENTRY_EXPIRED',       'expired',       today - timedelta(days=10), 'ocr',         'Entrada bloqueada — abono vencido'),
        ('EXIT_SUCCESS',        'valid',         today + timedelta(days=15), 'ocr',         'Salida libre'),
        ('ENTRY_NO_SUBSCRIBER', None,            None,                       'ocr',         'Patente no registrada como abonado'),
        ('EXIT_NO_SUBSCRIBER',  None,            None,                       'ocr',         'Salida — patente no registrada'),
        ('ENTRY_MANUAL',        None,            None,                       'rfid_master', 'Apertura manual con tarjeta maestra'),
        ('EXIT_MANUAL',         None,            None,                       'rfid_master', 'Salida manual con tarjeta maestra'),
        ('ENTRY_OPEN_TICKET',   None,            None,                       'ocr',         'Ingresó con ticket de cobro abierto'),
        ('ENTRY_DENIED',        'expired',       today - timedelta(days=30), 'ocr',         'Entrada denegada genérica'),
    ]

    count = min(args.count, len(scenarios) * (max(1, len(subscribers)) if has_subscribers else 1))
    created = []

    print(f"\nGenerando {args.count} evento(s)...\n")

    for i in range(args.count):
        scenario = scenarios[i % len(scenarios)]
        event_type, sub_status, sub_end, opened_by, description = scenario

        # Elegir abonado si el escenario lo permite
        subscriber = None
        license_plate = None
        if has_subscribers and event_type not in ('ENTRY_NO_SUBSCRIBER', 'EXIT_NO_SUBSCRIBER', 'ENTRY_MANUAL', 'EXIT_MANUAL'):
            subscriber = random.choice(subscribers)
        elif event_type in ('ENTRY_NO_SUBSCRIBER', 'EXIT_NO_SUBSCRIBER'):
            # Patente ficticia
            letters = 'ABCDEFGHJKLMNPRSTUVWXYZ'
            digits = '0123456789'
            license_plate = ''.join(random.choices(letters, k=3)) + ''.join(random.choices(digits, k=3))

        offset_minutes = i * 2  # distribuir en el tiempo

        event = create_event(
            event_type=event_type,
            subscriber=subscriber,
            license_plate=license_plate,
            subscription_status=sub_status,
            subscription_end=sub_end,
            opened_by=opened_by,
            offset_minutes=offset_minutes,
        )
        created.append(event)
        publish_event(r, event)

        plate_info = event.license_plate or '—'
        name_info = event.subscriber_name or '(sin abonado)'
        ts_str = event.timestamp.strftime('%H:%M')
        print(f"  [{ts_str}] {event_type:<22} | {plate_info:<10} | {name_info:<25} | {description}")

    print(f"\nOK: {len(created)} evento(s) creado(s). Recarga /ticket/panel/ para verlos.")
    if r:
        print("OK: Eventos publicados a Redis - el panel SSE deberia actualizarse automaticamente.")


if __name__ == '__main__':
    main()
