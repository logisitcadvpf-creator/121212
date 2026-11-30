"""Script de prueba para verificar que fast-alpr (detector + OCR de patentes) funciona,
con o sin GPU. Reemplaza al benchmark de EasyOCR de la version anterior (LPR-2.0.0):
esta version del LPR ya no usa EasyOCR, usa fast-alpr (detector YOLO ONNX +
'argentinian-plates-cnn-synth-model')."""
import time
import numpy as np
from fast_alpr import ALPR

try:
    import torch
    cuda_available = torch.cuda.is_available()
except ImportError:
    cuda_available = False

print("=" * 60)
print("PRUEBA DE fast-alpr (detector + OCR de patentes)")
print("=" * 60)

print(f"\nCUDA disponible (para el detector/OCR de fast-alpr): {cuda_available}")
if cuda_available:
    print(f"GPU detectada: {torch.cuda.get_device_name(0)}")

print("\n" + "=" * 60)
print("Inicializando fast-alpr...")
print("=" * 60)

start_init = time.time()
alpr = ALPR(
    detector_model="yolo-v9-t-384-license-plate-end2end",
    ocr_model="argentinian-plates-cnn-synth-model",
    ocr_device=("cuda" if cuda_available else "cpu"),
)
init_time = time.time() - start_init
print(f"\n[OK] fast-alpr inicializado en {init_time:.2f} segundos "
      "(la primera vez incluye la descarga de los modelos ONNX)")

# Imagen sintética de prueba (no va a detectar ninguna patente real, es solo para
# medir tiempos de inferencia end-to-end del pipeline detector+OCR).
print("\n" + "=" * 60)
print("Realizando prueba de inferencia en imagen sintetica...")
print("=" * 60)

test_image = np.random.randint(0, 256, size=(720, 1280, 3), dtype=np.uint8)

print("\nEjecutando warm-up...")
start = time.time()
_ = alpr.predict(test_image)
warmup_time = time.time() - start
print(f"Warm-up completado en {warmup_time:.2f} segundos")

print("\nEjecutando prueba de rendimiento (10 iteraciones)...")
times = []
for i in range(10):
    start = time.time()
    _ = alpr.predict(test_image)
    elapsed = time.time() - start
    times.append(elapsed)
    print(f"  Iteracion {i+1}: {elapsed:.4f}s")

avg_time = sum(times) / len(times)
print(f"\nTiempo promedio por frame: {avg_time:.4f}s ({1/avg_time:.1f} FPS)")

print("\n" + "=" * 60)
print("RESULTADO")
print("=" * 60)
print("[OK] fast-alpr funciona correctamente")
print(f"[OK] Velocidad de procesamiento (frame sintetico, sin patente real): {1/avg_time:.1f} FPS")
print("\nIMPORTANTE: esto mide velocidad, no precision. Para medir precision real,")
print("usar el pipeline completo (src/OCR.py) contra video/RTSP con patentes reales.")
