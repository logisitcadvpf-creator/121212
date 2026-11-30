import os, time, json, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()
from decouple import config
import redis
from apps.settings.models import Pedestal

print("== PEDESTALES (form/BD) ==")
for p in Pedestal.objects.all():
    print(f"  {p.slug:10} {p.kind:14} dev={p.barrier_device_id} "
          f"dev_exit={p.barrier_device_id_exit or '-'} "
          f"cam_pat={p.camera_patente!r} cam_cat={p.camera_categoria!r} active={p.is_active}")

r = redis.Redis(
    host=config('REDIS_HOST', default='localhost'),
    port=config('REDIS_PORT', default=6379, cast=int),
    db=config('REDIS_DB', default=1, cast=int),
    password=config('REDIS_PASSWORD', default='CAMBIAR_CLAVE'),
    decode_responses=True,
)

print("\n== BARRERAS VIVAS (keys barrier:state:*) ==")
keys = list(r.scan_iter(match='barrier:state:*'))
if not keys:
    print("  (ninguna — revisar que exa_io este conectado)")
for k in sorted(keys):
    print("  ", k, "=>", r.get(k))

print("\n== CAMARAS OCR (escuchando ocr:detections 40s) ==")
print("   >> Pasa una patente frente a CADA camara (Entrada 1, Entrada MT, Salida)")
ps = r.pubsub(); ps.subscribe('ocr:detections')
seen = {}
t0 = time.time()
while time.time() - t0 < 40:
    m = ps.get_message(timeout=1.0)
    if m and m['type'] == 'message':
        try:
            d = json.loads(m['data']); cam = d.get('camera_name')
            if cam:
                seen[cam] = seen.get(cam, 0) + 1
        except Exception:
            pass
for cam, n in sorted(seen.items()):
    print(f"  {cam!r:32} ({n} detecciones)")
if not seen:
    print("  (sin detecciones — genera trafico frente a las camaras)")
