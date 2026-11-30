#!/usr/bin/env python
"""
Test del pedestal
=================
Dos partes:

  A) Chequeo automatico (no frena, saltea lo que falte):
       1. Redis      -> conecta al server (parking-rottec) y hace PING.
       2. Arduino    -> abre el COM y manda PING; espera OK / READY / ACK.
       3. Impresora  -> SOLO si hay printer_config.json; chequea que la
                        impresora configurada exista en Windows.

  B) Modo MANUAL interactivo, segun el TIPO de pedestal:
       - entrada-hora : IMPRIMIR ticket + ABRIR barrera.
                        (la pantalla de entrada se maneja sola; no se le escribe)
       - salida-hora  : ABRIR barrera + ESCRIBIR mensaje en el HTML.
       - abonados     : ABRIR barrera + ESCRIBIR mensaje en el HTML.

     "Escribir en el HTML" = dejar en Redis lo que la pantalla vigila, para que
     SI esta abierto el kiosko (y Redis vivo) muestre el mensaje. No necesita el
     server parking-rottec corriendo; es un intento directo contra Redis:
       - salida-hora -> SETEX 'salida_abonados:barrier_event'
       - abonados    -> PUBLISH 'entrada_abonados:events'

Bypass: si faltan datos (credenciales de Redis, COM del Arduino, impresora),
el chequeo se SALTEA avisando "Faltan ..." y sigue. Solo es FALLO cuando hay
datos pero algo no responde. El modo manual solo ofrece lo que este disponible.

Protocolo del Arduino (pedestal_io.ino):
    Rn  -> pulso del rele n + responde "ACK:Rn"   (R1 = barrera principal)
    PING / ? -> "OK"        al bootear -> "READY"

Uso:
    python test_pedestal.py     (o doble clic en test_pedestal.bat)
"""

import json
import time
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).parent
CFG_PATH = BASE / 'exa_io_config.json'
PCFG_PATH = BASE / 'printer_config.json'

results = []  # (nombre, estado): OK / FALLO / BYPASS / N/A


# ============================================================
#  Carga de config
# ============================================================
def _load(path):
    if not path.exists():
        return None
    try:
        # utf-8-sig tolera el BOM que PowerShell/Notepad pueden agregar.
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except Exception as e:
        print(f"  x No se pudo leer {path.name}: {e}")
        return None


# ============================================================
#  Redis
# ============================================================
def open_redis(cfg):
    """Abre conexion a Redis con los datos del config. (client, error)."""
    host = (cfg or {}).get('redis_host')
    if not host:
        return None, "Faltan credenciales: redis_host vacio."
    try:
        import redis
    except ImportError:
        return None, "Falta la libreria 'redis' (corre install.ps1)."
    try:
        r = redis.Redis(
            host=host,
            port=int(cfg.get('redis_port') or 6379),
            db=int(cfg.get('redis_db') or 0),
            password=cfg.get('redis_password'),
            socket_connect_timeout=5, socket_timeout=5,
        )
        r.ping()
        return r, None
    except Exception as e:
        return None, f"No se pudo conectar a Redis ({host}): {e}"


# ============================================================
#  Serial (Arduino)
# ============================================================
def open_serial(cfg):
    """Abre el COM con dtr=False (no resetea ni abre la barrera). (ser, error)."""
    port = (cfg or {}).get('serial_port')
    if not port:
        return None, "Falta el COM del Arduino (serial_port vacio)."
    try:
        import serial
    except ImportError:
        return None, "Falta la libreria 'pyserial' (corre install.ps1)."
    baud = int(cfg.get('serial_baudrate') or 115200)
    try:
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = baud
        ser.timeout = 2
        ser.dtr = False  # no resetea el Arduino ni abre la barrera al conectar
        ser.open()
        time.sleep(2)  # margen por si igual reseteo al abrir
        return ser, None
    except Exception as e:
        return None, f"No se pudo abrir {port}: {e}"


def send_cmd(ser, cmd, expect, timeout=3):
    """Manda 'cmd\\n' y espera una linea que empiece con 'expect'. (ok, resp)."""
    try:
        ser.reset_input_buffer()
        ser.write((cmd + "\n").encode())
        ser.flush()
    except Exception as e:
        return False, f"error al enviar: {e}"
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        line = ser.readline().decode(errors='ignore').strip()
        if line:
            last = line
            if line.startswith(expect):
                return True, line
    return False, last or "(sin respuesta)"


def pulse_relay(ser, relay):
    """Pulsa un rele (Rn) y verifica ACK + que el Arduino sigue vivo."""
    print(f"  -> {relay} ...", end=" ", flush=True)
    ok, resp = send_cmd(ser, relay, f"ACK:{relay}", timeout=2)
    if not ok:
        print(f"x sin ACK ({resp})")
        return False
    time.sleep(0.6)  # esperar el pulso
    alive, _ = send_cmd(ser, "PING", "OK", timeout=2)
    if alive:
        print(f"OK ({resp}, Arduino vivo)")
    else:
        print(f"OK ({resp}) pero NO respondio PING despues (revisar alimentacion)")
    return True


# ============================================================
#  Impresora
# ============================================================
def get_installed_printers():
    try:
        import win32print
        return [p[2] for p in win32print.EnumPrinters(2)]
    except Exception:
        return None


def print_test_ticket(name, n=1):
    """Manda un ticket ESC/POS de prueba (RAW) a la impresora, n veces."""
    try:
        import win32print
    except ImportError:
        print("  x Falta pywin32 (corre install.ps1).")
        return
    ESC = b'\x1b'
    GS = b'\x1d'
    for i in range(1, n + 1):
        body = b""
        body += ESC + b'@'                     # init
        body += ESC + b'a' + b'\x01'           # centrar
        body += ESC + b'!' + b'\x18'           # doble alto/ancho
        body += b'TEST PEDESTAL\n'
        body += ESC + b'!' + b'\x00'           # normal
        body += b'Ticket de prueba\n'
        body += (datetime.now().strftime('%d/%m/%Y %H:%M:%S') + '\n').encode()
        body += (f'Copia {i} de {n}\n').encode()
        body += b'--------------------------------\n'
        body += b'Si lees esto, la impresora\nfunciona.\n'
        body += b'\n\n\n'
        body += GS + b'V' + b'\x00'            # corte total
        try:
            h = win32print.OpenPrinter(name)
            try:
                win32print.StartDocPrinter(h, 1, ("Test Pedestal", None, "RAW"))
                win32print.StartPagePrinter(h)
                win32print.WritePrinter(h, body)
                win32print.EndPagePrinter(h)
                win32print.EndDocPrinter(h)
            finally:
                win32print.ClosePrinter(h)
            print(f"  OK Enviado ticket {i}/{n} a '{name}'.")
        except Exception as e:
            print(f"  x Fallo al imprimir en '{name}': {e}")
            return
        if i < n:
            time.sleep(1)


# ============================================================
#  Escribir en el HTML (segun tipo) via Redis
# ============================================================
def write_html_message(rconn, ped_type):
    """
    Deja en Redis lo que la pantalla del kiosko vigila, para forzar un mensaje.
    No necesita el server corriendo; si el kiosko esta abierto, lo muestra.
    """
    if rconn is None:
        print("  x Redis no disponible: no se puede escribir en el HTML.")
        return
    ts = int(time.time())
    iso = datetime.now().isoformat()

    if ped_type == 'salida-hora':
        payload = {
            'source': 'manual',
            'event_id': f'test_{ts}',
            'requested_by': 'test_pedestal',
            'triggered_at': iso,
            'license_plate_ticket': '',
            'license_plate_ocr': '',
        }
        try:
            rconn.setex('salida_abonados:barrier_event', 30, json.dumps(payload))
            print("  OK Escrito 'salida_abonados:barrier_event' (vence en 30s).")
            print("     Si el kiosko /salida-por-hora esta abierto -> 'APERTURA MANUAL'.")
        except Exception as e:
            print(f"  x No se pudo escribir en Redis: {e}")

    elif ped_type == 'abonados':
        payload = {
            'license_plate': 'TEST123',
            'is_valid_subscriber': True,
            'camera_name': 'Entrada abonado',
            'subscription_status': 'active',
            'subscription_end': '',
            'source_timestamp': iso,
            'published_at': iso,
        }
        try:
            n = rconn.publish('entrada_abonados:events', json.dumps(payload))
            print(f"  OK Publicado en 'entrada_abonados:events' (suscriptores SSE: {n}).")
            print("     Si el kiosko /abonados esta abierto -> '¡Bienvenido!' (patente TEST123).")
            if n == 0:
                print("     (0 suscriptores: el kiosko no esta abierto o el server no esta sirviendo SSE.)")
        except Exception as e:
            print(f"  x No se pudo publicar en Redis: {e}")

    else:
        print("  - La pantalla de entrada-por-hora no espera mensajes del script")
        print("    (se maneja sola al escanear/crear el ticket). No hay nada que escribir.")


# ============================================================
#  Chequeos automaticos
# ============================================================
def test_redis_auto(rconn, rerr, cfg):
    print("\n=== Redis (server parking-rottec) ===")
    host = (cfg or {}).get('redis_host')
    if not host:
        print("  ! Faltan credenciales: redis_host vacio. (bypass)")
        results.append(("Redis", "BYPASS"))
        return
    if rconn is not None:
        print(f"  OK Redis responde en {host}:{cfg.get('redis_port')}/db{cfg.get('redis_db')}")
        results.append(("Redis", "OK"))
    else:
        print(f"  x {rerr}")
        results.append(("Redis", "FALLO"))


def test_arduino_auto(ser, serr, cfg):
    print("\n=== Arduino (barrera) ===")
    if ser is None:
        if not (cfg or {}).get('serial_port'):
            print("  ! Falta el COM del Arduino (serial_port vacio). (bypass)")
            print("    El COM es necesario para que la barrera funcione.")
            results.append(("Arduino", "BYPASS"))
        else:
            print(f"  x {serr}")
            results.append(("Arduino", "FALLO"))
        return
    ok, resp = send_cmd(ser, "PING", "OK", timeout=3)
    if not ok and resp == "READY":
        ok = True
    if ok:
        print(f"  OK Arduino responde en {cfg.get('serial_port')}: PING -> {resp or 'OK'}")
        results.append(("Arduino", "OK"))
    else:
        print(f"  x {cfg.get('serial_port')} no respondio a PING (recibido: '{resp}').")
        print("    Esta flasheado pedestal_io.ino en este Arduino?")
        results.append(("Arduino", "FALLO"))


def test_printer_auto(pcfg):
    print("\n=== Impresora ===")
    if pcfg is None:
        print("  - Este pedestal no imprime (no hay printer_config.json). (omitido)")
        results.append(("Impresora", "N/A"))
        return None
    name = pcfg.get('default_printer')
    if not name:
        print("  ! Faltan datos de la impresora (default_printer vacio). (bypass)")
        results.append(("Impresora", "BYPASS"))
        return None
    installed = get_installed_printers()
    if installed is None:
        print("  x Falta pywin32 o no se pudieron listar las impresoras.")
        results.append(("Impresora", "FALLO"))
        return None
    if name in installed:
        print(f"  OK Impresora '{name}' instalada en Windows.")
        results.append(("Impresora", "OK"))
        return name
    print(f"  x La impresora '{name}' no aparece instalada.")
    print(f"    Instaladas: {', '.join(installed) if installed else '(ninguna)'}")
    results.append(("Impresora", "FALLO"))
    return None


# ============================================================
#  Modo manual (gateado por tipo)
# ============================================================
def _ask_int(prompt, default=1):
    try:
        v = input(prompt).strip()
    except EOFError:
        return default
    if not v:
        return default
    try:
        return max(1, int(v))
    except ValueError:
        print("  (no es un numero, uso 1)")
        return 1


def manual_session(cfg, ser, printer_name, rconn):
    ped_type = (cfg or {}).get('pedestal_type', '') or '(sin tipo)'

    # Que permite cada tipo:
    #   entrada-hora : imprimir + barrera
    #   salida-hora  : barrera + HTML
    #   abonados     : barrera + HTML
    can_print   = printer_name is not None
    can_barrier = ser is not None
    can_html    = ped_type in ('salida-hora', 'abonados')

    if not (can_print or can_barrier or can_html):
        return

    print("\n" + "=" * 55)
    print(f"  MODO MANUAL  (tipo: {ped_type})")
    print("=" * 55)
    if can_barrier:
        print("  R1 = barrera principal. Cada apertura mueve la barrera fisica.")

    while True:
        print("\n  Opciones:")
        if can_print:
            print("    1) Imprimir 1 ticket de prueba")
            print("    2) Imprimir N tickets")
        if can_barrier:
            print("    3) Abrir BARRERA (R1)")
            print("    4) Abrir barrera N veces")
            print("    5) Pulsar rele R2")
            print("    6) Pulsar rele R3")
        if can_html:
            print("    7) Escribir mensaje en el HTML (pantalla del kiosko)")
        print("    0) Salir")

        try:
            op = input("  > ").strip()
        except EOFError:
            break

        if op == '0':
            break
        elif op == '1' and can_print:
            print_test_ticket(printer_name, 1)
        elif op == '2' and can_print:
            print_test_ticket(printer_name, _ask_int("  Cuantos tickets? [1]: "))
        elif op == '3' and can_barrier:
            pulse_relay(ser, "R1")
        elif op == '4' and can_barrier:
            n = _ask_int("  Cuantas aperturas? [1]: ")
            for i in range(1, n + 1):
                print(f"  Apertura {i}/{n}:")
                pulse_relay(ser, "R1")
                if i < n:
                    time.sleep(2.5)  # que la barrera complete el ciclo
        elif op == '5' and can_barrier:
            pulse_relay(ser, "R2")
        elif op == '6' and can_barrier:
            pulse_relay(ser, "R3")
        elif op == '7' and can_html:
            write_html_message(rconn, ped_type)
        else:
            print("  Opcion no valida.")


# ============================================================
#  Main
# ============================================================
def main():
    print("=" * 55)
    print("  TEST DEL PEDESTAL")
    print("=" * 55)

    cfg = _load(CFG_PATH)
    if cfg is None:
        print("  ! No existe exa_io_config.json. Corre install.ps1 primero.")
    pcfg = _load(PCFG_PATH)
    ped_type = (cfg or {}).get('pedestal_type', '') or '(sin tipo)'
    print(f"  Tipo de pedestal: {ped_type}")

    # --- Abrir conexiones ---
    rconn, rerr = open_redis(cfg)
    ser, serr = open_serial(cfg)

    # --- A) Chequeos automaticos ---
    test_redis_auto(rconn, rerr, cfg)
    test_arduino_auto(ser, serr, cfg)
    printer_name = test_printer_auto(pcfg)

    # --- Resumen ---
    print("\n" + "=" * 55)
    print("  RESUMEN")
    print("=" * 55)
    icons = {"OK": "OK ", "FALLO": "x  ", "BYPASS": "!  ", "N/A": "-  "}
    for name, st in results:
        print(f"  {icons.get(st, '?  ')}{name}: {st}")
    failed = [n for n, s in results if s == "FALLO"]
    bypassed = [n for n, s in results if s == "BYPASS"]
    if failed:
        print(f"\n  CON FALLOS: {', '.join(failed)}.")
    else:
        print("\n  Sin fallos.")
    if bypassed:
        print(f"  Salteados por falta de datos (bypass): {', '.join(bypassed)}.")

    # --- B) Modo manual ---
    try:
        ans = input("\n  Probar manualmente (barrera / impresion / HTML)? (S/N): ").strip().upper()
    except EOFError:
        ans = "N"
    if ans in ("S", "SI", "Y", "YES"):
        manual_session(cfg, ser, printer_name, rconn)

    if ser is not None:
        try:
            ser.close()
        except Exception:
            pass


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    try:
        input("\nPresiona ENTER para salir...")
    except EOFError:
        pass
