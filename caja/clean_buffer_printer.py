#!/usr/bin/env python
"""
Script para Limpiar Buffer de Impresora Térmica
================================================

Este script limpia el buffer de la impresora y saca cualquier residuo
de tickets anteriores. Útil para:
- Limpiar datos residuales antes de imprimir nuevo ticket
- Resetear la impresora si está trabada
- Sacar papel con comandos pendientes

Uso:
    python limpiar_impresora.py

No requiere conexión al servidor Django ni Redis.
"""

import platform
import sys
import json
from pathlib import Path

IS_WINDOWS = platform.system() == "Windows"


class PrinterCleaner:
    """Limpiador de buffer de impresora térmica"""

    # Comandos ESC/POS estándar
    ESC = b'\x1b'
    GS = b'\x1d'

    # Comandos básicos
    INIT = ESC + b'@'  # Inicializar/resetear impresora
    CUT = GS + b'V\x00'  # Cortar papel

    # Alineación
    ALIGN_CENTER = ESC + b'a\x01'

    # Tamaño de texto
    SIZE_NORMAL = GS + b'!\x00'

    # Estilos
    BOLD_ON = ESC + b'E\x01'
    BOLD_OFF = ESC + b'E\x00'

    # Saltos de línea
    LF = b'\n'

    @staticmethod
    def generate_clean_commands() -> bytes:
        """
        Genera comandos ESC/POS para limpiar la impresora

        Returns:
            bytes: Comandos ESC/POS para limpiar buffer y sacar residuos
        """
        commands = bytearray()

        # 1. RESETEAR IMPRESORA (limpia buffer y configuración)
        commands.extend(PrinterCleaner.INIT)
        commands.extend(PrinterCleaner.INIT)  # Doble reset para asegurar

        # 2. AVANZAR PAPEL (sacar residuos de ticket anterior)
        # Imprimir líneas vacías para avanzar y sacar cualquier residuo
        for _ in range(8):  # 8 líneas vacías
            commands.extend(PrinterCleaner.LF)

        # 3. MENSAJE OPCIONAL (para confirmar que funcionó)
        commands.extend(PrinterCleaner.ALIGN_CENTER)
        commands.extend(PrinterCleaner.BOLD_ON)
        commands.extend(b'IMPRESORA LIMPIA')
        commands.extend(PrinterCleaner.BOLD_OFF)
        commands.extend(PrinterCleaner.LF)
        commands.extend(PrinterCleaner.LF)

        # 4. AVANZAR UN POCO MÁS
        for _ in range(3):
            commands.extend(PrinterCleaner.LF)

        # 5. CORTAR PAPEL (eliminar residuos físicamente)
        commands.extend(PrinterCleaner.CUT)

        return bytes(commands)

    @staticmethod
    def clean_printer_windows(printer_name: str = None) -> bool:
        """
        Limpia impresora en Windows enviando comandos ESC/POS directamente

        Args:
            printer_name: Nombre de la impresora (None = default)

        Returns:
            bool: True si limpieza exitosa
        """
        try:
            import win32print

            # Usar impresora por defecto si no se especifica
            if not printer_name:
                printer_name = win32print.GetDefaultPrinter()

            print(f"🧹 Limpiando impresora: {printer_name}")
            print(f"   Reseteando buffer...")

            # Generar comandos de limpieza
            clean_commands = PrinterCleaner.generate_clean_commands()

            # Abrir impresora
            printer_handle = win32print.OpenPrinter(printer_name)

            try:
                # Iniciar trabajo de impresión en modo RAW (necesario para ESC/POS)
                job_info = ("Limpiar Impresora", None, "RAW")
                job_id = win32print.StartDocPrinter(printer_handle, 1, job_info)

                try:
                    win32print.StartPagePrinter(printer_handle)
                    # Enviar comandos ESC/POS directamente
                    win32print.WritePrinter(printer_handle, clean_commands)
                    win32print.EndPagePrinter(printer_handle)
                finally:
                    win32print.EndDocPrinter(printer_handle)

                print(f"✓ Impresora limpiada exitosamente")
                print(f"   • Buffer reseteado")
                print(f"   • Residuos expulsados")
                print(f"   • Lista para nuevo ticket")
                return True

            finally:
                win32print.ClosePrinter(printer_handle)

        except Exception as e:
            print(f"✗ Error limpiando impresora: {e}")
            return False

    @staticmethod
    def clean_printer_linux(printer_name: str = None) -> bool:
        """
        Limpia impresora en Linux enviando comandos ESC/POS

        Args:
            printer_name: Nombre de la impresora (None = default)

        Returns:
            bool: True si limpieza exitosa
        """
        try:
            import subprocess
            import tempfile

            print(f"🧹 Limpiando impresora: {printer_name or 'default'}")

            # Generar comandos de limpieza
            clean_commands = PrinterCleaner.generate_clean_commands()

            # Guardar en archivo temporal
            with tempfile.NamedTemporaryFile(delete=False, suffix='.bin') as temp_file:
                temp_file.write(clean_commands)
                temp_path = temp_file.name

            try:
                # Enviar a impresora usando lp
                cmd = ['lp']
                if printer_name:
                    cmd.extend(['-d', printer_name])
                cmd.extend(['-o', 'raw'])  # Modo raw para ESC/POS
                cmd.append(temp_path)

                result = subprocess.run(cmd, capture_output=True, text=True)

                if result.returncode == 0:
                    print(f"✓ Impresora limpiada exitosamente")
                    return True
                else:
                    print(f"✗ Error: {result.stderr}")
                    return False

            finally:
                # Limpiar archivo temporal
                import os
                try:
                    os.unlink(temp_path)
                except:
                    pass

        except Exception as e:
            print(f"✗ Error limpiando impresora: {e}")
            return False


def load_printer_config() -> dict:
    """Carga configuración de impresora si existe"""
    config_path = Path("printer_config.json")

    if config_path.exists():
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            pass

    return {}


def main():
    """Punto de entrada principal"""
    print("=" * 60)
    print("  LIMPIADOR DE IMPRESORA TÉRMICA")
    print("=" * 60)
    print()

    # Cargar configuración
    config = load_printer_config()
    printer_name = config.get('default_printer')

    if printer_name:
        print(f"📋 Impresora configurada: {printer_name}")
    else:
        print(f"📋 Usando impresora por defecto del sistema")

    print()

    # Verificar sistema operativo
    if IS_WINDOWS:
        try:
            import win32print
        except ImportError:
            print("✗ ERROR: Falta dependencia 'pywin32'")
            print("  Instalar con: pip install pywin32")
            input("\nPresiona ENTER para salir...")
            sys.exit(1)

        # Limpiar impresora Windows
        success = PrinterCleaner.clean_printer_windows(printer_name)

    else:
        # Limpiar impresora Linux
        success = PrinterCleaner.clean_printer_linux(printer_name)

    print()

    if success:
        print("✓ LIMPIEZA COMPLETADA")
        print("  La impresora está lista para imprimir nuevos tickets")
    else:
        print("✗ LIMPIEZA FALLIDA")
        print("  Verifica que la impresora esté encendida y conectada")

    print()
    input("Presiona ENTER para salir...")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n⏹️  Operación cancelada por el usuario")
        sys.exit(0)
    except Exception as e:
        print(f"\n✗ ERROR INESPERADO: {e}")
        import traceback
        traceback.print_exc()
        input("\nPresiona ENTER para salir...")
        sys.exit(1)
