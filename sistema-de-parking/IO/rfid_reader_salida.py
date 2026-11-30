#!/usr/bin/env python
"""
RFID Reader - Lector de tarjetas RFID USB (R20C-USB-14H) - SALIDA ABONADOS
Escucha lecturas del lector RFID (keyboard wedge) y envía comando de apertura a Redis

IMPORTANTE: Este script valida los tickets QR contra la API antes de abrir la barrera.
Solo abre si el ticket existe y está CERRADO (pagado).
"""

import keyboard
import redis
import json
import time
import requests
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
        logging.FileHandler('rfid_reader_salida.log', encoding='utf-8'),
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

DEVICE_ID = "PEDESTAL_ABONADOS_SALIDA"
RELAY = "R1"  # Relé que controla la barrera de salida

# API de validación de tickets
API_BASE_URL = "http://127.0.0.1:8000"  # URL del servidor Django
API_QR_EXIT_ENDPOINT = "/api/ticket/qr/exit/"
API_RFID_EXIT_ENDPOINT = "/api/ticket/rfid/subscriber-exit/"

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
# DETECCIÓN DE TIPO DE CÓDIGO
# ==================================================

def detect_code_type(code):
    """
    Detecta si el código escaneado es un ticket QR o una tarjeta RFID

    Args:
        code: Código escaneado (ya normalizado a mayúsculas)

    Returns:
        dict: {'type': 'qr'|'rfid', 'value': str}
    """
    code = code.strip().upper()

    # Formato de ticket QR: T2606050042 (empieza con T; las tarjetas RFID son hex
    # y nunca empiezan con T, así que el prefijo alcanza para distinguir).
    if code.startswith('T'):
        return {'type': 'qr', 'value': code}

    # Si no es QR, asumir que es RFID (UID hexadecimal)
    return {'type': 'rfid', 'value': code}

# ==================================================
# VALIDACIÓN VIA API
# ==================================================

def validate_qr_ticket(ticket_number):
    """
    Valida un ticket QR contra la API antes de abrir la barrera.
    Solo retorna True si el ticket existe y está CERRADO (pagado).

    Args:
        ticket_number: Número de ticket (ej: T2606050042)

    Returns:
        dict: {'valid': bool, 'message': str, 'data': dict|None}
    """
    try:
        url = f"{API_BASE_URL}{API_QR_EXIT_ENDPOINT}"
        payload = {'ticket_number': ticket_number}

        logger.info(f"Validando ticket QR via API: {ticket_number}")
        logger.info(f"  URL: {url}")

        response = requests.post(
            url,
            json=payload,
            headers={'Content-Type': 'application/json'},
            timeout=10
        )

        data = response.json()

        if response.status_code == 200:
            logger.info(f"✓ Ticket válido y pagado: {ticket_number}")
            return {
                'valid': True,
                'message': data.get('message', 'Ticket válido'),
                'data': data
            }
        else:
            error_msg = data.get('error', data.get('message', 'Error desconocido'))
            logger.warning(f"✗ Ticket rechazado: {error_msg}")
            return {
                'valid': False,
                'message': error_msg,
                'data': data
            }

    except requests.exceptions.Timeout:
        logger.error("✗ Timeout al conectar con la API")
        return {
            'valid': False,
            'message': 'Timeout al validar ticket',
            'data': None
        }
    except requests.exceptions.ConnectionError:
        logger.error("✗ No se pudo conectar con la API")
        return {
            'valid': False,
            'message': 'No se pudo conectar con el servidor',
            'data': None
        }
    except Exception as e:
        logger.error(f"✗ Error validando ticket: {e}")
        return {
            'valid': False,
            'message': str(e),
            'data': None
        }

def validate_rfid_card(rfid_uid):
    """
    Valida una tarjeta RFID contra la API antes de abrir la barrera.

    Args:
        rfid_uid: UID de la tarjeta RFID

    Returns:
        dict: {'valid': bool, 'message': str, 'data': dict|None}
    """
    try:
        url = f"{API_BASE_URL}{API_RFID_EXIT_ENDPOINT}"
        payload = {'rfid_uid': rfid_uid}

        logger.info(f"Validando tarjeta RFID via API: {rfid_uid}")
        logger.info(f"  URL: {url}")

        response = requests.post(
            url,
            json=payload,
            headers={'Content-Type': 'application/json'},
            timeout=10
        )

        data = response.json()

        if response.status_code == 200:
            logger.info(f"✓ Tarjeta válida: {rfid_uid}")
            return {
                'valid': True,
                'message': data.get('message', 'Tarjeta válida'),
                'data': data
            }
        else:
            error_msg = data.get('error', data.get('message', 'Error desconocido'))
            logger.warning(f"✗ Tarjeta rechazada: {error_msg}")
            return {
                'valid': False,
                'message': error_msg,
                'data': data
            }

    except requests.exceptions.Timeout:
        logger.error("✗ Timeout al conectar con la API")
        return {
            'valid': False,
            'message': 'Timeout al validar tarjeta',
            'data': None
        }
    except requests.exceptions.ConnectionError:
        logger.error("✗ No se pudo conectar con la API")
        return {
            'valid': False,
            'message': 'No se pudo conectar con el servidor',
            'data': None
        }
    except Exception as e:
        logger.error(f"✗ Error validando tarjeta: {e}")
        return {
            'valid': False,
            'message': str(e),
            'data': None
        }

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
        logger.error("ERROR: No hay conexion a Redis")
        return False

    try:
        command_data = {
            'command': 'OPEN',
            'relay': RELAY,
            'device_id': DEVICE_ID,
            'card_uid': card_uid,
            'timestamp': datetime.now().isoformat()
        }

        logger.info(f"Enviando comando a Redis canal 'barrier:command'")
        logger.info(f"  Device ID: {DEVICE_ID}")
        logger.info(f"  Relay: {RELAY}")
        logger.info(f"  Card UID: {card_uid}")
        logger.info(f"  Comando JSON: {json.dumps(command_data, indent=2)}")

        # Publicar comando en canal barrier:command
        result = r.publish('barrier:command', json.dumps(command_data))

        logger.info(f"Comando publicado. Suscriptores que recibieron: {result}")

        # También registrar evento
        event_data = {
            'device_id': DEVICE_ID,
            'event_type': 'rfid_read',
            'card_uid': card_uid,
            'timestamp': datetime.now().isoformat()
        }
        r.publish('hardware:events', json.dumps(event_data))

        logger.info(f"Evento publicado en canal 'hardware:events'")

        return True

    except Exception as e:
        logger.error(f"ERROR enviando comando: {e}")
        import traceback
        logger.error(traceback.format_exc())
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
            # Validar longitud mínima
            if len(card_buffer) < 4:
                logger.warning(f"⚠ Lectura inválida (muy corta): {card_buffer}")
                card_buffer = ""
                return

            # Detectar tipo de código (QR de ticket o RFID)
            code_info = detect_code_type(card_buffer)
            logger.info(f"\n{'='*50}")
            logger.info(f"Código leído: {card_buffer}")
            logger.info(f"Tipo detectado: {code_info['type'].upper()}")
            logger.info(f"{'='*50}")

            if code_info['type'] == 'qr':
                # Es un ticket QR - VALIDAR contra API antes de abrir
                logger.info(f"🎫 Ticket QR detectado: {code_info['value']}")
                validation = validate_qr_ticket(code_info['value'])

                if validation['valid']:
                    logger.info(f"✓ Ticket PAGADO - Abriendo barrera")
                    # La API ya envió el comando a Redis, no necesitamos enviarlo de nuevo
                    # send_barrier_command(card_buffer)
                else:
                    logger.warning(f"✗ BARRERA NO ABIERTA: {validation['message']}")
                    # NO abrir la barrera si el ticket no está pagado

            else:
                # Es una tarjeta RFID - validar via API
                logger.info(f"📇 Tarjeta RFID detectada: {code_info['value']}")
                validation = validate_rfid_card(code_info['value'])

                if validation['valid']:
                    logger.info(f"✓ Tarjeta válida - Barrera abierta via API")
                    # La API ya envió el comando a Redis
                else:
                    logger.warning(f"✗ BARRERA NO ABIERTA: {validation['message']}")

            logger.info(f"{'='*50}\n")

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
    print("\n")
    logger.info("=" * 60)
    logger.info("RFID READER - Sistema de control de salida de abonados")
    logger.info("=" * 60)
    logger.info(f"Device ID: {DEVICE_ID}")
    logger.info(f"Redis: {REDIS_HOST}:{REDIS_PORT}/DB{REDIS_DB}")
    logger.info(f"Rele: {RELAY}")
    logger.info("=" * 60)

    if not r:
        logger.error("ERROR: No se pudo conectar a Redis. Saliendo...")
        logger.error("Verifica que Redis este corriendo en {REDIS_HOST}:{REDIS_PORT}")
        return

    logger.info("Conexion a Redis OK")
    logger.info("")
    logger.info("Esperando lecturas de tarjetas RFID (SALIDA)...")
    logger.info("Presiona Ctrl+C para salir")
    logger.info("=" * 60)
    logger.info("")

    # Registrar callback para todas las teclas
    keyboard.hook(on_key_event)

    try:
        # Mantener el programa corriendo
        keyboard.wait()  # Espera infinita hasta Ctrl+C
    except KeyboardInterrupt:
        logger.info("\n\nPrograma detenido por usuario")
    except Exception as e:
        logger.error(f"ERROR: {e}")
        import traceback
        logger.error(traceback.format_exc())
    finally:
        keyboard.unhook_all()
        if r:
            logger.info("Desconectado de Redis")

if __name__ == "__main__":
    main()
