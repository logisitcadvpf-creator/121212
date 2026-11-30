"""
Generador de ticket de prueba en formato ESC/POS
=================================================
Genera un archivo .bin con comandos ESC/POS reales para probar en emulador
"""

import sys
import io
import os
from datetime import datetime

# Forzar UTF-8 en Windows
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Configurar Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django
django.setup()

from apps.ticket.escpos_printer import ESCPOSTicketGenerator

def generate_test_ticket():
    """Genera un ticket de prueba y lo guarda en archivo"""

    from django.utils import timezone

    # Datos de prueba
    ticket_data = {
        'ticket_number': '000123',
        'license_plate': 'ABC123',
        'entry_time': timezone.now(),
        'vehicle_type': 'Auto',
        'qr_url': 'http://localhost:8000/ticket/finish/123',
    }

    print("Generando ticket de prueba...")
    print(f"Número: {ticket_data['ticket_number']}")
    print(f"Patente: {ticket_data['license_plate']}")
    print(f"Fecha: {ticket_data['entry_time'].strftime('%d/%m/%Y %H:%M')}")
    print()

    # Generar comandos ESC/POS
    escpos_data = ESCPOSTicketGenerator.generate_ticket_escpos(ticket_data)

    # Guardar en archivo
    output_file = 'test_ticket.bin'
    with open(output_file, 'wb') as f:
        f.write(escpos_data)

    print(f"✓ Archivo generado: {output_file}")
    print(f"✓ Tamaño: {len(escpos_data)} bytes")
    print()
    print("="*60)
    print(" CÓMO PROBAR EL TICKET ".center(60))
    print("="*60)
    print()
    print("OPCIÓN 1: Emulador Online")
    print("   1. Ir a: https://mike42.me/escpos-simulator/")
    print("   2. Arrastrar el archivo 'test_ticket.bin' al emulador")
    print("   3. Ver el resultado en pantalla")
    print()
    print("OPCIÓN 2: ESC/POS Print Simulator (Windows)")
    print("   1. Descargar: https://github.com/receipt-print-hq/escpos-tools")
    print("   2. Instalar el simulador")
    print(f"   3. Abrir {output_file}")
    print()
    print("OPCIÓN 3: Impresora Real")
    print("   1. En Windows:")
    print(f"      copy /b {output_file} \\\\localhost\\NombreImpresora")
    print("   2. En Linux:")
    print(f"      cat {output_file} > /dev/usb/lp0")
    print()
    print("="*60)
    print()
    print("DIMENSIONES DEL TICKET:")
    print("   • Ancho: 80mm")
    print("   • Alto: ~90mm (optimizado con fuente pequeña)")
    print("   • Fuente: B (pequeña, ~25% más compacta)")
    print("   • Espaciado: Reducido")
    print("   • Ahorro: 57% vs versión original (211mm)")
    print("   • Ahorro: 36% vs versión anterior (140mm)")
    print()

if __name__ == '__main__':
    try:
        generate_test_ticket()
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)
