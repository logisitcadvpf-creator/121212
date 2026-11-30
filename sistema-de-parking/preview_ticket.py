"""
Simulador de Ticket Térmico en Consola
=======================================
Muestra cómo se ve el ticket que se imprime en la impresora térmica
y las dimensiones necesarias.
"""

import sys
import io
from datetime import datetime

# Forzar UTF-8 en Windows
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')


def preview_ticket():
    """Muestra en consola cómo se vería el ticket impreso"""

    # Datos de ejemplo
    ticket_number = "000123"
    license_plate = "ABC123"
    entry_time = datetime.now()
    vehicle_type = "Auto"

    # Ancho del ticket en caracteres (80mm = ~32 caracteres en fuente monoespaciada)
    width = 32

    print("\n" + "="*50)
    print(" PREVIEW DE TICKET TÉRMICO ".center(50))
    print("="*50 + "\n")

    # Información de dimensiones
    print("📏 DIMENSIONES DEL PAPEL:")
    print("   • Ancho: 80mm (3.15 pulgadas)")
    print("   • Alto: ~90mm (3.5 pulgadas) ⭐ COMPACTO")
    print("   • Tipo: Papel térmico estándar")
    print("   • Fuente: B (pequeña, ~25% más compacta)")
    print("   • Espaciado: Reducido")
    print("\n" + "-"*50 + "\n")

    # Simulación del ticket
    print("🎫 CONTENIDO DEL TICKET:")
    print("\n" + "┌" + "─"*width + "┐")

    # Encabezado (fuente pequeña)
    print("│" + "Bienvenidos a".center(width) + "│")
    print("│" + "EMPRESA DEMO".center(width) + "│")
    print("│" + "(DOBLE ALTO - NEGRITA)".center(width) + "│")
    print("│" + "Calle 123".center(width) + "│")
    print("│" + "─"*width + "│")

    # Instrucciones (sin espacios extra)
    print("│" + "ABONE SU TICKET ANTES DE".center(width) + "│")
    print("│" + "RETIRAR EL VEHICULO,".center(width) + "│")
    print("│" + "TOLERANCIA PARA SALIR".center(width) + "│")
    print("│" + "LUEGO DE ABONAR 10 MINUTOS".center(width) + "│")
    print("│" + "─"*width + "│")

    # Datos del ticket (espaciado reducido)
    fecha_hora = entry_time.strftime('%d-%m-%Y %H:%M:%S')
    print("│" + f"{fecha_hora}".center(width) + "│")
    print("│" + "(NEGRITA)".center(width) + "│")
    print("│" + f"N° {ticket_number}".center(width) + "│")
    print("│" + "(NEGRITA)".center(width) + "│")

    # Patente (tamaño doble)
    print("│" + f"{license_plate}".center(width) + "│")
    print("│" + "(DOBLE - NEGRITA)".center(width) + "│")

    # Tipo de vehículo
    print("│" + f"{vehicle_type}".center(width) + "│")

    # Código QR (más pequeño)
    print("│" + "    ▄▄▄▄▄▄  ▄▄▄▄▄▄".center(width) + "│")
    print("│" + "    █    █  █    █".center(width) + "│")
    print("│" + "    █ ▀▀ █  █ ▀▀ █".center(width) + "│")
    print("│" + "    ▀▀▀▀▀▀  ▀▀▀▀▀▀".center(width) + "│")
    print("│" + "  [QR 50x50pt]".center(width) + "│")

    # Texto legal (sin espacios extra)
    print("│" + "─"*width + "│")
    print("│" + "La empresa no se".center(width) + "│")
    print("│" + "responsabiliza por robo o".center(width) + "│")
    print("│" + "dano de los vehiculos".center(width) + "│")
    print("│" + "estacionados en la playa".center(width) + "│")
    print("│" + "asi tampoco de los objetos".center(width) + "│")
    print("│" + "dejados en los mismos".center(width) + "│")

    # Footer
    print("│" + "www.rottec.ar".center(width) + "│")
    print("│" + "".center(width) + "│")

    print("└" + "─"*width + "┘")
    print("       [CORTE AUTOMÁTICO]")

    # Detalles técnicos
    print("\n" + "-"*50 + "\n")
    print("📐 ESPECIFICACIONES TÉCNICAS:")
    print("\n1. DIMENSIONES DEL PAPEL:")
    print("   • Ancho: 80mm (226.77 puntos a 72dpi)")
    print("   • Alto: ~90mm (254 puntos) ⭐ OPTIMIZADO")
    print("   • Compatible con: EPSON TM-T20, Star TSP100, Bixolon SRP-350")

    print("\n2. OPTIMIZACIONES APLICADAS:")
    print("   • Fuente: B (pequeña, ~25% más compacta que fuente A)")
    print("   • Espaciado entre líneas: Reducido (30 dots)")
    print("   • Espacios en blanco: Eliminados")
    print("   • QR: Tamaño 5 (50x50pt, más pequeño)")

    print("\n3. TAMAÑOS DE TEXTO:")
    print("   • Encabezado 'EMPRESA DEMO': Doble alto + negrita")
    print("   • Patente: Doble (ancho y alto) + negrita")
    print("   • Fecha/hora, N° ticket: Negrita")
    print("   • Resto: Fuente B (pequeña)")

    print("\n4. CÓDIGO QR:")
    print("   • Tamaño: 50x50 puntos (~17mm)")
    print("   • Nivel de corrección: L")
    print("   • Legible desde 20-30cm")

    print("\n5. FORMATO:")
    print("   • Protocolo: ESC/POS")
    print("   • Corte: Automático")
    print("   • Alineación: Centrado")

    print("\n6. SECCIONES DEL TICKET:")
    sections = [
        ("Encabezado", "~15mm", "Nombre y dirección"),
        ("Instrucciones", "~15mm", "Avisos importantes"),
        ("Datos ticket", "~18mm", "Fecha, N°, patente"),
        ("Código QR", "~20mm", "Para pago/consulta"),
        ("Legal + Footer", "~18mm", "Términos y web"),
        ("Margen", "~4mm", "Espacio de corte"),
    ]

    for section, height, desc in sections:
        print(f"   • {section:15} {height:8} - {desc}")

    print("\n" + "="*50)
    print(" AHORRO DE PAPEL: 57% vs versión original (211mm) ")
    print(" AHORRO DE PAPEL: 36% vs versión anterior (140mm) ")
    print("="*50 + "\n")


if __name__ == "__main__":
    preview_ticket()
