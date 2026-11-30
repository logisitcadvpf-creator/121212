#!/usr/bin/env python
"""
Script simple y stateless para abrir la barrera.
Se ejecuta, envía el comando, y termina.
Sin estado persistente, sin threads, sin complejidad.
"""

import serial
import time
import json
import sys
from pathlib import Path

def load_config():
    """Carga configuración del JSON"""
    config_file = Path(__file__).parent / "exa_io_config.json"

    if not config_file.exists():
        print(f"❌ Error: No se encontró {config_file}")
        sys.exit(1)

    with open(config_file, 'r', encoding='utf-8') as f:
        return json.load(f)

def open_barrier(relay='R1'):
    """
    Abre la barrera enviando comando al Arduino

    Args:
        relay: Comando a enviar (R1, R2, R3)
    """
    config = load_config()

    port = config.get('serial_port')
    baudrate = config.get('serial_baudrate', 9600)
    device_id = config.get('device_id', 'PEDESTAL_IO')

    if not port:
        print(f"❌ Error: serial_port no configurado en exa_io_config.json")
        sys.exit(1)

    print(f"📡 Abriendo barrera...")
    print(f"   Device: {device_id}")
    print(f"   Puerto: {port}")
    print(f"   Relay: {relay}")

    try:
        # Abrir puerto serial
        ser = serial.Serial(port, baudrate, timeout=1)
        time.sleep(0.1)  # Esperar estabilización

        # Limpiar buffers para empezar limpio
        ser.reset_input_buffer()
        ser.reset_output_buffer()

        # Enviar comando
        command = f"{relay}\n"
        ser.write(command.encode())
        ser.flush()

        print(f"✓ Comando '{relay}' enviado exitosamente")

        # Esperar un momento para que el Arduino procese
        time.sleep(0.2)

        # Leer respuesta si hay (opcional)
        if ser.in_waiting > 0:
            response = ser.readline().decode(errors='ignore').strip()
            print(f"   Respuesta Arduino: {response}")

        # Cerrar puerto
        ser.close()
        print(f"✓ Puerto serial cerrado")

        return True

    except serial.SerialException as e:
        print(f"❌ Error de puerto serial: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"❌ Error inesperado: {e}")
        sys.exit(1)

if __name__ == '__main__':
    # Obtener relay del argumento (por defecto R1)
    relay = sys.argv[1] if len(sys.argv) > 1 else 'R1'

    print("\n" + "="*60)
    print("APERTURA DE BARRERA - Script Stateless")
    print("="*60)

    success = open_barrier(relay)

    if success:
        print("="*60)
        print("✓ APERTURA EXITOSA")
        print("="*60 + "\n")
        sys.exit(0)
    else:
        print("="*60)
        print("❌ APERTURA FALLIDA")
        print("="*60 + "\n")
        sys.exit(1)
