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

Notas de operación (daemon que vive meses):
    - Toda la salida va a logs/printer_client.log (rotativo diario). NO se usa print()
      porque en consolas Windows con QuickEdit un click congela el proceso en la
      próxima escritura a stdout, y un pipe lleno la bloquea para siempre.
    - Al arrancar se desactiva QuickEdit de la consola (Windows) por las dudas.
    - El bucle reconecta a Redis con backoff: un blip de red no mata el cliente.
    - El estado (¿impresora viva?) se responde on-demand por Redis (canal
      printer:status:request -> printer:status:response). No hay heartbeat periódico.
"""

import redis
import json
import base64
import time
import os
import sys
import tempfile
import platform
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
from typing import Optional, Dict, List

# Detectar sistema operativo
IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"

logger = logging.getLogger("printer_client")


def _setup_logging() -> logging.Logger:
    """Configura logging a archivo rotativo (durable) + consola (PC manada).

    A diferencia de print(), logging no levanta excepción si un handler falla
    (p.ej. consola con code page incompatible): la traga internamente. El archivo
    es el registro que sobrevive; la consola es solo comodidad para el operador.
    """
    if logger.handlers:
        return logger

    log_dir = Path(__file__).resolve().parent / "logs"
    try:
        log_dir.mkdir(exist_ok=True)
    except Exception:
        log_dir = Path(tempfile.gettempdir())

    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    file_handler = TimedRotatingFileHandler(
        log_dir / "printer_client.log", when="midnight", backupCount=30, encoding="utf-8"
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(fmt)
    logger.addHandler(console_handler)

    return logger


def _disable_console_quickedit() -> None:
    """Windows: desactiva QuickEdit para que un click en la consola no congele
    el proceso en su próxima escritura. Es la causa #1 de 'el script se muere
    a los meses' en daemons de consola."""
    if not IS_WINDOWS:
        return
    try:
        import ctypes

        STD_INPUT_HANDLE = -10
        ENABLE_EXTENDED_FLAGS = 0x0080
        ENABLE_QUICK_EDIT_MODE = 0x0040

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        mode = ctypes.c_uint()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            new_mode = (mode.value | ENABLE_EXTENDED_FLAGS) & ~ENABLE_QUICK_EDIT_MODE
            kernel32.SetConsoleMode(handle, new_mode)
            logger.info("QuickEdit de consola desactivado")
    except Exception as e:
        logger.warning(f"No se pudo desactivar QuickEdit de la consola: {e}")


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
            decode_responses=False,
            socket_keepalive=True,
        )

        # Canales Redis
        # Impresión: request específico por estación, response global (Django filtra por job_id)
        self.CHANNEL_PRINT_REQUEST = "printer:print:request"
        self.CHANNEL_PRINT_RESPONSE = "printer:print:response"
        # Status on-demand: request y response SEPARADOS para no recibir la
        # propia respuesta y entrar en loop infinito de publicaciones.
        self.CHANNEL_STATUS_REQUEST = "printer:status:request"
        self.CHANNEL_STATUS_RESPONSE = "printer:status:response"

        logger.info("Cliente de impresión inicializado")
        logger.info(f"  Estación: {self.station_id}")
        logger.info(f"  Redis: {self.config.get('redis_host')}:{self.config.get('redis_port')}")
        logger.info(f"  Impresora por defecto: {self.config.get('default_printer', 'Auto')}")

    def _load_config(self, config_file: str) -> Dict:
        """Carga configuración desde archivo JSON"""
        config_path = Path(config_file)

        if not config_path.exists():
            logger.warning(f"Archivo de configuración no encontrado: {config_file}")
            logger.warning("Creando configuración por defecto...")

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

            logger.warning(f"Configuración creada en: {config_path.absolute()}")
            logger.warning("Edita este archivo y reinicia el cliente.")
            return default_config

        with open(config_path, 'r', encoding='utf-8') as f:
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
            logger.warning(f"Error obteniendo impresoras: {e}")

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
                logger.error(f"Sistema operativo no soportado: {platform.system()}")
                return False

        finally:
            # Limpiar archivo temporal
            try:
                os.unlink(temp_pdf.name)
            except OSError:
                pass

    def _print_pdf_windows(self, pdf_path: str, printer_name: Optional[str], copies: int) -> bool:
        """Imprime PDF en Windows usando múltiples métodos.

        OJO: no se usa modo RAW acá. Mandar los bytes de un PDF como RAW a una
        térmica imprime basura pero el SO devuelve éxito. RAW solo para ESC/POS
        (ver print_escpos). En PDF hay que rasterizar con un lector real.
        """
        import win32print
        import win32api
        import subprocess

        # Si no hay impresora especificada, usar la por defecto
        if not printer_name:
            printer_name = win32print.GetDefaultPrinter()

        # Método 1: Intentar con Adobe Acrobat Reader (si está instalado)
        try:
            logger.info("Método 1: Intentando con Adobe Reader...")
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
                    logger.info(f"Imprimiendo en: {printer_name} (Adobe Reader)")
                    return True
        except Exception as e:
            logger.warning(f"Método 1 (Adobe) falló: {e}")

        # Método 2: Intentar con SumatraPDF (más ligero)
        try:
            logger.info("Método 2: Intentando con SumatraPDF...")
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
                    logger.info(f"Imprimiendo en: {printer_name} (SumatraPDF)")
                    return True
        except Exception as e:
            logger.warning(f"Método 2 (SumatraPDF) falló: {e}")

        # Método 3: Usar comando de Windows (método por defecto)
        try:
            logger.info("Método 3: Intentando con lector PDF por defecto (ShellExecute)...")
            win32api.ShellExecute(
                0,
                "print",
                pdf_path,
                f'/d:"{printer_name}"',
                ".",
                0
            )
            logger.info(f"Imprimiendo en: {printer_name} (ShellExecute)")
            return True
        except Exception as e:
            logger.warning(f"Método 3 (ShellExecute) falló: {e}")

        # Método 4: Usar PowerShell como último recurso
        try:
            logger.info("Método 4: Intentando con PowerShell...")
            ps_cmd = f'''
                $printer = "{printer_name}"
                Start-Process -FilePath "{pdf_path}" -Verb Print -ArgumentList $printer -WindowStyle Hidden
            '''
            subprocess.run(
                ["powershell", "-Command", ps_cmd],
                timeout=10,
                capture_output=True
            )
            logger.info(f"Imprimiendo en: {printer_name} (PowerShell)")
            return True
        except Exception as e:
            logger.warning(f"Método 4 (PowerShell) falló: {e}")

        logger.error(f"Todos los métodos de impresión PDF fallaron para: {printer_name}")
        logger.error("SUGERENCIA: Instala Adobe Reader o SumatraPDF, o verifica que la impresora esté lista.")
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
                logger.info(f"Imprimiendo en: {printer_name or 'impresora por defecto'}")
                return True
            else:
                logger.error(f"Error imprimiendo: {result.stderr}")
                return False

        except Exception as e:
            logger.error(f"Error imprimiendo (Linux): {e}")
            return False

    def print_escpos(self, escpos_data: bytes, printer_name: Optional[str] = None, copies: int = 1) -> bool:
        """Imprime comandos ESC/POS directamente a la impresora (modo RAW)"""
        try:
            import win32print

            if not printer_name:
                printer_name = self.config.get('default_printer')
                if not printer_name:
                    printer_name = win32print.GetDefaultPrinter()

            copies = max(1, int(copies or 1))

            # Abrir impresora
            printer_handle = win32print.OpenPrinter(printer_name)

            try:
                for _ in range(copies):
                    # Trabajo en modo RAW (necesario para ESC/POS)
                    job_info = ("Ticket ESC/POS", None, "RAW")
                    win32print.StartDocPrinter(printer_handle, 1, job_info)
                    try:
                        win32print.StartPagePrinter(printer_handle)
                        win32print.WritePrinter(printer_handle, escpos_data)
                        win32print.EndPagePrinter(printer_handle)
                    finally:
                        win32print.EndDocPrinter(printer_handle)

                logger.info(f"Impreso con ESC/POS en: {printer_name} (x{copies})")
                return True

            finally:
                win32print.ClosePrinter(printer_handle)

        except Exception as e:
            logger.error(f"Error imprimiendo ESC/POS: {e}")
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

            logger.info(
                f"Nuevo trabajo de impresión | job={job_id} modo={print_mode.upper()} "
                f"ticket={metadata.get('ticket_number', 'N/A')} copias={copies}"
            )

            success = False

            # Imprimir según el modo
            if print_mode == 'escpos':
                # Modo ESC/POS: Impresión directa (más rápido)
                escpos_b64 = request.get('escpos_data')
                if escpos_b64:
                    escpos_data = base64.b64decode(escpos_b64)
                    success = self.print_escpos(escpos_data, printer_name, copies)
                else:
                    logger.error("Modo ESC/POS pero sin datos escpos_data")

            elif print_mode == 'pdf':
                # Modo PDF: Fallback tradicional
                pdf_b64 = request.get('pdf_data')
                if pdf_b64:
                    pdf_data = base64.b64decode(pdf_b64)
                    success = self.print_pdf(pdf_data, printer_name, copies)
                else:
                    logger.error("Modo PDF pero sin datos pdf_data")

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
                logger.info(f"Impreso correctamente | job={job_id}")
            else:
                logger.error(f"Error en impresión | job={job_id}")

        except Exception as e:
            logger.exception(f"Error procesando solicitud de impresión: {e}")

    def handle_status_request(self, message_data: bytes):
        """Procesa solicitud de estado (on-demand). Publica en un canal de
        RESPUESTA distinto al de request para no recibir su propia respuesta."""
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
                self.CHANNEL_STATUS_RESPONSE,
                json.dumps(response)
            )

        except Exception as e:
            logger.exception(f"Error procesando solicitud de estado: {e}")

    def start(self):
        """Inicia el cliente y escucha comandos, con reconexión automática a Redis.

        Un blip de red o reinicio de Redis NO mata el proceso: se reintenta con
        backoff exponencial (tope 30s)."""
        logger.info("Cliente de impresión activo. Escuchando comandos...")
        self.running = True

        station_channel = f"{self.CHANNEL_PRINT_REQUEST}:{self.station_id}"
        backoff = 1

        while self.running:
            pubsub = None
            try:
                pubsub = self.redis_client.pubsub()
                pubsub.subscribe(station_channel, self.CHANNEL_STATUS_REQUEST)
                logger.info(f"Suscripto a '{station_channel}' y '{self.CHANNEL_STATUS_REQUEST}'")
                backoff = 1  # conexión OK: resetear backoff

                while self.running:
                    message = pubsub.get_message(timeout=1.0)
                    if message is None:
                        continue
                    if message.get('type') != 'message':
                        continue

                    channel = message['channel'].decode('utf-8')
                    if channel == station_channel:
                        self.handle_print_request(message['data'])
                    elif channel == self.CHANNEL_STATUS_REQUEST:
                        self.handle_status_request(message['data'])

            except KeyboardInterrupt:
                logger.info("Deteniendo cliente de impresión (Ctrl+C)...")
                self.running = False
            except (redis.exceptions.ConnectionError, redis.exceptions.TimeoutError) as e:
                logger.error(f"Conexión a Redis perdida: {e}. Reintentando en {backoff}s...")
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
            except Exception as e:
                logger.exception(f"Error inesperado en el bucle principal: {e}")
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
            finally:
                if pubsub is not None:
                    try:
                        pubsub.close()
                    except Exception:
                        pass

        logger.info("Cliente detenido")


def main():
    """Punto de entrada principal"""
    _setup_logging()
    _disable_console_quickedit()

    logger.info("=" * 60)
    logger.info("  CLIENTE DE IMPRESIÓN - SISTEMA DE PARKING")
    logger.info("=" * 60)

    config_file = "printer_config.json"

    # Verificar dependencias
    if IS_WINDOWS:
        try:
            import win32print  # noqa: F401
            import win32api  # noqa: F401
        except ImportError:
            logger.error("Falta dependencia 'pywin32'. Instalar con: pip install pywin32")
            sys.exit(1)

    # Crear cliente y arrancar, con reintento ante fallos de arranque
    # (p.ej. Redis aún no levantó). No usamos input(): un daemon no debe
    # bloquear esperando teclado; que el supervisor/.bat lo relance.
    backoff = 1
    while True:
        try:
            client = PrinterClient(config_file)

            printers = client.get_available_printers()
            if printers:
                logger.info(f"Impresoras disponibles ({len(printers)}):")
                for i, printer in enumerate(printers, 1):
                    default_mark = " *" if printer == client.config.get('default_printer') else ""
                    logger.info(f"   {i}. {printer}{default_mark}")
            else:
                logger.warning("No se detectaron impresoras instaladas")

            client.start()
            break  # start() solo retorna ante parada limpia (Ctrl+C)

        except redis.exceptions.ConnectionError as e:
            logger.error(
                f"No se pudo conectar a Redis ({e}). Verificá host/puerto en "
                f"{config_file} y que Redis esté corriendo. Reintentando en {backoff}s..."
            )
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)
        except KeyboardInterrupt:
            logger.info("Cliente detenido por el usuario")
            break
        except Exception as e:
            logger.exception(f"Error fatal al iniciar: {e}. Reintentando en {backoff}s...")
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


if __name__ == "__main__":
    _setup_logging()
    try:
        main()
    except KeyboardInterrupt:
        logger.info("Cliente detenido por el usuario")
        sys.exit(0)
    except Exception as e:
        logger.exception(f"Error inesperado: {e}")
        sys.exit(1)
