#!/usr/bin/env python
"""
Cliente de Impresión Local - Parking System
============================================

Este script debe ejecutarse en la PC del cajero que tiene la impresora conectada.
Escucha comandos de impresión vía Redis y los envía a la impresora local.

Instalación:
    1. Copiar este archivo a la PC del cliente
    2. Instalar dependencias: pip install redis pywin32 (Windows) o python-escpos (Linux)
    3. Configurar impresora en printer_config.json
    4. Ejecutar: python printer_client.py

Configuración:
    Crear archivo printer_config.json en el mismo directorio:
    {
        "redis_host": "192.168.1.100",
        "redis_port": 6379,
        "redis_password": null,
        "redis_db": 0,
        "station_id": "CAJA_01",
        "default_printer": "ECS-POS virtual",
        "auto_cut": true,
        "copies": 1
    }
"""

import redis
import json
import base64
import time
import os
import sys
import tempfile
import platform
from pathlib import Path
from typing import Optional, Dict, List
from datetime import datetime

# Detectar sistema operativo
IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"


class PrinterClient:
    """Cliente que escucha comandos de impresión vía Redis"""

    def __init__(self, config_file: str = "printer_config.json"):
        """
        Inicializa cliente de impresión

        Args:
            config_file: Ruta al archivo de configuración JSON
        """
        self.config = self._load_config(config_file)
        self.station_id = self.config.get('station_id', 'UNKNOWN')
        self.running = False

        # Conectar a Redis
        self.redis_client = redis.Redis(
            host=self.config.get('redis_host', 'localhost'),
            port=self.config.get('redis_port', 6379),
            db=self.config.get('redis_db', 0),
            password=self.config.get('redis_password'),
            decode_responses=False
        )

        # Canales Redis
        self.CHANNEL_PRINT_REQUEST = "printer:print:request"
        self.CHANNEL_PRINT_RESPONSE = "printer:print:response"
        self.CHANNEL_PRINTER_STATUS = "printer:status"

        print(f"✓ Cliente de impresión inicializado")
        print(f"  Estación: {self.station_id}")
        print(f"  Redis: {self.config.get('redis_host')}:{self.config.get('redis_port')}")
        print(f"  Impresora por defecto: {self.config.get('default_printer', 'Auto')}")

    def _load_config(self, config_file: str) -> Dict:
        """Carga configuración desde archivo JSON"""
        config_path = Path(config_file)

        if not config_path.exists():
            print(f"⚠ Archivo de configuración no encontrado: {config_file}")
            print(f"  Creando configuración por defecto...")

            default_config = {
                "redis_host": "localhost",
                "redis_port": 6379,
                "redis_password": None,
                "redis_db": 0,
                "station_id": "CAJA_01",
                "default_printer": None,  # None = impresora por defecto del sistema
                "auto_cut": True,
                "copies": 1
            }

            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(default_config, f, indent=4)

            print(f"✓ Configuración creada en: {config_path.absolute()}")
            print(f"  Edita este archivo y reinicia el cliente.")
            return default_config

        # utf-8-sig tolera el BOM que PowerShell (Set-Content) o Notepad pueden agregar.
        with open(config_path, 'r', encoding='utf-8-sig') as f:
            return json.load(f)

    def get_available_printers(self) -> List[str]:
        """Obtiene lista de impresoras disponibles en el sistema"""
        printers = []

        try:
            if IS_WINDOWS:
                import win32print
                # Obtener todas las impresoras instaladas
                printers = [printer[2] for printer in win32print.EnumPrinters(2)]

            elif IS_LINUX:
                # En Linux, usar CUPS
                import cups
                conn = cups.Connection()
                printers = list(conn.getPrinters().keys())

        except Exception as e:
            print(f"⚠ Error obteniendo impresoras: {e}")

        return printers

    def print_pdf(self, pdf_data: bytes, printer_name: Optional[str] = None, copies: int = 1) -> bool:
        """
        Imprime PDF en impresora local

        Args:
            pdf_data: Datos del PDF en bytes
            printer_name: Nombre de la impresora (None = default)
            copies: Número de copias

        Returns:
            bool: True si impresión exitosa
        """
        # Usar impresora por defecto si no se especifica
        if not printer_name:
            printer_name = self.config.get('default_printer')

        # Guardar PDF temporal
        temp_pdf = tempfile.NamedTemporaryFile(delete=False, suffix='.pdf')
        temp_pdf.write(pdf_data)
        temp_pdf.close()

        try:
            if IS_WINDOWS:
                return self._print_pdf_windows(temp_pdf.name, printer_name, copies)
            elif IS_LINUX:
                return self._print_pdf_linux(temp_pdf.name, printer_name, copies)
            else:
                print(f"✗ Sistema operativo no soportado: {platform.system()}")
                return False

        finally:
            # Limpiar archivo temporal
            try:
                os.unlink(temp_pdf.name)
            except:
                pass

    def _print_raw_windows(self, pdf_path: str, printer_name: Optional[str]) -> bool:
        """Imprime PDF directamente usando win32print RAW mode"""
        try:
            import win32print

            if not printer_name:
                printer_name = win32print.GetDefaultPrinter()

            # Leer datos del PDF
            with open(pdf_path, 'rb') as f:
                pdf_data = f.read()

            # Abrir impresora
            printer_handle = win32print.OpenPrinter(printer_name)

            try:
                # Iniciar trabajo de impresión en modo RAW
                job_info = ("Ticket Parking", None, "RAW")
                job_id = win32print.StartDocPrinter(printer_handle, 1, job_info)

                try:
                    win32print.StartPagePrinter(printer_handle)
                    win32print.WritePrinter(printer_handle, pdf_data)
                    win32print.EndPagePrinter(printer_handle)
                finally:
                    win32print.EndDocPrinter(printer_handle)

                print(f"✓ Imprimiendo en: {printer_name} (RAW mode)")
                return True

            finally:
                win32print.ClosePrinter(printer_handle)

        except Exception as e:
            print(f"   Método RAW falló: {e}")
            return False

    def _print_pdf_windows(self, pdf_path: str, printer_name: Optional[str], copies: int) -> bool:
        """Imprime PDF en Windows usando múltiples métodos"""
        import win32print
        import win32api
        import subprocess

        # Si no hay impresora especificada, usar la por defecto
        if not printer_name:
            printer_name = win32print.GetDefaultPrinter()

        # Método 0: Intentar impresión RAW directa (mejor para térmicas)
        try:
            print(f"   Método 0: Intentando impresión RAW directa...")
            if self._print_raw_windows(pdf_path, printer_name):
                return True
        except Exception as e:
            print(f"   Método 0 falló: {e}")

        # Método 1: Intentar con Adobe Acrobat Reader (si está instalado)
        try:
            print(f"   Método 1: Intentando con Adobe Reader...")
            adobe_paths = [
                r"C:\Program Files\Adobe\Acrobat DC\Acrobat\Acrobat.exe",
                r"C:\Program Files (x86)\Adobe\Acrobat Reader DC\Reader\AcroRd32.exe",
                r"C:\Program Files\Adobe\Acrobat Reader DC\Reader\AcroRd32.exe",
            ]

            for adobe_path in adobe_paths:
                if os.path.exists(adobe_path):
                    cmd = [
                        adobe_path,
                        "/t",  # Imprimir y cerrar
                        pdf_path,
                        printer_name
                    ]
                    subprocess.run(cmd, timeout=10)
                    print(f"✓ Imprimiendo en: {printer_name} (Adobe Reader)")
                    return True
        except Exception as e:
            print(f"   Método 1 falló: {e}")

        # Método 2: Intentar con SumatraPDF (más ligero)
        try:
            print(f"   Método 2: Intentando con SumatraPDF...")
            sumatra_paths = [
                r"C:\Program Files\SumatraPDF\SumatraPDF.exe",
                r"C:\Program Files (x86)\SumatraPDF\SumatraPDF.exe",
            ]

            for sumatra_path in sumatra_paths:
                if os.path.exists(sumatra_path):
                    cmd = [
                        sumatra_path,
                        "-print-to",
                        printer_name,
                        "-silent",
                        pdf_path
                    ]
                    subprocess.run(cmd, timeout=10)
                    print(f"✓ Imprimiendo en: {printer_name} (SumatraPDF)")
                    return True
        except Exception as e:
            print(f"   Método 2 falló: {e}")

        # Método 3: Usar comando de Windows (método por defecto)
        try:
            print(f"   Método 3: Intentando con lector PDF por defecto...")
            # Usar ShellExecute
            win32api.ShellExecute(
                0,
                "print",
                pdf_path,
                f'/d:"{printer_name}"',
                ".",
                0
            )
            print(f"✓ Imprimiendo en: {printer_name} (ShellExecute)")
            return True
        except Exception as e:
            print(f"   Método 3 falló: {e}")

        # Método 4: Usar PowerShell como último recurso
        try:
            print(f"   Método 4: Intentando con PowerShell...")
            ps_cmd = f'''
                $printer = "{printer_name}"
                Start-Process -FilePath "{pdf_path}" -Verb Print -ArgumentList $printer -WindowStyle Hidden
            '''
            subprocess.run(
                ["powershell", "-Command", ps_cmd],
                timeout=10,
                capture_output=True
            )
            print(f"✓ Imprimiendo en: {printer_name} (PowerShell)")
            return True
        except Exception as e:
            print(f"   Método 4 falló: {e}")

        print(f"✗ Todos los métodos de impresión fallaron para: {printer_name}")
        print(f"   SUGERENCIA: Instala Adobe Reader o SumatraPDF")
        print(f"   O verifica que la impresora esté encendida y lista")
        return False

    def _print_pdf_linux(self, pdf_path: str, printer_name: Optional[str], copies: int) -> bool:
        """Imprime PDF en Linux usando lp/lpr"""
        try:
            import subprocess

            cmd = ['lp']

            if printer_name:
                cmd.extend(['-d', printer_name])

            if copies > 1:
                cmd.extend(['-n', str(copies)])

            cmd.append(pdf_path)

            result = subprocess.run(cmd, capture_output=True, text=True)

            if result.returncode == 0:
                print(f"✓ Imprimiendo en: {printer_name or 'impresora por defecto'}")
                return True
            else:
                print(f"✗ Error imprimiendo: {result.stderr}")
                return False

        except Exception as e:
            print(f"✗ Error imprimiendo (Linux): {e}")
            return False

    def print_escpos(self, escpos_data: bytes, printer_name: Optional[str] = None) -> bool:
        """Imprime comandos ESC/POS directamente a la impresora"""
        try:
            import win32print

            if not printer_name:
                printer_name = self.config.get('default_printer')
                if not printer_name:
                    printer_name = win32print.GetDefaultPrinter()

            # Abrir impresora
            printer_handle = win32print.OpenPrinter(printer_name)

            try:
                # Iniciar trabajo de impresión en modo RAW (necesario para ESC/POS)
                job_info = ("Ticket ESC/POS", None, "RAW")
                job_id = win32print.StartDocPrinter(printer_handle, 1, job_info)

                try:
                    win32print.StartPagePrinter(printer_handle)
                    # Enviar comandos ESC/POS directamente
                    win32print.WritePrinter(printer_handle, escpos_data)
                    win32print.EndPagePrinter(printer_handle)
                finally:
                    win32print.EndDocPrinter(printer_handle)

                print(f"✓ Impreso con ESC/POS en: {printer_name}")
                return True

            finally:
                win32print.ClosePrinter(printer_handle)

        except Exception as e:
            print(f"✗ Error imprimiendo ESC/POS: {e}")
            return False

    def handle_print_request(self, message_data: bytes):
        """Procesa solicitud de impresión"""
        try:
            # Decodificar mensaje
            request = json.loads(message_data.decode('utf-8'))

            job_id = request.get('job_id')
            station_id = request.get('station_id')
            print_mode = request.get('print_mode', 'pdf')  # 'escpos' o 'pdf'
            printer_name = request.get('printer_name')
            copies = request.get('copies', 1)
            metadata = request.get('metadata', {})

            # Verificar si el trabajo es para esta estación
            if station_id and station_id != self.station_id:
                return  # No es para nosotros

            print(f"\n📄 Nuevo trabajo de impresión:")
            print(f"   Job ID: {job_id}")
            print(f"   Modo: {print_mode.upper()}")
            print(f"   Ticket: {metadata.get('ticket_number', 'N/A')}")
            print(f"   Copias: {copies}")

            success = False

            # Imprimir según el modo
            if print_mode == 'escpos':
                # Modo ESC/POS: Impresión directa (más rápido)
                escpos_b64 = request.get('escpos_data')
                if escpos_b64:
                    escpos_data = base64.b64decode(escpos_b64)
                    success = self.print_escpos(escpos_data, printer_name)
                else:
                    print(f"   ✗ Error: Modo ESC/POS pero sin datos escpos_data")

            elif print_mode == 'pdf':
                # Modo PDF: Fallback tradicional
                pdf_b64 = request.get('pdf_data')
                if pdf_b64:
                    pdf_data = base64.b64decode(pdf_b64)
                    success = self.print_pdf(pdf_data, printer_name, copies)
                else:
                    print(f"   ✗ Error: Modo PDF pero sin datos pdf_data")

            # Enviar confirmación
            response = {
                'job_id': job_id,
                'success': success,
                'station_id': self.station_id,
                'printer_name': printer_name or self.config.get('default_printer', 'default'),
                'print_mode': print_mode,
                'message': f'Impresión exitosa ({print_mode})' if success else f'Error en impresión ({print_mode})',
                'timestamp': time.time()
            }

            self.redis_client.publish(
                self.CHANNEL_PRINT_RESPONSE,
                json.dumps(response)
            )

            if success:
                print(f"   ✓ Impreso correctamente")
            else:
                print(f"   ✗ Error en impresión")

        except Exception as e:
            print(f"✗ Error procesando solicitud de impresión: {e}")

    def handle_status_request(self, message_data: bytes):
        """Procesa solicitud de estado"""
        try:
            request = json.loads(message_data.decode('utf-8'))
            request_id = request.get('request_id')
            station_id = request.get('station_id')

            # Verificar si la solicitud es para esta estación
            if station_id and station_id != self.station_id:
                return

            # Obtener impresoras disponibles
            printers = self.get_available_printers()

            # Responder con estado
            response = {
                'request_id': request_id,
                'station_id': self.station_id,
                'online': True,
                'printers': printers,
                'default_printer': self.config.get('default_printer'),
                'timestamp': time.time()
            }

            self.redis_client.publish(
                self.CHANNEL_PRINTER_STATUS,
                json.dumps(response)
            )

        except Exception as e:
            print(f"✗ Error procesando solicitud de estado: {e}")

    def send_heartbeat(self, action='heartbeat'):
        """
        Envía heartbeat al servidor Django para registrar que está vivo

        Args:
            action: Tipo de acción ('started', 'stopped', 'heartbeat')
        """
        heartbeat_data = {
            'device_id': self.station_id,  # Usa station_id como device_id
            'action': action,  # 'started', 'stopped', 'heartbeat'
            'status': 'running' if action != 'stopped' else 'stopped',
            'timestamp': datetime.now().isoformat(),
            'device_data': {
                'printers': self.get_available_printers(),
                'default_printer': self.config.get('default_printer'),
                'station_id': self.station_id,
                'auto_cut': self.config.get('auto_cut', True),
                'copies': self.config.get('copies', 1)
            }
        }

        try:
            self.redis_client.publish(
                'hardware:heartbeat',
                json.dumps(heartbeat_data)
            )
            # Solo loggear inicio/parada, no los heartbeats periódicos
            if action in ['started', 'stopped']:
                print(f"📡 Heartbeat: {action}")
        except Exception as e:
            print(f"⚠ Error enviando heartbeat: {e}")

    def start(self):
        """Inicia el cliente y escucha comandos"""
        print(f"\n🖨️  Cliente de impresión activo")
        print(f"   Escuchando comandos de impresión...")
        print(f"   Presiona Ctrl+C para detener\n")

        self.running = True

        # Enviar heartbeat de inicio
        self.send_heartbeat(action='started')

        # Suscribirse a canales Redis
        pubsub = self.redis_client.pubsub()

        # Suscribirse SOLO al canal específico de esta estación
        station_channel = f"{self.CHANNEL_PRINT_REQUEST}:{self.station_id}"
        pubsub.subscribe(station_channel)
        print(f"📡 Escuchando canal:")
        print(f"   - {station_channel} (específico de {self.station_id})")

        pubsub.subscribe(self.CHANNEL_PRINTER_STATUS)

        # Contador para heartbeat cada 60 segundos (reducido para logs limpios)
        heartbeat_counter = 0

        try:
            # Bucle principal con timeout para permitir interrupciones
            while self.running:
                message = pubsub.get_message(timeout=1.0)  # Timeout de 1 segundo

                # Enviar heartbeat cada 60 segundos
                heartbeat_counter += 1
                if heartbeat_counter >= 60:
                    self.send_heartbeat()
                    heartbeat_counter = 0

                if message is None:
                    continue  # No hay mensaje, continuar esperando

                if message['type'] == 'message':
                    channel = message['channel'].decode('utf-8')

                    # Manejar SOLO el canal específico de esta estación
                    station_channel = f"{self.CHANNEL_PRINT_REQUEST}:{self.station_id}"
                    if channel == station_channel:
                        self.handle_print_request(message['data'])

                    elif channel == self.CHANNEL_PRINTER_STATUS:
                        self.handle_status_request(message['data'])

        except KeyboardInterrupt:
            print(f"\n\n⏹️  Deteniendo cliente de impresión...")
            self.running = False
            # Enviar heartbeat de parada
            self.send_heartbeat(action='stopped')

        finally:
            pubsub.unsubscribe()
            pubsub.close()
            print(f"✓ Cliente detenido")


def main():
    """Punto de entrada principal"""
    print("=" * 60)
    print("  CLIENTE DE IMPRESIÓN - SISTEMA DE PARKING")
    print("=" * 60)

    # Buscar archivo de configuración
    config_file = "printer_config.json"

    # Verificar dependencias
    if IS_WINDOWS:
        try:
            import win32print
            import win32api
        except ImportError:
            print("\n✗ ERROR: Falta dependencia 'pywin32'")
            print("  Instalar con: pip install pywin32")
            sys.exit(1)

    elif IS_LINUX:
        # cups-python no es estrictamente necesario, usamos lp directamente
        pass

    # Crear y ejecutar cliente
    try:
        client = PrinterClient(config_file)

        # Mostrar impresoras disponibles
        printers = client.get_available_printers()
        if printers:
            print(f"\n📋 Impresoras disponibles ({len(printers)}):")
            for i, printer in enumerate(printers, 1):
                default_mark = " ⭐" if printer == client.config.get('default_printer') else ""
                print(f"   {i}. {printer}{default_mark}")
        else:
            print(f"\n⚠ No se detectaron impresoras instaladas")

        # Iniciar cliente
        client.start()

    except redis.exceptions.ConnectionError as e:
        print(f"\n✗ ERROR DE CONEXIÓN A REDIS:")
        print(f"   No se pudo conectar al servidor Redis")
        print(f"   Host: {config_file}")
        print(f"   Error: {e}")
        print(f"\n   SOLUCIONES:")
        print(f"   1. Verifica que Redis esté ejecutándose")
        print(f"   2. Verifica la configuración en printer_config.json")
        print(f"   3. Verifica que la IP/puerto sean correctos")
        input(f"\n   Presiona ENTER para salir...")
        sys.exit(1)
    except Exception as e:
        print(f"\n✗ ERROR FATAL: {e}")
        import traceback
        traceback.print_exc()
        input(f"\n   Presiona ENTER para salir...")
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"\n\n⏹️  Cliente detenido por el usuario")
        sys.exit(0)
    except Exception as e:
        print(f"\n✗ ERROR INESPERADO: {e}")
        import traceback
        traceback.print_exc()
        input(f"\n   Presiona ENTER para salir...")
        sys.exit(1)
