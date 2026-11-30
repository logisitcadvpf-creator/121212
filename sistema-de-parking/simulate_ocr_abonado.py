#!/usr/bin/env python3
"""
simulate_ocr_abonado.py
Simula un envío del OCR (un abonado pasando frente a la cámara) para testear
los pedestales TAL CUAL están configurados en la BD, sin tocar el hardware ni el OCR.

Qué hace
--------
Publica en el canal Redis 'ocr:detections' el MISMO mensaje que manda el sistema OCR
real (lo consume pedestal_entrada_abonados.py → process_detection):

    { "camera_name": "<camera_patente del pedestal>", "deteccion": "<patente>", "timestamp": "<iso>" }

El daemon valida la patente contra ticket_frequentclient y, si es abonado, publica el
comando de apertura en el canal de barrera del pedestal + un evento al browser. Con
--watch este script escucha esas reacciones y te las muestra, así verificás de punta a
punta que cada pedestal (entrada-1, entrada-2, salida) está bien cableado.

IMPORTANTE
----------
- Correr EN EL SERVER (donde están la BD, Redis y el daemon corriendo).
- El daemon pedestal_entrada_abonados.py DEBE estar corriendo para que haya reacción.
- Si el listener de hardware está conectado, esto ABRE LA BARRERA FÍSICA de verdad.
- Por el freeze global (2 min) tras una apertura en entrada, este script usa por
  defecto un abonado DISTINTO por pedestal para que cada test sea independiente.
  Forzá uno solo con --plate (sabiendo que la 2da entrada quedará congelada).

Uso
---
    python simulate_ocr_abonado.py --list                 # solo mostrar ruteo, no publica
    python simulate_ocr_abonado.py --watch 8              # testea todos los pedestales activos
    python simulate_ocr_abonado.py --slugs entrada-1,entrada-2,salida --watch 8
    python simulate_ocr_abonado.py --plate ZZ336NP --slugs entrada-1 --watch 8
"""

import os
import sys
import json
import time
import argparse
import threading
from datetime import datetime

# ── Setup Django ────────────────────────────────────────────────────────────
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django
django.setup()

import redis
from django.conf import settings
from django.utils.timezone import now, localtime
from apps.settings.models import Pedestal
from apps.ticket.models import FrequentClient

OCR_CHANNEL = 'ocr:detections'


def get_redis():
    """Conexión Redis usando la misma config que Django/el daemon."""
    return redis.Redis(
        host=getattr(settings, 'REDIS_HOST', 'localhost'),
        port=getattr(settings, 'REDIS_PORT', 6379),
        db=getattr(settings, 'REDIS_DB', 1),
        password=getattr(settings, 'REDIS_PASSWORD', None),
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=3,
    )


def resolve_pedestals(slugs=None):
    """Pedestales activos con cámara de patente. Filtra por slugs si se pasan."""
    qs = Pedestal.objects.filter(is_active=True)
    peds = []
    for ped in qs:
        cam = (ped.camera_patente or '').strip()
        if not cam:
            continue
        if slugs and ped.slug not in slugs:
            continue
        peds.append(ped)
    return peds


def pick_valid_subscribers(count):
    """Devuelve `count` abonados activos con suscripción vigente (distintos)."""
    qs = (FrequentClient.objects
          .filter(is_active=True, subscription_end__gt=now())
          .order_by('-subscription_end')[:count])
    return list(qs)


def watcher(r, pedestals, stop_evt, seconds):
    """Escucha barrier:command, barrier:status y los channel_events de cada pedestal."""
    channels = {'barrier:status'}  # respuesta de los listeners de hardware
    for ped in pedestals:
        ch = (ped.barrier_command_channel or 'barrier:command')
        channels.add(ch)
        if ped.channel_events:
            channels.add(ped.channel_events)
    pubsub = r.pubsub()
    pubsub.subscribe(*channels)
    print(f"\n[WATCH] Escuchando {seconds}s en: {', '.join(sorted(channels))}\n")
    t_end = time.time() + seconds
    while not stop_evt.is_set() and time.time() < t_end:
        msg = pubsub.get_message(timeout=0.5)
        if not msg or msg['type'] != 'message':
            continue
        ch = msg['channel']
        try:
            data = json.loads(msg['data'])
        except Exception:
            data = msg['data']
        if ch == 'barrier:status':
            st = (data.get('status') if isinstance(data, dict) else '') or ''
            # exa_io_minimal publica OPENING (en curso) -> OPEN (éxito); ERROR si falló el relé.
            icon = {'OPEN': '🟢', 'success': '🟢', 'OPENING': '🟡', 'ERROR': '🔴'}.get(st, '⚪')
            print(f"  {icon} STATUS  [barrier:status] device={data.get('device_id')} "
                  f"status={st} msg={data.get('message') or data.get('error') or ''}  <- RESPONDIÓ UN LISTENER")
        elif 'barrier' in ch or (isinstance(data, dict) and data.get('command') == 'OPEN'):
            print(f"  ✅ BARRERA [{ch}] device={data.get('device_id')} relay={data.get('relay')} "
                  f"patente={data.get('license_plate')} abonado={data.get('subscriber_name')}")
        else:
            print(f"  📺 BROWSER [{ch}] patente={data.get('license_plate')} "
                  f"abonado={data.get('subscriber_name')} valido={data.get('is_valid_subscriber')} "
                  f"vencido={data.get('is_expired_denied')}")
    try:
        pubsub.unsubscribe(); pubsub.close()
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser(description='Simula detecciones OCR de abonados sobre los pedestales configurados')
    ap.add_argument('--slugs', help='Slugs separados por coma (ej: entrada-1,entrada-2,salida). Default: todos los activos')
    ap.add_argument('--plate', help='Forzar una patente concreta para TODOS los pedestales (si no, uno distinto por pedestal)')
    ap.add_argument('--watch', type=int, default=0, metavar='SEG', help='Escuchar reacciones (barrera/browser). Se autoextiende para cubrir el procesamiento serial del daemon')
    ap.add_argument('--list', action='store_true', help='Solo mostrar el ruteo y salir (no publica nada)')
    ap.add_argument('--delay', type=float, default=4.0, help='Segundos entre cada publicación (default 4.0; el daemon se bloquea ~3s por detección esperando el frame del OCR)')
    ap.add_argument('--barrier', action='store_true',
                    help='Modo barrera: publica OPEN directo a barrier:command por device_id (saltea OCR/daemon) '
                         'para testear SOLO el listener de hardware. Mirá barrier:status para ver quién responde.')
    args = ap.parse_args()

    slugs = [s.strip() for s in args.slugs.split(',')] if args.slugs else None
    r = get_redis()
    try:
        r.ping()
    except Exception as e:
        print(f"[ERROR] No hay Redis en {settings.REDIS_HOST}:{settings.REDIS_PORT} → {e}")
        return 1

    pedestals = resolve_pedestals(slugs)
    if not pedestals:
        print("[ERROR] No hay pedestales activos con cámara de patente"
              + (f" para slugs={slugs}" if slugs else ""))
        return 1

    # ── Mostrar ruteo (esto ya valida la config: cámara → slug/barrera/canales) ──
    print("=" * 78)
    print("  PEDESTALES CONFIGURADOS (BD)")
    print("=" * 78)
    for ped in pedestals:
        direction = 'entrada' if ped.kind in {'ENTRADA_MIXTA', 'ENTRADA_ABONADOS', 'ENTRADA_HORA'} else 'salida'
        print(f"  slug={ped.slug:<12} kind={ped.kind:<16} dir={direction}")
        print(f"      camara_patente : '{ped.camera_patente}'  <- camera_name que mandará el OCR")
        print(f"      barrera        : device={ped.barrier_device_id} relay={ped.barrier_relay} canal={ped.barrier_command_channel}")
        print(f"      canal eventos  : {ped.channel_events}")
    print("=" * 78)

    # ¿Hay alguien escuchando ocr:detections? (= daemon corriendo)
    try:
        nsub = r.execute_command('PUBSUB', 'NUMSUB', OCR_CHANNEL)
        listeners = int(nsub[1]) if len(nsub) > 1 else 0
    except Exception:
        listeners = -1
    print(f"  Suscriptores a '{OCR_CHANNEL}': {listeners} "
          + ("(daemon OK)" if listeners and listeners > 0 else "⚠ NADIE ESCUCHA — ¿está corriendo pedestal_entrada_abonados.py?"))
    print("=" * 78)

    if args.list:
        return 0

    # ── Elegir abonado(s) — solo en modo OCR ─────────────────────────────────
    plate_for, name_for = {}, {}
    if not args.barrier:
        if args.plate:
            plate = args.plate.upper().replace(' ', '')
            sub = FrequentClient.objects.filter(license_plate__iexact=plate).first()
            if not sub:
                print(f"[WARN] La patente {plate} NO está en ticket_frequentclient (el pedestal la rechazará).")
            plate_for = {ped.slug: plate for ped in pedestals}
            name_for = {ped.slug: (sub.full_name if sub else '(no abonado)') for ped in pedestals}
        else:
            subs = pick_valid_subscribers(len(pedestals))
            if len(subs) < len(pedestals):
                print(f"[ERROR] Solo hay {len(subs)} abonado(s) vigente(s) y se necesitan {len(pedestals)}. "
                      f"Usá --plate para reutilizar uno (ojo freeze) o reducí --slugs.")
                return 1
            for ped, sub in zip(pedestals, subs):
                plate_for[ped.slug] = sub.license_plate.upper().replace(' ', '')
                name_for[ped.slug] = sub.full_name

    # ── Watcher opcional ─────────────────────────────────────────────────────
    stop_evt = threading.Event()
    wt = None
    if args.watch:
        # El daemon procesa en serie y se bloquea ~3.5s por detección (timeout del frame OCR).
        # La ventana debe cubrir: publicación de todas + ~4s de margen por la última apertura.
        needed = int(len(pedestals) * max(args.delay, 4.0) + 6)
        eff_watch = max(args.watch, needed)
        if eff_watch != args.watch:
            print(f"[INFO] Ventana de escucha extendida a {eff_watch}s (procesamiento serial del daemon)")
        wt = threading.Thread(target=watcher, args=(r, pedestals, stop_evt, eff_watch), daemon=True)
        wt.start()
        time.sleep(0.5)  # que alcance a suscribirse antes de publicar

    if args.barrier:
        # ── Modo barrera: OPEN directo a cada device_id (saltea OCR/daemon) ────
        print("\n[PUBLICANDO COMANDOS OPEN DE BARRERA]  (solo se mueve la barrera cuyo listener")
        print(" tenga el device_id EXACTO en su exa_io_config.json; mirá las líneas 🟢/🔴 STATUS)\n")
        for ped in pedestals:
            cmd_channel = ped.barrier_command_channel or 'barrier:command'
            payload = {
                'command': 'OPEN',
                'relay': ped.barrier_relay or 'R1',
                'device_id': ped.barrier_device_id,
                'timestamp': datetime.now().isoformat(),
                'requested_by': 'simulate_ocr_abonado',
                'reason': 'test_barrera',
            }
            n = r.publish(cmd_channel, json.dumps(payload))
            print(f"  → {ped.slug:<12} device={ped.barrier_device_id:<20} relay={ped.barrier_relay} "
                  f"canal={cmd_channel}  [{n} receptor(es) en el canal]")
            time.sleep(max(args.delay, 2.0))
    else:
        # ── Modo OCR: detección de abonado a ocr:detections ───────────────────
        print("\n[PUBLICANDO DETECCIONES OCR]")
        for ped in pedestals:
            payload = {
                'camera_name': ped.camera_patente,
                'deteccion': plate_for[ped.slug],
                'timestamp': datetime.now().isoformat(),
            }
            n = r.publish(OCR_CHANNEL, json.dumps(payload))
            print(f"  → {ped.slug:<12} cam='{ped.camera_patente}' patente={plate_for[ped.slug]} "
                  f"({name_for[ped.slug]})  [{n} receptor(es)]")
            time.sleep(args.delay)

    if wt:
        wt.join()
    print("\nListo.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
