"""
Generador de imagen visual del ticket térmico
==============================================
Crea una imagen JPG mostrando cómo se vería el ticket impreso
"""

import sys
import io
import os
from datetime import datetime
from PIL import Image, ImageDraw, ImageFont
import qrcode

# Forzar UTF-8 en Windows
if sys.platform == 'win32':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

# Configurar Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
import django
django.setup()

def generate_ticket_image():
    """Genera una imagen visual del ticket"""

    from django.utils import timezone

    # Datos de ejemplo
    ticket_data = {
        'ticket_number': '000123',
        'license_plate': 'ABC123',
        'entry_time': timezone.now(),
        'vehicle_type': 'Auto',
    }

    # Dimensiones del ticket (80mm de ancho a 203 DPI = 640 pixels)
    # 90mm de alto = 720 pixels
    width = 640
    height = 720

    # Crear imagen en blanco (papel térmico blanco)
    img = Image.new('RGB', (width, height), color='white')
    draw = ImageDraw.Draw(img)

    # Colores
    BLACK = (0, 0, 0)
    GRAY = (100, 100, 100)

    # Intentar cargar fuentes, si no usa default
    try:
        # Fuentes según disponibilidad del sistema
        font_small = ImageFont.truetype("arial.ttf", 16)
        font_normal = ImageFont.truetype("arial.ttf", 20)
        font_large = ImageFont.truetype("arialbd.ttf", 32)
        font_xlarge = ImageFont.truetype("arialbd.ttf", 48)
    except:
        # Si no encuentra Arial, usar fuente default
        font_small = ImageFont.load_default()
        font_normal = ImageFont.load_default()
        font_large = ImageFont.load_default()
        font_xlarge = ImageFont.load_default()

    y_position = 20

    # ========================================
    # ENCABEZADO
    # ========================================
    text = "Bienvenidos a"
    bbox = draw.textbbox((0, 0), text, font=font_normal)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_normal)
    y_position += 35

    # EMPRESA DEMO (grande y negrita)
    text = "EMPRESA DEMO"
    bbox = draw.textbbox((0, 0), text, font=font_large)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_large)
    y_position += 45

    # Dirección
    text = "Calle 123"
    bbox = draw.textbbox((0, 0), text, font=font_normal)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_normal)
    y_position += 35

    # Línea separadora
    draw.line([(50, y_position), (width - 50, y_position)], fill=GRAY, width=2)
    y_position += 15

    # ========================================
    # INSTRUCCIONES
    # ========================================
    instructions = [
        "ABONE SU TICKET ANTES DE",
        "RETIRAR EL VEHICULO,",
        "TOLERANCIA PARA SALIR",
        "LUEGO DE ABONAR 10 MINUTOS"
    ]

    for line in instructions:
        bbox = draw.textbbox((0, 0), line, font=font_small)
        text_width = bbox[2] - bbox[0]
        x = (width - text_width) // 2
        draw.text((x, y_position), line, fill=BLACK, font=font_small)
        y_position += 22

    # Línea separadora
    draw.line([(50, y_position), (width - 50, y_position)], fill=GRAY, width=2)
    y_position += 20

    # ========================================
    # DATOS DEL TICKET
    # ========================================

    # Fecha y hora
    fecha_hora = ticket_data['entry_time'].strftime('%d-%m-%Y %H:%M:%S')
    bbox = draw.textbbox((0, 0), fecha_hora, font=font_normal)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), fecha_hora, fill=BLACK, font=font_normal)
    y_position += 35

    # Número de ticket (negrita)
    text = f"N° {ticket_data['ticket_number']}"
    bbox = draw.textbbox((0, 0), text, font=font_large)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_large)
    y_position += 40

    # Patente (tamaño normal, sin negrita según tu configuración)
    text = ticket_data['license_plate']
    bbox = draw.textbbox((0, 0), text, font=font_normal)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_normal)
    y_position += 35

    # Tipo de vehículo
    text = ticket_data['vehicle_type']
    bbox = draw.textbbox((0, 0), text, font=font_normal)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_normal)
    y_position += 40

    # ========================================
    # CÓDIGO QR
    # ========================================

    # Generar QR con solo el número de ticket
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_L,
        box_size=5,
        border=2,
    )
    qr.add_data(ticket_data['ticket_number'])  # Solo el número
    qr.make(fit=True)

    qr_img = qr.make_image(fill_color="black", back_color="white")

    # Redimensionar QR a ~140x140 pixels
    qr_img = qr_img.resize((140, 140), Image.Resampling.LANCZOS)

    # Centrar y pegar QR en el ticket
    qr_x = (width - 140) // 2
    img.paste(qr_img, (qr_x, y_position))
    y_position += 160

    # ========================================
    # TEXTO LEGAL
    # ========================================

    # Línea separadora
    draw.line([(50, y_position), (width - 50, y_position)], fill=GRAY, width=2)
    y_position += 15

    legal_text = [
        "La empresa no se responsabiliza",
        "por robo o daño de los vehículos",
        "estacionados en la playa así",
        "tampoco de los objetos dejados",
        "en los mismos"
    ]

    for line in legal_text:
        bbox = draw.textbbox((0, 0), line, font=font_small)
        text_width = bbox[2] - bbox[0]
        x = (width - text_width) // 2
        draw.text((x, y_position), line, fill=GRAY, font=font_small)
        y_position += 20

    y_position += 10

    # ========================================
    # FOOTER
    # ========================================
    text = "www.rottec.ar"
    bbox = draw.textbbox((0, 0), text, font=font_normal)
    text_width = bbox[2] - bbox[0]
    x = (width - text_width) // 2
    draw.text((x, y_position), text, fill=BLACK, font=font_normal)

    # Guardar imagen
    output_file = 'ticket_preview.jpg'
    img.save(output_file, 'JPEG', quality=95)

    print(f"✓ Imagen generada: {output_file}")
    print(f"✓ Dimensiones: {width}x{height} pixels (80mm x 90mm a 203 DPI)")
    print(f"✓ QR contiene: {ticket_data['ticket_number']}")
    print()
    print("="*60)
    print(" VISTA PREVIA DEL TICKET ".center(60))
    print("="*60)
    print()
    print(f"Número de Ticket: {ticket_data['ticket_number']}")
    print(f"Patente: {ticket_data['license_plate']}")
    print(f"Fecha: {ticket_data['entry_time'].strftime('%d/%m/%Y %H:%M')}")
    print()
    print("El código QR contiene solo el número: 000123")
    print("Puede escanearse con cualquier lector de códigos QR")
    print()

if __name__ == '__main__':
    try:
        generate_ticket_image()
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
