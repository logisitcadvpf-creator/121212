#!/usr/bin/env python
"""
RFID Reader - Lector de tarjetas RFID USB (R20C-USB-14H)
Escucha lecturas del lector RFID (keyboard wedge) y envía comando de apertura a Redis
"""

import keyboard
import redis
import json
import time
from datetime import datetime
import logging
import sys
import io

# ==================================================
# LOGGING
# ==================================================

# Configurar stdout con UTF-8 para Windows
if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

# Configurar logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('rfid_reader.log', encoding='utf-8'),
        logging.StreamHandler(sys.stdout)
    ]
)

logger = logging.getLogger(__name__)

# ==================================================
# CONFIGURACIÓN
# ==================================================

REDIS_HOST = "192.168.1.100"
REDIS_PORT = 6379
REDIS_DB = 1
REDIS_PASSWORD = "CAMBIAR_CLAVE"

DEVICE_ID = "PEDESTAL_ABONADOS_INGRESO"
RELAY = "R1"  # Relé que controla la barrera de entrada

# Buffer para acumular la lectura del UID
card_buffer = ""
last_read_time = None
READ_TIMEOUT = 2  # segundos - si pasan 2 segundos sin teclas, limpiar buffer

# ==================================================
# CONEXIÓN REDIS
# ==================================================

def connect_redis():
    """Conecta a Redis"""
    try:
        r = redis.Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            db=REDIS_DB,
            password=REDIS_PASSWORD if REDIS_PASSWORD else None,
            decode_responses=True
        )
        r.ping()
        logger.info(f"✓ Conectado a Redis: {REDIS_HOST}:{REDIS_PORT}/DB{REDIS_DB}")
        return r
    except Exception as e:
        logger.error(f"❌ Error conectando a Redis: {e}")
        return None

r = connect_redis()

# ==================================================
# ENVÍO DE COMANDO
# ==================================================

def send_barrier_command(card_uid):
    """
    Envía comando de apertura de barrera a Redis

    Args:
        card_uid: UID de la tarjeta leída
    """
    if not r:
        logger.error("❌ No hay conexión a Redis")
        return False

    try:
        command_data = {
            'command': 'OPEN',
            'relay': RELAY,
            'device_id': DEVICE_ID,
            'card_uid': card_uid,
            'timestamp': datetime.now().isoformat()
        }

        # Publicar comando en canal barrier:command
        r.publish('barrier:command', json.dumps(command_data))

        logger.info(f"✓ Comando enviado: Abrir barrera para tarjeta {card_uid}")

        # También registrar evento
        event_data = {
            'device_id': DEVICE_ID,
            'event_type': 'rfid_read',
            'card_uid': card_uid,
            'timestamp': datetime.now().isoformat()
        }
        r.publish('hardware:events', json.dumps(event_data))

        return True

    except Exception as e:
        logger.error(f"❌ Error enviando comando: {e}")
        return False

# ==================================================
# LECTURA DEL TECLADO
# ==================================================

def on_key_event(event):
    """
    Callback que se ejecuta cuando se presiona una tecla
    Acumula caracteres hasta detectar Enter
    """
    global card_buffer, last_read_time

    # Solo procesar eventos de "key down"
    if event.event_type != keyboard.KEY_DOWN:
        return

    current_time = time.time()

    # Si pasó mucho tiempo desde la última tecla, limpiar buffer
    if last_read_time and (current_time - last_read_time) > READ_TIMEOUT:
        if card_buffer:
            logger.warning(f"⚠ Timeout: buffer limpiado ({card_buffer})")
        card_buffer = ""

    last_read_time = current_time

    # Enter indica fin de lectura
    if event.name == 'enter':
        if card_buffer:
            # Validar que sea formato hexadecimal válido
            if len(card_buffer) >= 8:  # Mínimo 8 caracteres
                logger.info(f"\n📇 Tarjeta leída: {card_buffer}")
                send_barrier_command(card_buffer)
            else:
                logger.warning(f"⚠ Lectura inválida (muy corta): {card_buffer}")

            # Limpiar buffer
            card_buffer = ""
        return

    # Acumular caracteres (números y letras para hex)
    if len(event.name) == 1 and event.name.isalnum():
        card_buffer += event.name.upper()
        # No hacer log de cada tecla para no saturar

    # Detectar si el buffer se está llenando mucho sin Enter
    if len(card_buffer) > 20:
        logger.warning(f"⚠ Buffer muy largo sin Enter: {card_buffer}")
        card_buffer = ""

# ==================================================
# MAIN
# ==================================================

def main():
    """Función principal"""
    logger.info("=" * 60)
    logger.info("RFID READER - Sistema de control de acceso")
    logger.info("=" * 60)
    logger.info(f"Device ID: {DEVICE_ID}")
    logger.info(f"Redis: {REDIS_HOST}:{REDIS_PORT}/DB{REDIS_DB}")
    logger.info(f"Relé: {RELAY}")
    logger.info("=" * 60)

    if not r:
        logger.error("❌ No se pudo conectar a Redis. Saliendo...")
        return

    logger.info("✓ Esperando lecturas de tarjetas RFID...")
    logger.info("  (Presiona Ctrl+C para salir)")
    logger.info("")

    # Registrar callback para todas las teclas
    keyboard.hook(on_key_event)

    try:
        # Mantener el programa corriendo
        keyboard.wait()  # Espera infinita hasta Ctrl+C
    except KeyboardInterrupt:
        logger.info("\n\n✓ Programa detenido por usuario")
    except Exception as e:
        logger.error(f"❌ Error: {e}")
    finally:
        keyboard.unhook_all()
        if r:
            logger.info("✓ Desconectado de Redis")

if __name__ == "__main__":
    main()
