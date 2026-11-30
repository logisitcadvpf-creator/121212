"""
Script para generar PDF de ticket térmico
Simula lo que se imprime en la impresora térmica
"""
import os
import django
import sys
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
import qrcode
from io import BytesIO

# Configurar Django
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from apps.ticket.models import Ticket
from django.utils.timezone import localtime


def generate_ticket_pdf(ticket, output_file='ticket.pdf'):
    """
    Genera un PDF simulando el ticket térmico

    Args:
        ticket: Objeto Ticket
        output_file: Nombre del archivo PDF de salida
    """
    # Crear PDF con tamaño de ticket térmico (80mm de ancho)
    width = 80 * mm
    height = 297 * mm  # Altura variable

    c = canvas.Canvas(output_file, pagesize=(width, height))

    # Posición Y inicial (de arriba hacia abajo)
    y = height - 10 * mm

    # ========================================
    # ENCABEZADO
    # ========================================
    c.setFont("Helvetica", 8)
    c.drawCentredString(width / 2, y, "Bienvenidos a")
    y -= 5 * mm

    c.setFont("Helvetica-Bold", 12)
    c.drawCentredString(width / 2, y, "Empresa Demo")
    y -= 6 * mm

    c.setFont("Helvetica", 8)
    c.drawCentredString(width / 2, y, "Calle 123")
    y -= 8 * mm

    # Línea separadora
    c.line(5 * mm, y, width - 5 * mm, y)
    y -= 5 * mm

    # ========================================
    # INSTRUCCIONES
    # ========================================
    c.setFont("Helvetica", 7)
    c.drawCentredString(width / 2, y, "ABONE SU TICKET ANTES DE RETIRAR")
    y -= 4 * mm
    c.drawCentredString(width / 2, y, "EL VEHICULO, TOLERANCIA PARA")
    y -= 4 * mm
    c.drawCentredString(width / 2, y, "SALIR LUEGO DE ABONAR 10 MINUTOS")
    y -= 5 * mm

    # Línea separadora
    c.line(5 * mm, y, width - 5 * mm, y)
    y -= 8 * mm

    # ========================================
    # DATOS DEL TICKET
    # ========================================

    # Fecha y hora
    entry_time = localtime(ticket.entry_time)
    fecha_hora = entry_time.strftime('%d-%m-%Y %H:%M:%S')
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(width / 2, y, fecha_hora)
    y -= 8 * mm

    # Número de ticket (GRANDE)
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(width / 2, y, f"N° {ticket.ticket_number}")
    y -= 10 * mm

    # Patente (opcional, ahora comentado en el código original)
    # c.setFont("Helvetica", 10)
    # patente = ticket.license_plate or 'SIN PATENTE'
    # c.drawCentredString(width / 2, y, patente)
    # y -= 6 * mm

    # Tipo de vehículo (opcional, ahora comentado)
    # vehicle_type = ticket.vehicle_type.label if ticket.vehicle_type else 'N/A'
    # c.setFont("Helvetica", 8)
    # c.drawCentredString(width / 2, y, vehicle_type)
    # y -= 8 * mm

    # ========================================
    # CÓDIGO QR
    # ========================================
    qr_content = str(ticket.ticket_number)
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=3,
        border=2,
    )
    qr.add_data(qr_content)
    qr.make(fit=True)

    qr_img = qr.make_image(fill_color="black", back_color="white")
    qr_buffer = BytesIO()
    qr_img.save(qr_buffer, format='PNG')
    qr_buffer.seek(0)

    # Dibujar QR centrado
    qr_size = 30 * mm
    qr_x = (width - qr_size) / 2
    c.drawImage(ImageReader(qr_buffer), qr_x, y - qr_size, width=qr_size, height=qr_size)
    y -= qr_size + 8 * mm

    # ========================================
    # TEXTO LEGAL
    # ========================================
    c.setFont("Helvetica", 6)
    c.drawCentredString(width / 2, y, "La empresa no se responsabiliza")
    y -= 3 * mm
    c.drawCentredString(width / 2, y, "por robo o dano de los vehiculos")
    y -= 3 * mm
    c.drawCentredString(width / 2, y, "estacionados en la playa asi")
    y -= 3 * mm
    c.drawCentredString(width / 2, y, "tampoco de los objetos dejados")
    y -= 3 * mm
    c.drawCentredString(width / 2, y, "en los mismos")
    y -= 8 * mm

    # ========================================
    # FOOTER
    # ========================================
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(width / 2, y, "www.rottec.ar")

    # Guardar PDF
    c.save()
    print(f"✓ PDF generado: {output_file}")


def main():
    # Buscar ticket que termina en 001886
    try:
        tickets = Ticket.objects.filter(ticket_number__endswith='001886').order_by('-id')

        if not tickets.exists():
            print("✗ No se encontró ningún ticket que termine en 001886")
            return

        ticket = tickets.first()

        print(f"\n{'='*80}")
        print(f"TICKET ENCONTRADO: {ticket.ticket_number}")
        print(f"{'='*80}")
        print(f"ID: {ticket.id}")
        print(f"Número: {ticket.ticket_number}")
        print(f"Patente: {ticket.license_plate}")
        print(f"Estado: {ticket.status}")
        print(f"Tipo vehículo: {ticket.vehicle_type.label if ticket.vehicle_type else 'N/A'}")
        print(f"Entrada: {ticket.entry_time}")
        print(f"Salida: {ticket.exit_time or 'N/A'}")
        print(f"Monto total: ${ticket.total_amount or 0}")
        print(f"{'='*80}\n")

        # VERIFICACIÓN CRÍTICA
        if ticket.status == 'OPEN':
            print("⚠⚠⚠ ALERTA: Este ticket está ABIERTO (NO PAGADO) ⚠⚠⚠")
            print("❌ NO DEBERÍA ABRIR LA BARRERA")
            print("❌ Si la barrera se abrió, HAY UN BUG EN EL CÓDIGO")
        elif ticket.status == 'CLOSED':
            print("✓ Este ticket está CERRADO (PAGADO)")
            print("✓ DEBERÍA abrir la barrera")
        else:
            print(f"? Estado desconocido: {ticket.status}")

        print(f"\n{'='*80}")

        # Generar PDF
        output_file = f'ticket_{ticket.ticket_number}.pdf'
        generate_ticket_pdf(ticket, output_file)

        print(f"\n✓ PDF generado exitosamente: {output_file}")
        print(f"  Puedes transferir este archivo a tu celular para probarlo")

    except Exception as e:
        print(f"✗ Error: {e}")
        import traceback
        traceback.print_exc()


if __name__ == '__main__':
    main()
