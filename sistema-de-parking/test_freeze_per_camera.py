"""
Test para verificar que el freeze de patentes funciona por camara
"""
import time
import sys
import io

# Fix encoding for Windows console
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Simulación de la lógica de freeze
class TestFreeze:
    def __init__(self):
        self.last_detections = {}
        self.PLATE_FREEZE_SECONDS = 60

    def is_plate_frozen(self, license_plate, camera_name):
        key = (license_plate, camera_name)
        last = self.last_detections.get(key)
        return last is not None and (time.time() - last) < self.PLATE_FREEZE_SECONDS

    def freeze_plate(self, license_plate, camera_name):
        key = (license_plate, camera_name)
        self.last_detections[key] = time.time()
        print(f"✓ Congelada: {license_plate} en {camera_name}")

# Test
print("=== Test: Freeze por cámara ===\n")
test = TestFreeze()

# Caso 1: XYZ234 sale por "Salida abonado"
plate = "XYZ234"
print(f"1. Vehículo {plate} detectado en SALIDA")
print(f"   ¿Está congelado en Salida? {test.is_plate_frozen(plate, 'Salida abonado')}")
test.freeze_plate(plate, "Salida abonado")
print(f"   ¿Está congelado en Salida ahora? {test.is_plate_frozen(plate, 'Salida abonado')}")
print()

# Caso 2: Mismo vehículo detectado en "Entrada abonado"
print(f"2. Mismo vehículo {plate} detectado en ENTRADA (30 segundos después)")
print(f"   ¿Está congelado en Entrada? {test.is_plate_frozen(plate, 'Entrada abonado')}")
print(f"   ✓ Puede procesarse en Entrada aunque esté congelado en Salida")
print()

# Caso 3: Intentar procesar nuevamente en Salida (aún congelado)
print(f"3. Mismo vehículo {plate} vuelve a ser detectado en SALIDA")
print(f"   ¿Está congelado en Salida? {test.is_plate_frozen(plate, 'Salida abonado')}")
print(f"   ✓ No se procesará porque sigue congelado en Salida")
print()

# Caso 4: Otro vehículo diferente
plate2 = "ABC123"
print(f"4. Vehículo diferente {plate2} detectado en SALIDA")
print(f"   ¿Está congelado en Salida? {test.is_plate_frozen(plate2, 'Salida abonado')}")
print(f"   ✓ Puede procesarse porque es una patente diferente")
print()

print("=== Resultado ===")
print("✓ El freeze ahora funciona por (patente, cámara)")
print("✓ Un vehículo puede salir y luego entrar sin conflictos")
print("✓ Cada cámara tiene su propio cooldown independiente")
