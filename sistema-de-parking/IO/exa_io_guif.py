#!/usr/bin/env python
"""
EXA IO - Arduino + Redis + Django Integration
Controlador de I/O con comunicación a Django vía Redis

Uso:
    python exa_io_guif.py           # Modo GUI
    python exa_io_guif.py --no-gui  # Modo headless (solo Redis)
"""

import serial
import serial.tools.list_ports
import threading
import redis
import json
import os
import time
from datetime import datetime
from pathlib import Path
import logging
import sys
import argparse

# Tkinter es opcional (solo para modo GUI)
GUI_MODE = '--no-gui' not in sys.argv and '--headless' not in sys.argv

if GUI_MODE:
    try:
        import tkinter as tk
        from tkinter import ttk, messagebox
    except ImportError:
        print("⚠ Tkinter no disponible, corriendo en modo headless")
        GUI_MODE = False

# ==================================================
# LOGGING
# ==================================================

# Configurar logging con soporte UTF-8 para emojis
import sys
import io

# Configurar stdout con UTF-8 para Windows
if sys.stdout.encoding != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')

# Crear handlers con encoding UTF-8
file_handler = logging.FileHandler('exa_io_debug.log', encoding='utf-8')
file_handler.setLevel(logging.INFO)

stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setLevel(logging.INFO)

# Configurar formato
formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
file_handler.setFormatter(formatter)
stream_handler.setFormatter(formatter)

# Configurar logger
logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.addHandler(file_handler)
logger.addHandler(stream_handler)

# ==================================================
# CONFIGURACIÓN GLOBAL
# ==================================================

CONFIG_FILE = "exa_io_config.json"

ser = None
running = False
r = None
last_inputs = ""  # Para detectar cambios en las entradas
config = {}
barrier_state = "UNKNOWN"  # Estado actual de la barrera
last_barrier_state = "UNKNOWN"  # Para detectar cambios
barrier_command_pending = None  # Comando pendiente (OPEN/CLOSE)
barrier_command_time = None  # Timestamp del último comando
last_serial_write_time = None  # Último comando enviado con éxito
serial_write_errors = 0  # Contador de errores de escritura
last_serial_health_check = None  # Última verificación de salud

# ==================================================
# UI HELPERS (solo actualizan si GUI_MODE está activo)
# ==================================================

def update_ui_label(label_name, **kwargs):
    """Actualiza un label de la UI solo si está en modo GUI"""
    if not GUI_MODE:
        return
    try:
        label = globals().get(label_name)
        if label:
            label.config(**kwargs)
    except:
        pass

def update_ui_safe(callback):
    """Ejecuta un callback de UI solo si está en modo GUI"""
    if not GUI_MODE:
        return
    try:
        callback()
    except:
        pass

# ==================================================
# CONFIG FILE
# ==================================================

def load_config():
    """Carga configuración desde exa_io_config.json"""
    config_path = Path(CONFIG_FILE)

    if not config_path.exists():
        print(f"⚠ Archivo de configuración no encontrado: {CONFIG_FILE}")
        print(f"  Creando configuración por defecto...")

        default_config = {
            "device_id": "PEDESTAL_IO",
            "serial_port": "COM3",
            "serial_baudrate": 9600,
            "redis_host": "192.168.1.100",
            "redis_port": 6379,
            "redis_password": "CAMBIAR_CLAVE",
            "redis_db": 1,
            "relay_count": 3,
            "autoconnect": False
        }

        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(default_config, f, indent=2)

        print(f"✓ Configuración creada en: {config_path.absolute()}")
        return default_config

    with open(config_path, 'r', encoding='utf-8') as f:
        return json.load(f)

def save_config(cfg):
    """Guarda configuración en exa_io_config.json"""
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)

config = load_config()

# ==================================================
# HEARTBEAT & EVENTOS
# ==================================================

def send_heartbeat(action='heartbeat'):
    """
    Envía heartbeat al servidor Django vía Redis
    Similar al sistema de printer.py

    Args:
        action: 'started', 'stopped', 'heartbeat'
    """
    if not r:
        return

    try:
        device_id = config.get('device_id', 'PEDESTAL_IO')

        heartbeat_data = {
            'device_id': device_id,
            'action': action,
            'status': 'running' if action != 'stopped' else 'stopped',
            'timestamp': datetime.now().isoformat(),
            'device_type': 'io_controller',  # Identificar tipo de dispositivo
            'device_data': {
                'device_id': device_id,
                'serial_port': config.get('serial_port', ''),
                'inputs': last_inputs,
                'relay_count': config.get('relay_count', 3),
                'redis_host': config.get('redis_host', ''),
                'redis_port': config.get('redis_port', 6379)
            }
        }

        r.publish('hardware:heartbeat', json.dumps(heartbeat_data))

        # Guardar heartbeat en Redis para consultas de estado
        heartbeat_key = f'hardware:heartbeat:{device_id}'
        r.setex(heartbeat_key, 10, json.dumps(heartbeat_data))  # Expira en 10 segundos

        # Actualizar UI
        if action == 'heartbeat':
            update_ui_label('lbl_heartbeat', text=f"♥ {datetime.now().strftime('%H:%M:%S')}")

    except Exception as e:
        print(f"Error enviando heartbeat: {e}")

def publish_input_change(inputs):
    """
    Publica cambio en las entradas al canal de eventos
    """
    if not r:
        return

    try:
        device_id = config.get('device_id', 'PEDESTAL_IO')

        event_data = {
            'device_id': device_id,
            'event_type': 'input_change',
            'timestamp': datetime.now().isoformat(),
            'data': {
                'inputs': inputs,
                'raw': inputs
            }
        }

        # Publicar en canal general de eventos de hardware
        r.publish('hardware:events', json.dumps(event_data))

        # También actualizar la key para lectura directa
        r.set(f"exa:inputs:{device_id}", inputs)

    except Exception as e:
        print(f"Error publicando cambio de entrada: {e}")

def get_barrier_state_from_inputs(inputs):
    """
    Determina el estado de la barrera según el primer carácter de las entradas

    Args:
        inputs: String como "IN:0,0,0,0" o "IN:1,0,0,0"

    Returns:
        'OPEN', 'CLOSED', o 'UNKNOWN'
    """
    if not inputs or not inputs.startswith("IN:"):
        return "UNKNOWN"

    try:
        # Extraer el primer valor después de "IN:"
        first_char = inputs[3]  # IN:X -> posición 3

        if first_char == '0':
            return "OPEN"
        elif first_char == '1':
            return "CLOSED"
        else:
            return "UNKNOWN"
    except (IndexError, ValueError):
        return "UNKNOWN"

def publish_barrier_status(relay, status, source="manual"):
    """
    Publica el estado de la barrera en Redis

    Args:
        relay: 'R1', 'R2', 'R3'
        status: 'OPEN', 'CLOSED', 'OPENING', 'CLOSING', 'UNKNOWN'
        source: 'manual', 'sensor', 'command'
    """
    if not r:
        return

    try:
        device_id = config.get('device_id', 'PEDESTAL_IO')

        barrier_data = {
            'device_id': device_id,
            'relay': relay,
            'status': status,
            'source': source,
            'timestamp': datetime.now().isoformat()
        }

        # Publicar en canal de estado de barrera
        r.publish('barrier:status', json.dumps(barrier_data))

        # También guardar en Redis como key para lectura directa
        r.set(f"barrier:state:{device_id}", json.dumps(barrier_data))

        print(f"  📡 Publicado: Barrera {relay} → {status} ({source})")

    except Exception as e:
        print(f"Error publicando estado de barrera: {e}")

def redis_command_listener():
    """
    Thread que escucha comandos de Redis para controlar la barrera
    """
    global running, r

    if not r:
        print("⚠ Redis no conectado, no se puede escuchar comandos")
        return

    try:
        pubsub = r.pubsub()
        pubsub.subscribe('barrier:command')

        print("✓ Escuchando comandos en canal 'barrier:command'")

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
                    my_device_id = config.get('device_id', 'PEDESTAL_IO')
                    if target_device_id and target_device_id != my_device_id:
                        logger.debug(f"⚠ Comando ignorado (destinado a '{target_device_id}', este es '{my_device_id}')")
                        continue

                    if command == 'OPEN':
                        print(f"\n🔔 Comando recibido para {my_device_id}: Abrir barrera ({relay})")
                        send_cmd(relay)

                except json.JSONDecodeError:
                    print(f"⚠ Error decodificando comando: {message['data']}")
                except Exception as e:
                    print(f"⚠ Error procesando comando: {e}")

    except Exception as e:
        print(f"Error en listener de comandos: {e}")
    finally:
        try:
            pubsub.close()
        except:
            pass

def redis_system_listener():
    """
    Thread que escucha comandos de sistema (restart, etc.)
    """
    global running, r

    if not r:
        print("⚠ Redis no conectado, no se puede escuchar comandos de sistema")
        return

    try:
        pubsub = r.pubsub()
        pubsub.subscribe('system:command')

        print("✓ Escuchando comandos de sistema en canal 'system:command'")

        for message in pubsub.listen():
            if not running:
                break

            if message['type'] == 'message':
                try:
                    data = json.loads(message['data'])
                    target_device_id = data.get('device_id')
                    command = data.get('command')

                    # Verificar que el comando es para este dispositivo
                    my_device_id = config.get('device_id', 'PEDESTAL_IO')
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
            pubsub.close()
        except:
            pass

# ==================================================
# SALUD DEL PUERTO SERIAL
# ==================================================

def check_serial_health():
    """
    Verifica la salud del puerto serial
    Retorna True si está OK, False si hay problemas
    """
    global ser, last_serial_health_check

    if not ser:
        return False

    try:
        # Verificar que esté abierto
        if not ser.is_open:
            logger.warning("⚠ Puerto serial cerrado durante health check")
            return False

        # Verificar in_waiting (no debería lanzar error si está OK)
        _ = ser.in_waiting

        # Verificar out_waiting
        _ = ser.out_waiting

        last_serial_health_check = datetime.now()
        return True

    except Exception as e:
        logger.error(f"❌ Health check falló: {e}")
        return False

# ==================================================
# SERIAL READER
# ==================================================

def serial_reader():
    global running, last_inputs, barrier_state, last_barrier_state, barrier_command_pending, barrier_command_time
    global serial_write_errors
    heartbeat_counter = 0
    last_heartbeat_time = time.time()
    last_health_check_time = time.time()
    consecutive_read_errors = 0
    last_data_received_time = time.time()  # Track when we last got data
    no_data_warning_logged = False  # Prevent spam
    first_input_received = False  # Flag para detectar primera lectura de entradas

    logger.info("✓ Thread serial_reader iniciado")

    while running:
        try:
            current_time = time.time()

            # Enviar heartbeat cada 5 segundos (basado en tiempo real, no en iteraciones)
            if current_time - last_heartbeat_time >= 5:
                send_heartbeat()
                last_heartbeat_time = current_time

            # Health check cada 30 segundos
            if current_time - last_health_check_time >= 30:
                if not check_serial_health():
                    logger.error("❌ Health check falló. Puerto serial en mal estado.")
                    # Aquí podrías intentar reconectar
                else:
                    logger.info(f"✓ Health check OK | Errores escritura: {serial_write_errors}")
                last_health_check_time = current_time

            # Verificar estado del serial antes de leer
            if not ser or not ser.is_open:
                logger.error("❌ Puerto serial cerrado en serial_reader")
                time.sleep(1)
                continue

            # VERIFICAR TIMEOUT DE COMANDO (fuera del bloque de lectura para que siempre se ejecute)
            if barrier_command_pending and barrier_command_time:
                elapsed = (datetime.now() - barrier_command_time).total_seconds()
                if elapsed > 15:
                    logger.warning(f"⚠ TIMEOUT: Barrera no alcanzó estado {barrier_command_pending} en 15s")
                    logger.warning(f"   Estado actual: {barrier_state}")
                    logger.warning(f"   Última lectura: {last_inputs if last_inputs else 'Sin datos'}")
                    time_since_data = current_time - last_data_received_time
                    logger.warning(f"   Tiempo sin datos del Arduino: {time_since_data:.1f}s")
                    barrier_command_pending = None
                    barrier_command_time = None

            # DETECTAR SI EL ARDUINO DEJÓ DE ENVIAR DATOS
            time_since_data = current_time - last_data_received_time
            if time_since_data > 5 and not no_data_warning_logged:
                logger.error(f"❌ Arduino no envía datos hace {time_since_data:.1f}s")
                logger.error(f"   in_waiting: {ser.in_waiting}")
                logger.error(f"   is_open: {ser.is_open}")
                logger.error(f"   Última lectura: {last_inputs if last_inputs else 'Sin datos'}")

                # Intentar "despertar" al Arduino enviando un comando de consulta
                try:
                    logger.warning("⚠ Intentando despertar Arduino con comando de consulta...")
                    ser.write(b"?\n")  # Comando de consulta
                    ser.flush()
                    time.sleep(0.1)
                    # Si esto no funciona, intentar resetear buffers
                    if not ser.in_waiting:
                        logger.warning("⚠ Sin respuesta, reseteando buffers...")
                        ser.reset_input_buffer()
                        ser.reset_output_buffer()
                except Exception as e:
                    logger.error(f"❌ Error intentando despertar Arduino: {e}")

                no_data_warning_logged = True

            # Leer TODOS los datos disponibles del Arduino (vaciar buffer completo)
            # Esto previene acumulación de datos viejos que causan desincronización
            lines_read = 0
            while ser.in_waiting:
                line = ser.readline().decode(errors="ignore").strip()
                lines_read += 1

                if not line:
                    continue

                consecutive_read_errors = 0  # Reset contador si lectura exitosa
                last_data_received_time = current_time  # Actualizar timestamp
                no_data_warning_logged = False  # Reset warning flag

                if line.startswith("IN:"):
                    # Actualizar UI (solo con la última lectura)
                    update_ui_label('lbl_inputs', text=line)

                    # Si es la primera lectura de entradas, publicar evento de reinicio completado
                    if not first_input_received:
                        first_input_received = True
                        logger.info("✓ Primera lectura de entradas - dispositivo reiniciado completamente")

                        # Publicar evento de reinicio completado
                        if r:
                            try:
                                device_id = config.get('device_id', 'PEDESTAL_IO')
                                restart_complete_event = {
                                    'event': 'device_restarted',
                                    'device_id': device_id,
                                    'timestamp': datetime.now().isoformat(),
                                    'inputs': line,
                                    'message': 'Dispositivo reiniciado y listo'
                                }
                                r.publish('hardware:events', json.dumps(restart_complete_event))
                                logger.info(f"  📡 Evento de reinicio completado publicado: {device_id}")
                            except Exception as e:
                                logger.error(f"Error publicando evento de reinicio: {e}")

                    # Detectar estado de la barrera basado en finales de carrera
                    current_state = get_barrier_state_from_inputs(line)

                    # Si el estado cambió, publicar
                    if current_state != barrier_state:
                        last_barrier_state = barrier_state
                        barrier_state = current_state

                        logger.info(f"\n🚧 Estado de barrera cambió: {last_barrier_state} → {barrier_state}")
                        publish_barrier_status('R1', barrier_state, source='sensor')

                        # Si había comando pendiente y llegamos al estado esperado
                        if barrier_command_pending:
                            if barrier_state == barrier_command_pending:
                                logger.info(f"✓ Comando completado: Barrera {barrier_state}")
                                barrier_command_pending = None
                                barrier_command_time = None

                    # Si las entradas cambiaron, publicar evento
                    if line != last_inputs:
                        logger.info(f"\n📥 Cambio de entradas: {line}")
                        last_inputs = line
                        publish_input_change(line)

            # Log si se leyeron múltiples líneas (indica acumulación de buffer)
            if lines_read > 1:
                logger.warning(f"⚠ Buffer acumulado: {lines_read} líneas leídas de una vez")

            # Espera muy corta para no saturar el CPU pero mantener baja latencia
            time.sleep(0.05)  # 50ms = mucho más responsivo

        except serial.SerialException as e:
            consecutive_read_errors += 1
            logger.error(f"❌ SerialException en serial_reader (error #{consecutive_read_errors}): {e}")
            if consecutive_read_errors >= 5:
                logger.error("❌ Demasiados errores consecutivos. Intentando reconectar...")
                if attempt_reconnect():
                    consecutive_read_errors = 0
                    logger.info("✓ Reconexión exitosa, continuando...")
                else:
                    logger.error("❌ Reconexión falló")
            time.sleep(1)
        except Exception as e:
            consecutive_read_errors += 1
            logger.error(f"❌ Error en serial_reader (error #{consecutive_read_errors}): {e}")
            time.sleep(1)

    logger.info("✓ Thread serial_reader finalizado")

# ==================================================
# RECONEXIÓN AUTOMÁTICA
# ==================================================

def attempt_reconnect():
    """
    Intenta reconectar el puerto serial automáticamente
    """
    global ser, serial_write_errors

    logger.warning("🔄 Intentando reconectar puerto serial...")

    try:
        # Cerrar puerto si está abierto
        if ser and ser.is_open:
            ser.close()
            time.sleep(1)

        # Intentar reabrir
        port = config.get('serial_port', '')
        baudrate = config.get('serial_baudrate', 9600)

        if not port:
            logger.error("❌ No hay puerto configurado para reconectar")
            return False

        ser = serial.Serial(port, baudrate, timeout=0.1)
        logger.info(f"✓ Puerto serial reconectado: {port}")

        # Reset contador de errores
        serial_write_errors = 0

        # Actualizar UI
        update_ui_label('lbl_status', text="Reconectado", foreground="orange")
        if GUI_MODE and 'root' in globals():
            global root
            root.after(2000, lambda: update_ui_label('lbl_status', text="Conectado", foreground="green"))

        return True

    except Exception as e:
        logger.error(f"❌ Error en reconexión: {e}")
        return False

# ==================================================
# CONECTAR / DESCONECTAR
# ==================================================

def connect(auto=False):
    global ser, running, r, config, cmb_ports, entry_device_id

    # Leer valores desde la UI o config (permite override manual)
    if GUI_MODE and 'cmb_ports' in globals():
        port = cmb_ports.get() or config.get('serial_port', '')
        device_id = entry_device_id.get() or config.get('device_id', 'PEDESTAL_IO')
    else:
        port = config.get('serial_port', '')
        device_id = config.get('device_id', 'PEDESTAL_IO')

    if not port:
        if not auto and GUI_MODE:
            messagebox.showerror("Error", "Seleccioná un puerto COM")
        elif not auto:
            print("❌ Error: No hay puerto serial configurado en exa_io_config.json")
        return

    try:
        # Conectar serial
        baudrate = config.get('serial_baudrate', 9600)
        ser = serial.Serial(port, baudrate, timeout=0.1)

        # Conectar Redis con autenticación
        r = redis.Redis(
            host=config.get('redis_host', 'localhost'),
            port=config.get('redis_port', 6379),
            db=config.get('redis_db', 1),
            password=config.get('redis_password') if config.get('redis_password') else None,
            decode_responses=True
        )
        r.ping()  # Verificar conexión

    except serial.SerialException as e:
        if not auto and GUI_MODE:
            messagebox.showerror("Error Serial", f"No se pudo abrir {port}\n{str(e)}")
        elif not auto:
            print(f"❌ Error Serial: No se pudo abrir {port}\n{str(e)}")
        return
    except redis.exceptions.ConnectionError as e:
        if not auto and GUI_MODE:
            messagebox.showerror("Error Redis", f"No se pudo conectar a Redis\n{str(e)}")
        elif not auto:
            print(f"❌ Error Redis: No se pudo conectar a Redis\n{str(e)}")
        return
    except Exception as e:
        if not auto and GUI_MODE:
            messagebox.showerror("Error", str(e))
        elif not auto:
            print(f"❌ Error: {str(e)}")
        return

    # Actualizar configuración si se cambió el puerto o device_id desde UI
    config['serial_port'] = port
    config['device_id'] = device_id
    config['autoconnect'] = True
    save_config(config)

    running = True
    threading.Thread(target=serial_reader, daemon=True).start()

    # Iniciar listener de comandos de Redis
    threading.Thread(target=redis_command_listener, daemon=True).start()

    # Iniciar listener de comandos de sistema (restart, etc.)
    threading.Thread(target=redis_system_listener, daemon=True).start()

    # Enviar heartbeat inicial
    send_heartbeat(action='started')

    update_ui_label('lbl_status', text="Conectado", foreground="green")

    if not auto and GUI_MODE:
        redis_info = f"{config.get('redis_host')}:{config.get('redis_port')}/DB{config.get('redis_db')}"
        messagebox.showinfo("Conectado", f"✓ Serial: {port}\n✓ Redis: {redis_info}\n✓ Device: {device_id}")
    elif not auto:
        redis_info = f"{config.get('redis_host')}:{config.get('redis_port')}/DB{config.get('redis_db')}"
        print(f"✓ Conectado")
        print(f"  Serial: {port}")
        print(f"  Redis: {redis_info}")
        print(f"  Device: {device_id}")

def disconnect():
    global running, ser, r

    # Enviar heartbeat de parada
    if r:
        send_heartbeat(action='stopped')

        # Borrar heartbeat de Redis para indicar que está offline
        try:
            device_id = config.get('device_id', 'PEDESTAL_IO')
            heartbeat_key = f'hardware:heartbeat:{device_id}'
            r.delete(heartbeat_key)
            logger.info(f"✓ Heartbeat eliminado de Redis: {heartbeat_key}")
        except Exception as e:
            logger.error(f"Error eliminando heartbeat: {e}")

    running = False

    if ser:
        ser.close()
        ser = None

    r = None

    update_ui_label('lbl_status', text="Desconectado", foreground="red")
    update_ui_label('lbl_heartbeat', text="")

# ==================================================
# RELÉS
# ==================================================

def send_cmd(cmd):
    global barrier_command_pending, barrier_command_time, barrier_state
    global last_serial_write_time, serial_write_errors

    if not ser:
        logger.error(f"❌ No se puede enviar comando {cmd}: Puerto serial no inicializado")
        return False

    try:
        # Verificar que el puerto esté abierto
        if not ser.is_open:
            logger.error(f"❌ Puerto serial cerrado. Intentando reabrir...")
            try:
                ser.open()
                logger.info(f"✓ Puerto serial reabierto exitosamente")
            except Exception as e:
                logger.error(f"❌ No se pudo reabrir el puerto: {e}")
                serial_write_errors += 1
                return False

        # Log del comando
        logger.info(f"\n→ Enviando comando: {cmd}")
        logger.info(f"  Estado actual barrera: {barrier_state}")
        logger.info(f"  Estado entradas: {last_inputs if last_inputs else 'IN:-,-,-,-'}")
        logger.info(f"  Puerto: {ser.port} | Abierto: {ser.is_open}")
        logger.info(f"  in_waiting antes: {ser.in_waiting} | out_waiting antes: {ser.out_waiting}")

        # Solo limpiar input buffer si hay mucha acumulación (>100 bytes)
        # NO tocar output_buffer ya que puede interferir con la transmisión
        if ser.in_waiting > 100:
            logger.warning(f"⚠ Buffer de entrada con {ser.in_waiting} bytes, limpiando...")
            ser.reset_input_buffer()

        # Enviar comando
        bytes_written = ser.write((cmd + "\n").encode())

        # IMPORTANTE: Forzar el envío inmediato
        ser.flush()

        # Dar tiempo al hardware para procesar
        time.sleep(0.1)

        logger.info(f"✓ Comando enviado: {bytes_written} bytes escritos")
        logger.info(f"  in_waiting después: {ser.in_waiting} | out_waiting después: {ser.out_waiting}")

        # Actualizar timestamp de último envío exitoso
        last_serial_write_time = datetime.now()
        serial_write_errors = 0  # Reset contador de errores

        # Actualizar UI
        update_ui_label('lbl_last_command', text=f"{cmd} @ {last_serial_write_time.strftime('%H:%M:%S')}")
        update_ui_label('lbl_serial_errors', text="0", foreground="green")

        # Publicar estado de barrera (específico para control)
        if cmd == 'R1':
            # Determinar el estado objetivo según el estado actual
            if barrier_state == 'CLOSED':
                target_state = 'OPEN'
                publish_barrier_status('R1', 'OPENING', source='manual')
            elif barrier_state == 'OPEN':
                target_state = 'CLOSED'
                publish_barrier_status('R1', 'CLOSING', source='manual')
            else:
                # Estado desconocido, asumir que estamos abriendo
                target_state = 'OPEN'
                publish_barrier_status('R1', 'OPENING', source='manual')

            # Guardar comando pendiente para verificar cuando llegue al final
            barrier_command_pending = target_state
            barrier_command_time = datetime.now()
            logger.info(f"  Estado objetivo: {target_state}")

        # Publicar evento de comando enviado
        if r:
            try:
                device_id = config.get('device_id', 'PEDESTAL_IO')
                event_data = {
                    'device_id': device_id,
                    'event_type': 'relay_command',
                    'timestamp': datetime.now().isoformat(),
                    'data': {
                        'command': cmd,
                        'relay': cmd
                    }
                }
                r.publish('hardware:events', json.dumps(event_data))
            except Exception as e:
                logger.warning(f"⚠ Error publicando evento: {e}")

        return True

    except serial.SerialException as e:
        serial_write_errors += 1
        logger.error(f"❌ Error SerialException enviando {cmd}: {e}")
        logger.error(f"   Errores consecutivos: {serial_write_errors}")

        # Actualizar UI
        update_ui_label('lbl_serial_errors', text=str(serial_write_errors),
                       foreground="red" if serial_write_errors >= 3 else "orange")

        # Si hay demasiados errores, intentar reconectar
        if serial_write_errors >= 3:
            logger.warning("⚠ Demasiados errores de escritura. Intentando reconectar...")
            if attempt_reconnect():
                logger.info("✓ Reconexión exitosa. Reintentando comando...")
                # Reintentar el comando una vez después de reconectar
                try:
                    if ser and ser.is_open:
                        # No resetear buffers durante reenvío
                        bytes_written = ser.write((cmd + "\n").encode())
                        ser.flush()
                        time.sleep(0.1)  # Dar tiempo al hardware
                        logger.info(f"✓ Comando reenviado exitosamente: {bytes_written} bytes")
                        serial_write_errors = 0
                        return True
                except:
                    pass

        return False
    except Exception as e:
        serial_write_errors += 1
        logger.error(f"❌ Error inesperado enviando {cmd}: {e}")
        logger.error(f"   Errores consecutivos: {serial_write_errors}")

        # Actualizar UI
        update_ui_label('lbl_serial_errors', text=str(serial_write_errors),
                       foreground="red" if serial_write_errors >= 3 else "orange")

        return False

# ==================================================
# PUERTOS
# ==================================================

def refresh_ports():
    if GUI_MODE and 'cmb_ports' in globals():
        global cmb_ports
        cmb_ports["values"] = [p.device for p in serial.tools.list_ports.comports()]

# ==================================================
# GUI
# ==================================================

if GUI_MODE:
    root = tk.Tk()
    root.title("EXA IO – Arduino + Redis + Django")
    root.geometry("450x480")

    frame = ttk.Frame(root, padding=10)
    frame.pack(fill="both", expand=True)

    # === CONEXIÓN SERIAL ===
    ttk.Label(frame, text="Puerto Serial", font=("Arial", 9, "bold")).grid(row=0, column=0, sticky="w", pady=(0, 5))
    cmb_ports = ttk.Combobox(frame, width=20)
    cmb_ports.grid(row=0, column=1, pady=(0, 5))
    ttk.Button(frame, text="Actualizar", command=refresh_ports).grid(row=0, column=2, pady=(0, 5))

    ttk.Label(frame, text="Device ID").grid(row=1, column=0, sticky="w")
    entry_device_id = ttk.Entry(frame, width=20)
    entry_device_id.grid(row=1, column=1)

    # === CONFIGURACIÓN REDIS (Desde exa_io_config.json) ===
    ttk.Separator(frame, orient="horizontal").grid(row=2, column=0, columnspan=3, sticky="ew", pady=10)

    ttk.Label(frame, text="Redis (desde exa_io_config.json)", font=("Arial", 9, "bold")).grid(row=3, column=0, columnspan=3, sticky="w")

    redis_info = f"{config.get('redis_host', 'N/A')}:{config.get('redis_port', 'N/A')} (DB {config.get('redis_db', 'N/A')})"
    ttk.Label(frame, text=redis_info, font=("Consolas", 9), foreground="blue").grid(row=4, column=0, columnspan=3, sticky="w")

    # === CONEXIÓN ===
    ttk.Separator(frame, orient="horizontal").grid(row=5, column=0, columnspan=3, sticky="ew", pady=10)

    ttk.Button(frame, text="Conectar", command=connect).grid(row=6, column=0, pady=5)
    ttk.Button(frame, text="Desconectar", command=disconnect).grid(row=6, column=1, pady=5)

    lbl_status = ttk.Label(frame, text="Desconectado", foreground="red", font=("Arial", 9, "bold"))
    lbl_status.grid(row=6, column=2, pady=5)

    # === ESTADO ===
    ttk.Separator(frame, orient="horizontal").grid(row=7, column=0, columnspan=3, sticky="ew", pady=10)

    ttk.Label(frame, text="Entradas Arduino", font=("Arial", 9, "bold")).grid(row=8, column=0, sticky="w")
    lbl_inputs = ttk.Label(frame, text="IN:-,-,-", font=("Consolas", 12), foreground="blue")
    lbl_inputs.grid(row=8, column=1, columnspan=2, sticky="w")

    ttk.Label(frame, text="Último Heartbeat", font=("Arial", 9, "bold")).grid(row=9, column=0, sticky="w")
    lbl_heartbeat = ttk.Label(frame, text="", font=("Consolas", 10), foreground="green")
    lbl_heartbeat.grid(row=9, column=1, columnspan=2, sticky="w")

    ttk.Label(frame, text="Último Comando", font=("Arial", 9, "bold")).grid(row=10, column=0, sticky="w")
    lbl_last_command = ttk.Label(frame, text="Ninguno", font=("Consolas", 9), foreground="blue")
    lbl_last_command.grid(row=10, column=1, columnspan=2, sticky="w")

    ttk.Label(frame, text="Errores Serial", font=("Arial", 9, "bold")).grid(row=11, column=0, sticky="w")
    lbl_serial_errors = ttk.Label(frame, text="0", font=("Consolas", 9), foreground="green")
    lbl_serial_errors.grid(row=11, column=1, columnspan=2, sticky="w")

    # === CONTROL DE RELÉS ===
    ttk.Separator(frame, orient="horizontal").grid(row=12, column=0, columnspan=3, sticky="ew", pady=10)

    ttk.Label(frame, text="Control de Relés", font=("Arial", 9, "bold")).grid(row=13, column=0, columnspan=3, sticky="w")

    relay_frame = ttk.Frame(frame)
    relay_frame.grid(row=14, column=0, columnspan=3, pady=10)

    ttk.Button(relay_frame, text="R1", command=lambda: send_cmd("R1"), width=10).pack(side="left", padx=5)
    ttk.Button(relay_frame, text="R2", command=lambda: send_cmd("R2"), width=10).pack(side="left", padx=5)
    ttk.Button(relay_frame, text="R3", command=lambda: send_cmd("R3"), width=10).pack(side="left", padx=5)

    # === INFO ===
    info_text = "📡 Config: exa_io_config.json | Heartbeat cada 5s | Log: exa_io_debug.log"
    ttk.Label(frame, text=info_text, font=("Arial", 8), foreground="gray").grid(row=15, column=0, columnspan=3, pady=(10, 0))

# ==================================================
# INICIO
# ==================================================

print(f"\n✓ Configuración cargada desde: {CONFIG_FILE}")
print(f"  Device ID: {config.get('device_id', 'N/A')}")
print(f"  Redis: {config.get('redis_host')}:{config.get('redis_port')}/DB{config.get('redis_db')}")
print(f"  Puerto Serial: {config.get('serial_port', 'No configurado')}")

if GUI_MODE:
    refresh_ports()

    # Cargar configuración desde exa_io_config.json
    cmb_ports.set(config.get("serial_port", ""))
    entry_device_id.insert(0, config.get("device_id", "PEDESTAL_IO"))

    # Autoconectar si está habilitado
    if config.get("autoconnect"):
        print(f"  Autoconectando en 1 segundo...")
        root.after(1000, lambda: connect(auto=True))

    # Manejar cierre de ventana
    def on_closing():
        if running:
            disconnect()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_closing)

    root.mainloop()

else:
    # MODO HEADLESS (sin GUI)
    print(f"\n🖥️  Modo HEADLESS (sin interfaz gráfica)")
    print(f"  Presioná Ctrl+C para detener\n")

    # Autoconectar automáticamente en modo headless
    if config.get("autoconnect"):
        print(f"  Autoconectando...")
        connect(auto=True)
    else:
        print(f"⚠ Autoconnect deshabilitado en config. Habilitá 'autoconnect': true en {CONFIG_FILE}")

    # Mantener el script corriendo
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n\n⚠ Ctrl+C detectado. Cerrando...")
        if running:
            disconnect()
        print(f"✓ Script finalizado")
