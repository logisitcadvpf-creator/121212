r"""
Muestra en vivo lo que el OCR publica en Redis y las órdenes de barrera.
SOLO LEE: no publica nada ni cambia nada. Sirve para comprobar en el lugar que
los filtros funcionan: una patente descartada por un filtro NO tiene que aparecer
acá; una publicada sí, y si abre la barrera aparece la orden "BARRERA".

Uso (desde la carpeta del LPR):
    .venv\Scripts\python.exe herramientas\ver_redis.py              (todas las cámaras)
    .venv\Scripts\python.exe herramientas\ver_redis.py "Entrada MT" (solo esa cámara)
Cortar con Ctrl+C.
"""
import json
import sys
from datetime import datetime

import redis

# Mismo Redis que usa el OCR (OCR.py -> OCRRedisPublisher)
r = redis.Redis(host='localhost', port=6379, db=1, password='CAMBIAR_CLAVE')
solo = sys.argv[1] if len(sys.argv) > 1 else None

ps = r.pubsub()
ps.subscribe('ocr:detections', 'barrier:command')
print('Escuchando Redis (solo lectura). Ctrl+C para salir.'
      + (f' Cámara: {solo}' if solo else ''))
try:
    for m in ps.listen():
        if m['type'] != 'message':
            continue
        hora = datetime.now().strftime('%H:%M:%S')
        canal = m['channel'].decode()
        try:
            d = json.loads(m['data'])
        except ValueError:
            continue
        if canal == 'ocr:detections':
            if solo and d.get('camera_name') != solo:
                continue
            tipo = 'PROMEDIO' if d.get('is_average') else 'lectura '
            print(f"{hora}  OCR  {tipo}  {d.get('camera_name', ''):<16} {d.get('deteccion', '')}")
        else:
            print(f"{hora}  >>> BARRERA  {d.get('device_id', '')}  {d.get('reason', '')}  "
                  f"{d.get('license_plate') or d.get('plate') or ''}")
except KeyboardInterrupt:
    pass
