#!/usr/bin/env python
"""
Printer Probe - Diagnóstico de impresora térmica
=================================================
Script de solo lectura para explorar capacidades de la impresora.
NO toca printer.py ni interfiere con el flujo de impresión activo.

Detecta:
- Modelo e info del driver
- Puerto de conexión (COM / USB / Red)
- Sensores disponibles vía ESC/POS (papel, cover, ticket presenter)
- Soporte de status bidireccional

Uso:
    python printer_probe.py
    python printer_probe.py --printer "TERMICA"
    python printer_probe.py --port COM3
    python printer_probe.py --ip 192.168.1.50 --tcp-port 9100
"""

import sys
import json
import time
import struct
import argparse
from pathlib import Path

# ─── Colores consola ───────────────────────────────────────────────────────────
def ok(msg):  print(f"  \033[92m✓\033[0m {msg}")
def warn(msg): print(f"  \033[93m⚠\033[0m {msg}")
def err(msg):  print(f"  \033[91m✗\033[0m {msg}")
def info(msg): print(f"  \033[94m→\033[0m {msg}")
def section(title): print(f"\n\033[1m{'─'*60}\033[0m\n\033[1m  {title}\033[0m\n{'─'*60}")

# ─── ESC/POS Status Commands ───────────────────────────────────────────────────
DLE_EOT_PRINTER  = bytes([0x10, 0x04, 0x01])  # Estado general de impresora
DLE_EOT_OFFLINE  = bytes([0x10, 0x04, 0x02])  # Estado offline
DLE_EOT_ERROR    = bytes([0x10, 0x04, 0x03])  # Estado de error
DLE_EOT_PAPER    = bytes([0x10, 0x04, 0x04])  # Sensor de papel (near-end, present)
GS_a_ENABLE_ASB  = bytes([0x1D, 0x61, 0xFF])  # Activar Automatic Status Back
GS_r_PAPER       = bytes([0x1D, 0x72, 0x01])  # Transmit paper sensor status
ESC_INIT         = bytes([0x1B, 0x40])         # Init printer

def parse_printer_status(byte_val, status_type):
    """Interpreta bytes de respuesta ESC/POS según tipo."""
    results = {}
    if status_type == 'printer':
        results['drawer_kick']     = bool(byte_val & 0x04)
        results['offline']         = bool(byte_val & 0x08)
        results['cover_open']      = bool(byte_val & 0x20)
        results['paper_feed_btn']  = bool(byte_val & 0x40)
    elif status_type == 'offline':
        results['cover_open']      = bool(byte_val & 0x04)
        results['paper_feed_btn']  = bool(byte_val & 0x08)
        results['paper_end']       = bool(byte_val & 0x20)
        results['error_occurred']  = bool(byte_val & 0x40)
    elif status_type == 'error':
        results['auto_cutter_err'] = bool(byte_val & 0x08)
        results['unrecoverable']   = bool(byte_val & 0x20)
        results['auto_recoverable']= bool(byte_val & 0x40)
    elif status_type == 'paper':
        results['near_end_sensor_1'] = bool(byte_val & 0x0C)
        results['near_end_sensor_2'] = bool(byte_val & 0x30)
        results['paper_end_sensor']  = bool(byte_val & 0x60)
    return results


# ─── 1. Info desde Windows (win32print) ───────────────────────────────────────
def probe_win32(printer_name=None):
    section("1. INFO DESDE WINDOWS (win32print)")
    try:
        import win32print
    except ImportError:
        err("pywin32 no instalado. Ejecutá probe_setup.bat primero.")
        return None

    # Listar impresoras
    try:
        printers = win32print.EnumPrinters(
            win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        )
        print(f"  Impresoras encontradas: {len(printers)}")
        for p in printers:
            marker = " ◄" if (printer_name and printer_name.upper() in p[2].upper()) else ""
            print(f"    - {p[2]}{marker}")
    except Exception as e:
        err(f"EnumPrinters: {e}")
        return None

    # Resolver nombre
    if not printer_name:
        try:
            printer_name = win32print.GetDefaultPrinter()
            info(f"Usando impresora por defecto: {printer_name}")
        except Exception as e:
            err(f"No se pudo obtener impresora por defecto: {e}")
            return None

    # Abrir y obtener info detallada
    result = {'name': printer_name, 'port': None, 'driver': None}
    try:
        handle = win32print.OpenPrinter(printer_name)
        try:
            info2 = win32print.GetPrinter(handle, 2)
            result['port']        = info2.get('pPortName', 'Desconocido')
            result['driver']      = info2.get('pDriverName', 'Desconocido')
            result['share']       = info2.get('pShareName', '')
            result['server']      = info2.get('pServerName', '')
            result['location']    = info2.get('pLocation', '')
            result['comment']     = info2.get('pComment', '')
            result['status_raw']  = info2.get('Status', 0)

            ok(f"Nombre:   {printer_name}")
            ok(f"Puerto:   {result['port']}")
            ok(f"Driver:   {result['driver']}")
            if result['share']:    info(f"Share:    {result['share']}")
            if result['location']: info(f"Location: {result['location']}")
            if result['comment']:  info(f"Comment:  {result['comment']}")

            # Interpretar puerto
            port = result['port']
            if port.startswith('COM'):
                ok(f"Tipo de conexión: SERIAL ({port}) — status bidireccional POSIBLE")
                result['connection_type'] = 'serial'
            elif port.startswith('USB'):
                warn(f"Tipo de conexión: USB ({port}) — status bidireccional LIMITADO vía spooler")
                result['connection_type'] = 'usb_spooler'
            elif port.startswith('IP_') or port.startswith('192.') or port.startswith('10.'):
                ok(f"Tipo de conexión: RED ({port}) — status bidireccional POSIBLE vía TCP")
                result['connection_type'] = 'network'
                result['ip'] = port.replace('IP_', '')
            elif '.' in port and port[0].isdigit():
                ok(f"Tipo de conexión: RED ({port}) — status bidireccional POSIBLE vía TCP")
                result['connection_type'] = 'network'
                result['ip'] = port
            else:
                warn(f"Tipo de conexión: {port} — no identificado")
                result['connection_type'] = 'unknown'

        finally:
            win32print.ClosePrinter(handle)
    except Exception as e:
        err(f"GetPrinter: {e}")

    # Info del driver
    try:
        drivers = win32print.EnumPrinterDrivers(None, None, 2)
        for d in drivers:
            if d['Name'] == result['driver']:
                ok(f"Driver DLL: {d.get('DriverPath', 'N/A')}")
                break
    except Exception:
        pass

    return result


# ─── 2. Probe por Serial (COM port) ────────────────────────────────────────────
def probe_serial(port, baudrate=9600, timeout=2.0):
    section(f"2. PROBE DIRECTO SERIAL ({port})")
    try:
        import serial
    except ImportError:
        err("pyserial no instalado. Ejecutá probe_setup.bat primero.")
        return

    try:
        ser = serial.Serial(port, baudrate=baudrate, timeout=timeout)
        ok(f"Puerto {port} abierto a {baudrate} baud")
    except Exception as e:
        err(f"No se pudo abrir {port}: {e}")
        return

    try:
        # Init + status queries
        queries = [
            ("Estado general",    DLE_EOT_PRINTER, 'printer'),
            ("Estado offline",    DLE_EOT_OFFLINE,  'offline'),
            ("Estado error",      DLE_EOT_ERROR,    'error'),
            ("Sensor de papel",   DLE_EOT_PAPER,    'paper'),
        ]

        for label, cmd, stype in queries:
            try:
                ser.reset_input_buffer()
                ser.write(cmd)
                time.sleep(0.3)
                response = ser.read(1)

                if response:
                    byte_val = response[0]
                    parsed = parse_printer_status(byte_val, stype)
                    ok(f"{label}: 0x{byte_val:02X} → {parsed}")
                else:
                    warn(f"{label}: sin respuesta (timeout)")
            except Exception as e:
                err(f"{label}: {e}")

        # Test ASB (Automatic Status Back)
        print()
        info("Probando ASB (Automatic Status Back)...")
        ser.reset_input_buffer()
        ser.write(GS_a_ENABLE_ASB)
        time.sleep(1.0)
        asb_data = ser.read(ser.in_waiting or 4)
        if asb_data:
            ok(f"ASB responde: {asb_data.hex()} ({len(asb_data)} bytes)")
            info("La impresora SOPORTA notificaciones automáticas de status")
        else:
            warn("ASB: sin respuesta — la impresora puede no soportarlo o ya está enviando status")

    finally:
        ser.close()
        info(f"Puerto {port} cerrado")


# ─── 3. Probe por Red (TCP/IP) ─────────────────────────────────────────────────
def probe_network(ip, tcp_port=9100, timeout=3.0):
    section(f"3. PROBE DIRECTO RED ({ip}:{tcp_port})")
    import socket

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect((ip, tcp_port))
        ok(f"Conectado a {ip}:{tcp_port}")
    except Exception as e:
        err(f"No se pudo conectar a {ip}:{tcp_port}: {e}")
        return

    try:
        queries = [
            ("Estado general",  DLE_EOT_PRINTER, 'printer'),
            ("Estado offline",  DLE_EOT_OFFLINE,  'offline'),
            ("Estado error",    DLE_EOT_ERROR,    'error'),
            ("Sensor de papel", DLE_EOT_PAPER,    'paper'),
        ]

        for label, cmd, stype in queries:
            try:
                sock.sendall(cmd)
                time.sleep(0.3)
                sock.settimeout(1.0)
                response = sock.recv(1)

                if response:
                    byte_val = response[0]
                    parsed = parse_printer_status(byte_val, stype)
                    ok(f"{label}: 0x{byte_val:02X} → {parsed}")
                else:
                    warn(f"{label}: sin respuesta")
            except socket.timeout:
                warn(f"{label}: timeout")
            except Exception as e:
                err(f"{label}: {e}")

        # Test ASB
        print()
        info("Probando ASB...")
        sock.sendall(GS_a_ENABLE_ASB)
        time.sleep(1.5)
        try:
            sock.settimeout(1.5)
            asb_data = sock.recv(16)
            if asb_data:
                ok(f"ASB responde: {asb_data.hex()} ({len(asb_data)} bytes)")
                info("La impresora SOPORTA notificaciones automáticas de status")
            else:
                warn("ASB: sin respuesta")
        except socket.timeout:
            warn("ASB: timeout — puede no estar soportado")

    finally:
        sock.close()
        info(f"Socket cerrado")


# ─── 4. Buscar puertos COM disponibles ────────────────────────────────────────
def list_com_ports():
    section("4. PUERTOS COM DISPONIBLES")
    try:
        import serial.tools.list_ports
        ports = list(serial.tools.list_ports.comports())
        if ports:
            for p in ports:
                ok(f"{p.device:10} | {p.description} | VID:PID={p.vid}:{p.pid if p.pid else 'N/A'}")
        else:
            warn("No se encontraron puertos COM")
        return [p.device for p in ports]
    except ImportError:
        err("pyserial no instalado")
        return []


# ─── 5. Cargar config del printer.py ──────────────────────────────────────────
def load_printer_config():
    config_path = Path(__file__).parent / "printer_config.json"
    if config_path.exists():
        with open(config_path) as f:
            return json.load(f)
    return {}


# ─── Main ──────────────────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Diagnóstico de impresora térmica")
    parser.add_argument('--printer', help='Nombre de la impresora Windows (ej: TERMICA)')
    parser.add_argument('--port',    help='Puerto COM directo (ej: COM3)')
    parser.add_argument('--ip',      help='IP para conexión TCP directa')
    parser.add_argument('--tcp-port',type=int, default=9100, help='Puerto TCP (default: 9100)')
    parser.add_argument('--baud',    type=int, default=9600,  help='Baudrate serial (default: 9600)')
    args = parser.parse_args()

    print("\n" + "═"*60)
    print("  PRINTER PROBE — Diagnóstico de impresora térmica")
    print("═"*60)

    # Cargar config existente
    config = load_printer_config()
    if config:
        info(f"printer_config.json encontrado → station_id={config.get('station_id')}, printer={config.get('default_printer')}")

    # Resolver nombre de impresora
    printer_name = args.printer or config.get('default_printer')

    # ── Paso 1: info Windows
    win_info = probe_win32(printer_name)

    # ── Paso 2: puertos COM
    com_ports = list_com_ports()

    # ── Paso 3: probe directo según conexión detectada
    if args.port:
        probe_serial(args.port, baudrate=args.baud)
    elif args.ip:
        probe_network(args.ip, tcp_port=args.tcp_port)
    elif win_info:
        conn = win_info.get('connection_type')
        port = win_info.get('port', '')

        if conn == 'serial':
            probe_serial(port, baudrate=args.baud)
        elif conn == 'network':
            ip = win_info.get('ip', port)
            probe_network(ip, tcp_port=args.tcp_port)
        elif conn == 'usb_spooler':
            section("3. PROBE DIRECTO USB")
            warn("Conexión USB vía spooler Windows — no permite leer status directamente")
            info("Opciones para habilitar status bidireccional:")
            info("  a) Verificar si la impresora también tiene puerto COM o red")
            info("  b) Usar python-escpos con backend USB (requiere libusb)")
            info("  c) Algunos drivers instalan un puerto COM virtual — revisar Device Manager")
            if com_ports:
                info(f"Puertos COM disponibles para probar: {com_ports}")
                info(f"Podés probar: python printer_probe.py --port {com_ports[0]}")
        else:
            section("3. PROBE DIRECTO")
            warn(f"No se pudo determinar método de conexión directa para puerto: {port}")
            if com_ports:
                info(f"Podés probar manualmente: python printer_probe.py --port <COM>")

    # ── Resumen final
    section("RESUMEN")
    if win_info:
        conn = win_info.get('connection_type', 'unknown')
        if conn == 'serial':
            ok("Conexión serial detectada — status bidireccional POSIBLE")
            ok("Si los sensores respondieron, se puede implementar 'ticket retirado'")
        elif conn == 'network':
            ok("Conexión de red detectada — status bidireccional POSIBLE")
            ok("Si los sensores respondieron, se puede implementar 'ticket retirado'")
        elif conn == 'usb_spooler':
            warn("USB vía spooler — status bidireccional NO disponible sin cambios")
            info("Alternativa: delay post-impresión (~4-5s) para abrir barrera")
        else:
            warn("Conexión no identificada — revisar manualmente")
    print()


if __name__ == "__main__":
    main()
