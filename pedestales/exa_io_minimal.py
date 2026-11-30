#!/usr/bin/env python
"""
EXA IO - MINIMAL VERSION

Versión ultra-simplificada para control de barrera:
- Solo envía comandos cuando se solicita vía Redis
- Verifica que Arduino esté vivo después de cada comando
- NO mantiene stream continuo (solo pregunta cuando necesita)

Uso:
    python exa_io_minimal.py
"""

import serial
import serial.tools.list_ports
import threading
import redis
import json
import os
import time
import ctypes
from datetime import datetime
from pathlib import Path
import logging
import logging.handlers
import sys
import signal


def _disable_quick_edit():
    """Deshabilita Quick Edit Mode en la ventana CMD para evitar congelamientos al hacer clic."""
    if sys.platform != 'win32':
        return
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_ulong(0)
        kernel32.GetConsoleMode(handle, ctypes.byref(mode))
        mode.value &= ~0x0040  # quitar ENABLE_QUICK_EDIT_MODE
        mode.value |= 0x0080   # ENABLE_EXTENDED_FLAGS (requerido)
        kernel32.SetConsoleMode(handle, mode)
    except Exception:
        pass

_disable_quick_edit()

# ==================================================
# LOGGING
# ==================================================

class _ConsoleFilter(logging.Filter):
    """
    Consola solo muestra:
    - WARNING y superior (errores, reconexiones, etc.)
    - INFO con extra={'console': True} (arranque + resumen por apertura)
    """
    def filter(self, record):
        if record.levelno >= logging.WARNING:
            return True
        return getattr(record, 'console', False)


def _setup_logging():
    log = logging.getLogger('exa_io')
    if log.handlers:
        return log
    log.setLevel(logging.DEBUG)

    log_dir = Path(__file__).parent / 'logs'
    log_dir.mkdir(exist_ok=True)

    fmt_file    = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    fmt_console = logging.Formatter('%(asctime)s - %(message)s', datefmt='%H:%M:%S')

    # Archivo: rotación diaria, 14 días, nivel INFO
    fh = logging.handlers.TimedRotatingFileHandler(
        log_dir / 'exa_io_minimal.log',
        when='midnight', interval=1, backupCount=14, encoding='utf-8'
    )
    fh.setLevel(logging.INFO)
    fh.setFormatter(fmt_file)

    # Consola: solo arranque + resumen aperturas + errores
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.addFilter(_ConsoleFilter())
    ch.setFormatter(fmt_console)

    log.addHandler(fh)
    log.addHandler(ch)
    return log


logger = _setup_logging()

# ==================================================
# CONFIGURACIÓN GLOBAL
# ==================================================

CONFIG_FILE = "exa_io_config.json"

ser = None
running = False
r = None
config = {}

# Lock para proteger acceso al puerto serial
serial_lock = threading.Lock()

# Referencias a threads para shutdown limpio
redis_command_thread = None
redis_system_thread = None

# Deduplicación de comandos: ticket_id → timestamp última apertura
_recent_tickets: dict = {}
TICKET_COOLDOWN = 30  # segundos entre aperturas del mismo ticket

# ==================================================
# CONFIG FILE
# ==================================================

def load_config():
    """Carga configuración desde exa_io_config.json"""
    config_path = Path(CONFIG_FILE)

    if not config_path.exists():
        logger.error(f"⚠ Archivo de configuración no encontrado: {CONFIG_FILE}")
        default_config = {
            "device_id": "PEDESTAL",
            "serial_port": "COM3",
            "serial_baudrate": 115200,
            "redis_host": "192.168.1.100",
            "redis_port": 6379,
            "redis_password": "CAMBIAR_CLAVE",
            "redis_db": 1,
            "autoconnect": True
        }
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(default_config, f, indent=2)
        logger.info(f"✓ Configuración creada en: {config_path.absolute()}")
        return default_config

    # utf-8-sig tolera el BOM que PowerShell (Set-Content) o Notepad pueden agregar.
    with open(config_path, 'r', encoding='utf-8-sig') as f:
        return json.load(f)

config = load_config()

# ==================================================
# FIRMWARE LEGACY (Rottec, 2026-11)
# ==================================================
# "firmware": "legacy" en exa_io_config.json = placa con el firmware viejo
# (IO/pedestal_salida.ino del Sistema-de-Parking): 9600 baud, manda "IN:x,x,x,x"
# cada ~500 ms, acepta R1/R2/R3 y "?" pero NO responde PING ni ACK.
# Sin esa clave el comportamiento es exactamente el original.
LEGACY = str(config.get('firmware', '')).lower() == 'legacy'
LEGACY_DEAD_S = 10          # sin ninguna linea en este tiempo = placa sin datos
_legacy_last_rx = 0.0       # time.time() de la ultima linea recibida
_legacy_last_in = None      # ultima linea IN: recibida
_legacy_thread = None

# ==================================================
# COMUNICACIÓN SERIAL MINIMALISTA
# ==================================================

def read_response(timeout_s=1.0):
    """
    Lee UNA línea del serial con timeout
    Retorna la línea o None si timeout
    """
    deadline = time.time() + timeout_s
    rx_buffer = bytearray()

    with serial_lock:
        if not ser or not ser.is_open:
            return None

        while time.time() < deadline:
            try:
                if ser.in_waiting > 0:
                    data = ser.read(ser.in_waiting)
                    rx_buffer.extend(data)

                    # Buscar línea completa
                    if b'\n' in rx_buffer:
                        raw, _, rest = rx_buffer.partition(b'\n')
                        line = raw.decode(errors="ignore").strip()
                        return line if line else None

            except Exception as e:
                logger.error(f"Error leyendo serial: {e}")
                return None

            time.sleep(0.01)  # 10ms entre checks

    return None

def send_and_wait(cmd, expected_prefix, timeout_s=1.0):
    """
    Envía comando y espera respuesta que empiece con expected_prefix
    Retorna (success: bool, response: str)
    """
    with serial_lock:
        if not ser or not ser.is_open:
            return False, "Puerto serial cerrado"

        try:
            # Limpiar buffer de entrada
            ser.reset_input_buffer()

            # Enviar comando
            ser.write((cmd + "\n").encode())
            ser.flush()

            logger.info(f"→ {cmd}")

        except Exception as e:
            logger.error(f"Error enviando comando: {e}")
            return False, str(e)

    # Esperar respuesta FUERA del lock (permitir que otros threads accedan)
    response = read_response(timeout_s=timeout_s)

    if response:
        logger.info(f"← {response}")
        if response.startswith(expected_prefix):
            return True, response
        else:
            return False, f"Respuesta inesperada: {response}"
    else:
        return False, "Timeout - Arduino no respondió"

def verify_alive(timeout_s=1.0):
    """
    Verifica que Arduino esté vivo enviando PING
    Retorna True si responde OK
    """
    success, response = send_and_wait("PING", "OK", timeout_s=timeout_s)
    return success

def legacy_open_serial():
    """(legacy) Abre el puerto sin resetear la placa y espera hasta 3 s una linea (READY o IN:)."""
    global ser, _legacy_last_rx, _legacy_last_in
    port = config.get('serial_port', '')
    baudrate = config.get('serial_baudrate', 9600)
    with serial_lock:
        if ser:
            try:
                ser.close()
            except Exception:
                pass
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = baudrate
        ser.timeout = 0.1
        ser.dtr = False
        ser.open()
    buf = bytearray()
    deadline = time.time() + 3.0
    while time.time() < deadline:
        with serial_lock:
            data = ser.read(ser.in_waiting or 1)
        buf.extend(data)
        for raw in buf.split(b'\n')[:-1]:
            line = raw.decode(errors='ignore').strip()
            if line.startswith('IN:') or 'READY' in line:
                _legacy_last_rx = time.time()
                if line.startswith('IN:'):
                    _legacy_last_in = line
                return line
    return None


def legacy_reader():
    """(legacy) Consume el stream IN: de la placa, registra cambios y reconecta si deja de llegar."""
    global _legacy_last_rx, _legacy_last_in
    buf = bytearray()
    silent = False
    while running:
        try:
            with serial_lock:
                if ser and ser.is_open and ser.in_waiting:
                    buf.extend(ser.read(ser.in_waiting))
            while b'\n' in buf:
                raw, _, rest = buf.partition(b'\n')
                buf = bytearray(rest)
                line = raw.decode(errors='ignore').strip()
                if not line:
                    continue
                _legacy_last_rx = time.time()
                if line.startswith('IN:'):
                    if line != _legacy_last_in:
                        logger.info(f"← entradas {line} (antes {_legacy_last_in})")
                        _legacy_last_in = line
                    else:
                        logger.debug(f"← {line}")
                else:
                    logger.info(f"← {line}")
            if silent and time.time() - _legacy_last_rx < LEGACY_DEAD_S:
                logger.info("✓ Placa legacy vuelve a enviar datos")
                silent = False
            if time.time() - _legacy_last_rx > LEGACY_DEAD_S:
                if not silent:
                    logger.warning(f"⚠ Placa legacy sin datos hace {LEGACY_DEAD_S}s: reabriendo puerto")
                    silent = True
                buf = bytearray()
                try:
                    line = legacy_open_serial()
                    if line:
                        logger.info(f"✓ Placa legacy reconectada: {line}")
                        silent = False
                except Exception as e:
                    logger.debug(f"reapertura legacy fallo: {e}")
                    time.sleep(5)
        except Exception as e:
            logger.error(f"Error leyendo serial (legacy): {e}")
            time.sleep(2)
        time.sleep(0.05)


def activate_relay_safe(relay="R1"):
    """
    Activa relé de forma segura:
    1. Envía comando R1/R2/R3
    2. Espera ACK
    3. Espera que relé pulse (600ms)
    4. Verifica que Arduino sigue vivo (PING → OK)

    Retorna (success: bool, message: str)
    """
    if LEGACY:
        # Firmware viejo: no devuelve ACK. Se da por enviado si el write no falla.
        logger.info(f"\n🔔 ACTIVANDO RELÉ {relay} (firmware legacy, sin ACK)")
        if time.time() - _legacy_last_rx > LEGACY_DEAD_S:
            logger.warning(f"⚠ Placa legacy sin datos hace {LEGACY_DEAD_S}s; se envía igual")
        with serial_lock:
            if not ser or not ser.is_open:
                return False, "Puerto serial cerrado"
            try:
                ser.write((relay + "\n").encode())
                ser.flush()
            except Exception as e:
                return False, f"Error escribiendo serial: {e}"
        logger.info(f"→ {relay} enviado")
        return True, f"Relé {relay} enviado (legacy)"

    # FASE 1: Enviar comando + esperar ACK
    logger.info(f"\n🔔 ACTIVANDO RELÉ {relay}")
    logger.info("FASE 1: Enviando comando...")

    success, response = send_and_wait(relay, f"ACK:{relay}", timeout_s=1.0)
    if not success:
        logger.error(f"❌ FASE 1 FALLÓ: {response}")
        return False, f"Arduino no confirmó comando: {response}"

    logger.info(f"✓ FASE 1 OK: {response}")

    # FASE 2: Esperar que relé pulse (500ms pulso + 100ms margen)
    logger.info("FASE 2: Esperando pulso de relé...")
    time.sleep(0.6)

    # FASE 3: Verificar que Arduino sigue vivo
    logger.info("FASE 3: Verificando que Arduino sobrevivió...")

    if verify_alive(timeout_s=1.0):
        logger.info("✓ FASE 3 OK: Arduino respondió PING")
        logger.info(f"✅ RELÉ {relay} ACTIVADO EXITOSAMENTE\n")
        return True, f"Relé {relay} activado y Arduino OK"
    else:
        logger.error("❌ FASE 3 FALLÓ: Arduino no responde (posible brownout/reset)")
        logger.warning("🔄 Intentando reconectar...")

        # Intentar reconectar
        if attempt_reconnect():
            logger.info("✓ Reconexión exitosa - Arduino recuperado")
            return True, f"Relé {relay} activado (Arduino se reseteo pero se recuperó)"
        else:
            logger.error("❌ Reconexión falló - Arduino MUERTO")
            return False, "Arduino no responde después de comando (revisar alimentación)"

# ==================================================
# REDIS COMMAND LISTENER
# ==================================================

def publish_barrier_status(relay, status, source="command", error=None):
    """
    Publica el estado de la barrera en Redis
    """
    if not r:
        return

    try:
        device_id = config.get('device_id', 'PEDESTAL')

        barrier_data = {
            'device_id': device_id,
            'relay': relay,
            'status': status,
            'source': source,
            'timestamp': datetime.now().isoformat(),
            'error': error,
        }

        r.publish('barrier:status', json.dumps(barrier_data))
        r.set(f"barrier:state:{device_id}", json.dumps(barrier_data))

        logger.info(f"  📡 Publicado: {relay} → {status}")
        if error:
            logger.info(f"     ⚠ Error: {error}")

    except Exception as e:
        logger.error(f"Error publicando estado: {e}")

def redis_command_listener():
    """
    Thread que escucha comandos de Redis para controlar la barrera
    """
    global running, r

    if not r:
        logger.error("⚠ Redis no conectado")
        return

    try:
        pubsub = r.pubsub()
        pubsub.subscribe('barrier:command')

        logger.info("✓ Escuchando comandos en 'barrier:command'")

        for message in pubsub.listen():
            if not running:
                break

            if message['type'] == 'message':
                try:
                    data = json.loads(message['data'])
                    target_device_id = data.get('device_id')
                    command = data.get('command')
                    relay = data.get('relay', 'R1')

                    # Verificar que el comando es para este dispositivo
                    my_device_id = config.get('device_id', 'PEDESTAL')
                    if target_device_id and target_device_id != my_device_id:
                        continue

                    if command == 'OPEN':
                        # Extraer información del comando
                        requested_by  = data.get('requested_by', 'sistema')
                        reason        = data.get('reason', 'desconocido')
                        ticket_number = data.get('ticket_number', '')
                        plate_ocr     = data.get('license_plate_ocr', '')
                        plate_ticket  = data.get('license_plate_ticket', '')

                        # Deduplicación: ignorar si el mismo ticket ya se procesó recientemente
                        if ticket_number:
                            now = time.time()
                            last_open = _recent_tickets.get(ticket_number, 0)
                            elapsed = now - last_open
                            if elapsed < TICKET_COOLDOWN:
                                logger.info(
                                    f"⏭ Ignorando duplicado: ticket {ticket_number} "
                                    f"ya abierto hace {elapsed:.1f}s (cooldown={TICKET_COOLDOWN}s)"
                                )
                                continue
                            _recent_tickets[ticket_number] = now

                        # Log detallado en archivo
                        logger.info(f"{'='*60}")
                        logger.info(f"📥 OPEN ({relay}) | razón: {reason} | por: {requested_by}")
                        if ticket_number:
                            logger.info(f"   Ticket: {ticket_number}")
                        if plate_ticket:
                            logger.info(f"   Patente (ticket): {plate_ticket}")
                        if plate_ocr and plate_ocr != plate_ticket:
                            logger.info(f"   Patente (OCR):    {plate_ocr}")
                        logger.info(f"{'='*60}")

                        # Publicar OPENING
                        publish_barrier_status(relay, 'OPENING', source='command')

                        # Activar relé de forma segura
                        success, msg = activate_relay_safe(relay)

                        if success:
                            publish_barrier_status(relay, 'OPEN', source='command')
                            # Resumen en consola: una línea con toda la info relevante
                            if reason == 'auto_exit_ocr':
                                summary = f"SALIDA OCR | {ticket_number} | {plate_ticket or plate_ocr} | OK"
                            elif reason == 'salida_ticket_qr':
                                summary = f"SALIDA QR  | {ticket_number} | OK"
                            elif reason == 'apertura_manual_forzada':
                                summary = f"MANUAL     | {requested_by} | OK"
                            else:
                                summary = f"SALIDA     | {reason} | {ticket_number or requested_by} | OK"
                            logger.info(f"✅ {summary}")
                        else:
                            publish_barrier_status(relay, 'ERROR', source='command', error=msg)
                            logger.error(f"❌ FALLO RELÉ: {msg}")

                except json.JSONDecodeError:
                    logger.warning(f"⚠ Error decodificando comando: {message['data']}")
                except Exception as e:
                    logger.error(f"⚠ Error procesando comando: {e}")

    except Exception as e:
        logger.error(f"Error en listener de comandos: {e}")
    finally:
        try:
            pubsub.unsubscribe()
            pubsub.close()
        except:
            pass

def redis_system_listener():
    """
    Thread que escucha comandos de sistema (restart, etc.)
    """
    global running, r

    if not r:
        logger.error("⚠ Redis no conectado, no se puede escuchar comandos de sistema")
        return

    try:
        pubsub = r.pubsub()
        pubsub.subscribe('system:command')

        logger.info("✓ Escuchando comandos de sistema en 'system:command'")

        for message in pubsub.listen():
            if not running:
                break

            if message['type'] == 'message':
                try:
                    data = json.loads(message['data'])
                    target_device_id = data.get('device_id')
                    command = data.get('command')

                    # Verificar que el comando es para este dispositivo
                    my_device_id = config.get('device_id', 'PEDESTAL')
                    if target_device_id and target_device_id != my_device_id:
                        continue

                    if command == 'RESTART':
                        logger.info(f"\n🔄 Comando de reinicio recibido para {my_device_id}")
                        logger.info("   Cerrando script para reinicio...")

                        # Publicar confirmación
                        if r:
                            try:
                                restart_ack = {
                                    'device_id': my_device_id,
                                    'status': 'restarting',
                                    'timestamp': datetime.now().isoformat()
                                }
                                r.publish('system:events', json.dumps(restart_ack))
                            except:
                                pass

                        # Cerrar conexiones y terminar
                        disconnect()

                        # Salir con código 123 (código especial para reinicio)
                        os._exit(123)

                except json.JSONDecodeError:
                    logger.warning(f"⚠ Error decodificando comando de sistema: {message['data']}")
                except Exception as e:
                    logger.error(f"⚠ Error procesando comando de sistema: {e}")

    except Exception as e:
        logger.error(f"Error en listener de comandos de sistema: {e}")
    finally:
        try:
            pubsub.unsubscribe()
            pubsub.close()
        except:
            pass

# ==================================================
# RECONEXIÓN
# ==================================================

def attempt_reconnect():
    """
    Intenta reconectar el puerto serial
    Retorna True si se reconectó exitosamente
    """
    global ser

    logger.warning("🔄 Intentando reconectar...")

    for attempt in range(1, 4):
        logger.info(f"   Intento {attempt}/3")

        try:
            # Cerrar puerto
            with serial_lock:
                if ser:
                    try:
                        if ser.is_open:
                            ser.close()
                    except:
                        pass
                    ser = None

            time.sleep(2)

            # Reabrir puerto
            port = config.get('serial_port', '')
            baudrate = config.get('serial_baudrate', 115200)

            if not port:
                logger.error("❌ No hay puerto configurado")
                return False

            with serial_lock:
                ser = serial.Serial()
                ser.port = port
                ser.baudrate = baudrate
                ser.timeout = 0.1
                ser.dtr = False
                ser.open()

            time.sleep(1)  # Esperar que Arduino esté listo

            # Limpiar buffer y verificar vida
            with serial_lock:
                if ser and ser.is_open:
                    ser.reset_input_buffer()

            # Esperar READY (opcional)
            response = read_response(timeout_s=2.0)
            if response and "READY" in response:
                logger.info(f"   ← {response}")

            # Verificar con PING
            if verify_alive(timeout_s=1.0):
                logger.info(f"✓ Reconectado exitosamente: {port}")
                return True
            else:
                logger.warning(f"   Intento {attempt} falló: Arduino no responde")

        except Exception as e:
            logger.error(f"   Intento {attempt} falló: {e}")

        if attempt < 3:
            time.sleep(1)

    logger.error("❌ Reconexión falló")
    return False

# ==================================================
# CONECTAR / DESCONECTAR
# ==================================================

def connect():
    global ser, running, r, config, redis_command_thread, _legacy_thread

    port = config.get('serial_port', '')
    device_id = config.get('device_id', 'PEDESTAL')

    if not port:
        logger.error("❌ No hay puerto serial configurado en exa_io_config.json")
        return False

    try:
        if LEGACY:
            line = legacy_open_serial()
            logger.info(f"✓ Serial conectado: {port} @ {config.get('serial_baudrate', 9600)} baud (firmware legacy)")
            if line:
                logger.info(f"✓ Placa detectada (legacy): {line}", extra={'console': True})
            else:
                logger.warning("⚠ Placa legacy: sin datos en 3 s (se sigue; el lector reintenta)")
        else:
            # Conectar serial (dtr=False evita que Arduino resetee al abrir puerto)
            baudrate = config.get('serial_baudrate', 115200)
            with serial_lock:
                ser = serial.Serial()
                ser.port = port
                ser.baudrate = baudrate
                ser.timeout = 0.1
                ser.dtr = False
                ser.open()

            logger.info(f"✓ Serial conectado: {port} @ {baudrate} baud")

            # Esperar que Arduino resetee
            time.sleep(1)

            # Esperar READY (opcional)
            response = read_response(timeout_s=2.0)
            if response:
                logger.info(f"← {response}")

            # Verificar con PING
            if not verify_alive(timeout_s=1.0):
                logger.warning("⚠ Arduino no respondió a PING inicial")

        # Conectar Redis
        r = redis.Redis(
            host=config.get('redis_host', 'localhost'),
            port=config.get('redis_port', 6379),
            db=config.get('redis_db', 1),
            password=config.get('redis_password') if config.get('redis_password') else None,
            decode_responses=True
        )
        r.ping()

        logger.info(f"✓ Redis conectado: {config.get('redis_host')}:{config.get('redis_port')}/DB{config.get('redis_db')}", extra={'console': True})
        logger.info(f"✓ Device ID: {device_id}", extra={'console': True})

    except serial.SerialException as e:
        logger.error(f"❌ Error Serial: {e}")
        return False
    except redis.exceptions.ConnectionError as e:
        logger.error(f"❌ Error Redis: {e}")
        return False
    except Exception as e:
        logger.error(f"❌ Error: {e}")
        return False

    # Iniciar listeners de Redis
    running = True
    redis_command_thread = threading.Thread(target=redis_command_listener, daemon=True)
    redis_command_thread.start()

    redis_system_thread = threading.Thread(target=redis_system_listener, daemon=True)
    redis_system_thread.start()

    if LEGACY:
        _legacy_thread = threading.Thread(target=legacy_reader, daemon=True)
        _legacy_thread.start()

    logger.info("✅ SISTEMA INICIADO — esperando comandos de barrera", extra={'console': True})

    return True

def disconnect():
    global running, ser, r, redis_command_thread, redis_system_thread

    logger.info("🔄 Iniciando shutdown...")

    running = False

    # Esperar threads
    threads_to_join = [
        ('redis_command', redis_command_thread),
        ('redis_system', redis_system_thread)
    ]

    for thread_name, thread in threads_to_join:
        if thread and thread.is_alive():
            logger.info(f"  Esperando thread {thread_name}...")
            thread.join(timeout=2.0)
            if thread.is_alive():
                logger.warning(f"  ⚠ Thread {thread_name} no terminó en 2s")
            else:
                logger.info(f"  ✓ Thread {thread_name} terminado")

    # Cerrar serial
    with serial_lock:
        if ser:
            try:
                ser.close()
                logger.info("  ✓ Puerto serial cerrado")
            except Exception as e:
                logger.error(f"Error cerrando puerto: {e}")
            ser = None

    r = None

    logger.info("✓ Shutdown completado")

# ==================================================
# SIGNAL HANDLERS
# ==================================================

def signal_handler(sig, frame):
    logger.info(f"\n⚠ Señal {sig} detectada. Cerrando...")
    if running:
        disconnect()
    logger.info("✓ Script finalizado")
    sys.exit(0)

signal.signal(signal.SIGINT, signal_handler)   # Ctrl+C
signal.signal(signal.SIGTERM, signal_handler)  # Kill

# ==================================================
# INICIO
# ==================================================

if __name__ == "__main__":
    logger.info(f"EXA IO - MINIMAL VERSION | Device: {config.get('device_id', 'N/A')} | Puerto: {config.get('serial_port')} | Redis: {config.get('redis_host')}:{config.get('redis_port')}/DB{config.get('redis_db')}", extra={'console': True})

    # Autoconectar
    if config.get("autoconnect"):
        if connect():
            # Mantener script corriendo
            try:
                while True:
                    time.sleep(1)
            except (KeyboardInterrupt, SystemExit):
                pass
        else:
            logger.error("❌ No se pudo conectar. Revisa la configuración.")
            sys.exit(1)
    else:
        logger.warning("⚠ Autoconnect deshabilitado en config")
        sys.exit(1)
