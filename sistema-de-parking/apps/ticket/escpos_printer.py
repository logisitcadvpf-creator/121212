"""
Generador de comandos ESC/POS para impresoras térmicas
=======================================================

Genera comandos ESC/POS directos para impresoras térmicas sin necesidad de PDF.
Mucho más rápido y eficiente que generar PDFs.

Soporta:
- EPSON TM-T20, TM-T88
- Star TSP100, TSP650
- Bixolon SRP-350
- Y la mayoría de impresoras térmicas POS
"""

import qrcode
import logging
from io import BytesIO
from typing import Optional
from PIL import Image
from django.utils.timezone import localtime

logger = logging.getLogger(__name__)

# Defaults del contenido del ticket. Se usan SOLO como red de seguridad si no se
# puede leer ParkingSettings (BD caída / tabla inexistente). La fuente de verdad
# editable es el singleton ParkingSettings (panel /settings/ticket/).
DEFAULT_TICKET_HEADER = 'Bienvenidos a'
DEFAULT_TICKET_COMPANY = 'Empresa Demo'
DEFAULT_TICKET_INSTRUCTIONS = (
    'ABONE SU TICKET ANTES DE RETIRAR\n'
    'EL VEHICULO, TOLERANCIA PARA\n'
    'SALIR LUEGO DE ABONAR 15 MINUTOS'
)
# Ticket y factura compactos del autocobro: puntos de impresora por módulo del QR.
# 6 puntos (0,75 mm a 203 dpi) lo lee bien el lector del kiosco y el celular.
COMPACT_QR_MODULE_PX = 6

DEFAULT_TICKET_LEGAL = (
    'La empresa no se responsabiliza\n'
    'por robo o dano de los vehiculos\n'
    'estacionados en la playa asi\n'
    'tampoco de los objetos dejados\n'
    'en los mismos'
)


class ESCPOSTicketGenerator:
    """Generador de tickets en formato ESC/POS"""

    # Comandos ESC/POS estándar
    ESC = b'\x1b'
    GS = b'\x1d'

    # Comandos básicos
    INIT = ESC + b'@'  # Inicializar impresora
    CUT = GS + b'V\x00'  # Cortar papel

    # Unidad de movimiento vertical/horizontal fija a 203 dpi (1 dot = 1/203").
    # ESC 3 n (interlineado) avanza n × (unidad vertical), y esa unidad depende del
    # default de cada impresora. Sin fijarla, la misma cadena ESC/POS sale compacta
    # en las térmicas del pedestal (unidad 1/203") pero MUY LARGA en la SERFORCE TP57
    # (arranca con una unidad vertical más gruesa → cada línea avanza casi el doble).
    # Fijándola acá, el interlineado queda idéntico en toda impresora.
    SET_MOTION_UNIT = GS + b'P' + bytes([203, 203])

    # Alineación
    ALIGN_LEFT = ESC + b'a\x00'
    ALIGN_CENTER = ESC + b'a\x01'
    ALIGN_RIGHT = ESC + b'a\x02'

    # Tamaño de texto
    SIZE_NORMAL = GS + b'!\x00'
    SIZE_DOUBLE_HEIGHT = GS + b'!\x01'
    SIZE_DOUBLE_WIDTH = GS + b'!\x10'
    SIZE_DOUBLE = GS + b'!\x11'  # Ancho y alto doble
    SIZE_TRIPLE = GS + b'!\x22'  # Triple

    # Estilos
    BOLD_ON = ESC + b'E\x01'
    BOLD_OFF = ESC + b'E\x00'
    UNDERLINE_ON = ESC + b'-\x01'
    UNDERLINE_OFF = ESC + b'-\x00'

    # Fuentes alternativas (más pequeñas)
    FONT_A = ESC + b'M\x00'  # Fuente A (normal)
    FONT_B = ESC + b'M\x01'  # Fuente B (más pequeña, ~75% de A)

    # Espaciado entre líneas
    LINE_SPACING_DEFAULT = ESC + b'2'  # Espaciado por defecto
    LINE_SPACING_NARROW = ESC + b'3\x1e'  # Espaciado reducido (30 dots)
    LINE_SPACING_TIGHT = ESC + b'3\x18'  # Espaciado justo (24 dots): ticket y factura del autocobro
    LINE_SPACING_MEDIUM = ESC + b'3\x28'  # Espaciado medio (40 dots)
    LINE_SPACING_COMFORTABLE = ESC + b'3\x32'  # Espaciado cómodo (50 dots)

    # Saltos de línea
    LF = b'\n'

    @staticmethod
    def generate_ticket_escpos(ticket_data: dict, qr_size: int = 8, qr_pixel_size: int = 0, use_barcode: bool = False, normalize_motion: bool = False, compact: bool = False, wide: bool = False) -> bytes:
        """
        Genera comandos ESC/POS para un ticket de parking.

        wide=True (pedestal con impresora de 80 mm): fuente A (más grande),
        separadores de 48 columnas y 'N°' con el byte 0xF8 (° en CP437/CP850).
        Con False la salida es idéntica a la de siempre.

        Args:
            ticket_data: Dict con los datos del ticket.
            qr_size: (legacy) Tamaño módulo QR nativo 1-8. Solo se usa si qr_pixel_size=0.
            qr_pixel_size: Si > 0, usa impresión raster con este tamaño en píxeles.
                           Funciona en todas las impresoras. 0 = usar comando QR nativo.
            use_barcode: Si True, imprime código de barras CODE128 en lugar de QR.
            compact: Versión corta para el autocobro (menos papel): interlineado
                     angosto, sin líneas en blanco, QR y logo más chicos. Con False
                     (pedestal, caja) la salida es la de siempre.

        Returns:
            bytes: Comandos ESC/POS listos para enviar a impresora
        """
        commands = bytearray()

        # Inicializar impresora
        commands.extend(ESCPOSTicketGenerator.INIT)
        # Solo la CAJA (SERFORCE TP57) fija la unidad de movimiento a 203 dpi para que
        # el interlineado (ESC 3 n) no se estire. Los pedestales NO pasan por acá
        # (normalize_motion=False) y salen byte por byte idénticos a como estaban.
        if normalize_motion:
            commands.extend(ESCPOSTicketGenerator.SET_MOTION_UNIT)

        # Usar fuente pequeña y espaciado cómodo (evita superposición entre tickets)
        commands.extend(ESCPOSTicketGenerator.FONT_A if wide else ESCPOSTicketGenerator.FONT_B)
        sep = (b'-' * 48) if wide else b'--------------------------------'
        if compact:
            commands.extend(ESCPOSTicketGenerator.SET_MOTION_UNIT)
            commands.extend(ESCPOSTicketGenerator.LINE_SPACING_TIGHT)
        else:
            commands.extend(ESCPOSTicketGenerator.LINE_SPACING_COMFORTABLE)

        # ========================================
        # ENCABEZADO COMPACTO
        # ========================================
        def _enc(text):
            # ESC/POS térmico usa codepage latin-1; replace evita romper con acentos
            return str(text).encode('latin-1', errors='replace')

        def _blank():
            # Líneas en blanco de separación: el ticket compacto no las lleva
            if not compact:
                commands.extend(ESCPOSTicketGenerator.LF)

        _blank()  # Espacio inicial
        commands.extend(ESCPOSTicketGenerator.ALIGN_CENTER)

        # Logo (opcional): se imprime arriba de todo si hay uno cargado
        logo_path = ticket_data.get('logo_path')
        if logo_path:
            if compact:
                logo_cmds = ESCPOSTicketGenerator._generate_logo_raster_escpos(logo_path, max_width=240)
            else:
                logo_cmds = ESCPOSTicketGenerator._generate_logo_raster_escpos(logo_path)
            if logo_cmds:
                commands.extend(logo_cmds)
                _blank()

        header = ticket_data.get('header', DEFAULT_TICKET_HEADER)
        if header:
            commands.extend(_enc(header))
            commands.extend(ESCPOSTicketGenerator.LF)

        commands.extend(ESCPOSTicketGenerator.BOLD_ON)
        commands.extend(ESCPOSTicketGenerator.SIZE_DOUBLE)  # Tamaño doble (ancho y alto)
        commands.extend(_enc(ticket_data.get('company_name', DEFAULT_TICKET_COMPANY)))
        commands.extend(ESCPOSTicketGenerator.SIZE_NORMAL)  # Volver a tamaño normal
        commands.extend(ESCPOSTicketGenerator.BOLD_OFF)
        commands.extend(ESCPOSTicketGenerator.LF)

        address = ticket_data.get('address', '')
        if address:
            commands.extend(_enc(address))
            commands.extend(ESCPOSTicketGenerator.LF)
        _blank()  # Espacio después del encabezado

        # ========================================
        # LÍNEA SEPARADORA
        # ========================================
        commands.extend(sep)
        commands.extend(ESCPOSTicketGenerator.LF)

        # ========================================
        # INSTRUCCIONES (compactas)
        # ========================================
        instructions = ticket_data.get('instructions', DEFAULT_TICKET_INSTRUCTIONS)
        for line in str(instructions).splitlines():
            commands.extend(_enc(line))
            commands.extend(ESCPOSTicketGenerator.LF)
        commands.extend(sep)
        commands.extend(ESCPOSTicketGenerator.LF)
        _blank()  # Espacio después de instrucciones

        # ========================================
        # DATOS DEL TICKET (compactos)
        # ========================================

        # Fecha y hora
        commands.extend(ESCPOSTicketGenerator.BOLD_ON)
        entry_time = localtime(ticket_data['entry_time'])
        fecha_hora = entry_time.strftime('%d-%m-%Y %H:%M:%S').encode('utf-8')
        commands.extend(fecha_hora)
        commands.extend(ESCPOSTicketGenerator.BOLD_OFF)
        commands.extend(ESCPOSTicketGenerator.LF)

        # Número de ticket
        commands.extend(ESCPOSTicketGenerator.BOLD_ON)
        commands.extend(ESCPOSTicketGenerator.SIZE_DOUBLE)
        if wide:
            ticket_num = b'N' + bytes([0xF8]) + b' ' + str(ticket_data['ticket_number']).encode('ascii', errors='replace')
        else:
            ticket_num = f"N° {ticket_data['ticket_number']}".encode('utf-8')
        commands.extend(ticket_num)
        commands.extend(ESCPOSTicketGenerator.SIZE_NORMAL) 
        commands.extend(ESCPOSTicketGenerator.BOLD_OFF)
        commands.extend(ESCPOSTicketGenerator.LF)

        # Ticket ya pagado (copia que imprime el autocobro después del pago)
        paid_text = ticket_data.get('paid_text')
        if paid_text:
            commands.extend(ESCPOSTicketGenerator.BOLD_ON)
            commands.extend(_enc(paid_text))
            commands.extend(ESCPOSTicketGenerator.BOLD_OFF)
            commands.extend(ESCPOSTicketGenerator.LF)

        # Patente (destacada)
        # commands.extend(ESCPOSTicketGenerator.BOLD_ON)
        commands.extend(ESCPOSTicketGenerator.SIZE_NORMAL)
        # patente = ticket_data['license_plate'].encode('utf-8')
        # commands.extend(patente)
        commands.extend(ESCPOSTicketGenerator.SIZE_NORMAL)
        commands.extend(ESCPOSTicketGenerator.BOLD_OFF)
        _blank()

        # Tipo de vehículo
        # vehicle_type = ticket_data.get('vehicle_type', 'N/A').encode('utf-8')
        # commands.extend(vehicle_type)
        _blank()
        _blank()  # Espacio antes del QR

        # ========================================
        # CÓDIGO QR o BARCODE
        # ========================================
        if 'qr_url' in ticket_data:
            if use_barcode:
                code_data = ESCPOSTicketGenerator._generate_barcode_escpos(ticket_data['qr_url'])
            elif compact:
                code_data = ESCPOSTicketGenerator._generate_qr_raster_escpos(ticket_data['qr_url'], module_px=COMPACT_QR_MODULE_PX)
            elif qr_pixel_size > 0:
                code_data = ESCPOSTicketGenerator._generate_qr_raster_escpos(ticket_data['qr_url'], pixel_size=qr_pixel_size)
            else:
                code_data = ESCPOSTicketGenerator._generate_qr_escpos(ticket_data['qr_url'], size=qr_size)
            if code_data:
                commands.extend(code_data)

        # ========================================
        # TEXTO LEGAL (compacto)
        # ========================================
        _blank()  # Espacio después del QR
        legal_text = ticket_data.get('legal_text', DEFAULT_TICKET_LEGAL)
        for line in str(legal_text).splitlines():
            commands.extend(_enc(line))
            commands.extend(ESCPOSTicketGenerator.LF)
        _blank()  # Espacio antes del footer

        # ========================================
        # FOOTER
        # ========================================
        footer = ticket_data.get('footer', '')
        if footer:
            commands.extend(ESCPOSTicketGenerator.SIZE_DOUBLE_HEIGHT)  # Tamaño más grande
            commands.extend(ESCPOSTicketGenerator.BOLD_ON)
            commands.extend(_enc(footer))
            commands.extend(ESCPOSTicketGenerator.BOLD_OFF)
            commands.extend(ESCPOSTicketGenerator.SIZE_NORMAL)
            commands.extend(ESCPOSTicketGenerator.LF)
        # Más espacio para evitar corte prematuro (el compacto, con interlineado
        # angosto, necesita menos papel en blanco antes del corte)
        for _ in range(4 if compact else 5):
            commands.extend(ESCPOSTicketGenerator.LF)

        # Cortar papel
        commands.extend(ESCPOSTicketGenerator.CUT)

        return bytes(commands)

    @staticmethod
    def _generate_barcode_escpos(content: str, bar_height: int = 200, module_size: int = 3) -> Optional[bytes]:
        """
        Genera código de barras CODE128B como imagen raster (GS v 0).
        Compatible con cualquier impresora que soporte gráficos raster.

        Args:
            content: Contenido a codificar (número de ticket).
            bar_height: Alto del barcode en píxeles.
            module_size: Ancho de 1 módulo en píxeles (3 = legible, 4 = más grueso).

        Returns:
            bytes: Comandos ESC/POS raster o None si falla.
        """
        try:
            # Tabla de patrones CODE128 (valores 0-106).
            # Cada string: anchos de elementos alternando Barra/Espacio.
            # Símbolos regulares: 6 elementos (BSBSBS), 11 módulos total.
            # Stop (106): 7 elementos (BSBSBSB), 13 módulos total.
            C128 = [
                '212222','222122','222221','121223','121322','131222','122213',
                '122312','132212','221213','221312','231212','112232','122132',
                '122231','113222','123122','123221','223211','221132','221231',
                '213212','223112','312131','311222','321122','321221','312212',
                '322112','322211','212123','212321','232121','111323','131123',
                '131321','112313','132113','132311','211313','231113','231311',
                '112133','112331','132131','113123','113321','133121','313121',
                '211331','231131','213113','213311','213131','311123','311321',
                '331121','312113','312311','332111','314111','221411','431111',
                '111224','111422','121124','121421','141122','141221','112214',
                '112412','122114','122411','142112','142211','241211','221114',
                '413111','241112','134111','111242','121142','121241','114212',
                '124112','124211','411212','421112','421211','212141','214121',
                '412121','111143','111341','131141','114113','114311','411113',
                '411311','113141','114131','311141','411131','211412','211214',
                '211232','2331112',
            ]
            START_B = 104  # Start Code B
            STOP    = 106  # Stop

            # Convertir contenido a valores CODE128B (ASCII 32-127 → 0-95)
            data_values = []
            for ch in content.upper():
                v = ord(ch) - 32
                if not (0 <= v <= 95):
                    raise ValueError(f"Carácter '{ch}' fuera del rango CODE128B")
                data_values.append(v)

            # Checksum
            check = START_B
            for i, v in enumerate(data_values):
                check += v * (i + 1)
            check %= 103

            # Secuencia de símbolos: START + datos + check + STOP
            symbols = [START_B] + data_values + [check, STOP]

            # Construir lista de píxeles (True=negro, False=blanco)
            quiet = 10 * module_size  # zona silenciosa en píxeles
            bar_pixels = [False] * quiet

            for sym_val in symbols:
                pattern = C128[sym_val]
                for elem_idx, w_char in enumerate(pattern):
                    w = int(w_char)
                    is_bar = (elem_idx % 2 == 0)  # índices pares = barra
                    bar_pixels.extend([is_bar] * (w * module_size))

            bar_pixels.extend([False] * quiet)

            img_width = len(bar_pixels)
            img = Image.new('1', (img_width, bar_height), 1)  # fondo blanco
            pix = img.load()
            for x, is_dark in enumerate(bar_pixels):
                if is_dark:
                    for y in range(bar_height):
                        pix[x, y] = 0  # negro

            # Raster ESC/POS (GS v 0) — igual que QR raster
            width_bytes = (img_width + 7) // 8
            paper_dots  = 576  # 80 mm a 203 DPI
            left_pad    = max(0, (paper_dots - img_width) // 2 // 8)
            total_w     = left_pad + width_bytes

            commands = bytearray()
            # ALIGN_LEFT para el raster: evita que el printer aplique un offset
            # extra de centrado que se suma al left_pad manual y desplaza a la derecha.
            commands.extend(ESCPOSTicketGenerator.ALIGN_LEFT)
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'v\x30\x00')
            commands.extend(bytes([
                total_w & 0xFF, (total_w >> 8) & 0xFF,
                bar_height & 0xFF, (bar_height >> 8) & 0xFF,
            ]))

            for y in range(bar_height):
                commands.extend(b'\x00' * left_pad)
                for bx in range(width_bytes):
                    byte = 0
                    for bit in range(8):
                        x_pos = bx * 8 + bit
                        if x_pos < img_width and pix[x_pos, y] == 0:
                            byte |= (0x80 >> bit)
                    commands.extend(bytes([byte]))

            # Texto legible debajo (vuelve a center para el HRI)
            commands.extend(ESCPOSTicketGenerator.LF)
            commands.extend(ESCPOSTicketGenerator.ALIGN_CENTER)
            commands.extend(content.encode('ascii', errors='ignore'))
            commands.extend(ESCPOSTicketGenerator.LF)
            commands.extend(ESCPOSTicketGenerator.LF)

            return bytes(commands)

        except Exception as e:
            logger.error(f"Error generando barcode raster ESC/POS: {e}", exc_info=True)
            return None

    @staticmethod
    def _generate_qr_raster_escpos(qr_content: str, pixel_size: int = 200, module_px: int = 0) -> Optional[bytes]:
        """
        Genera QR como imagen raster (GS v 0) compatible con todas las impresoras.

        Args:
            qr_content: Contenido a codificar en el QR.
            pixel_size: Tamaño del QR en píxeles (ej: 168 ≈ size=8 nativo, 300 ≈ doble).
            module_px: Si > 0, ignora pixel_size y usa este tamaño por módulo
                       (cuadradito) del QR: el QR queda del tamaño justo para su
                       contenido y sin módulos deformados por el escalado.

        Returns:
            bytes: Comandos ESC/POS raster o None si falla.
        """
        try:
            commands = bytearray()
            commands.extend(ESCPOSTicketGenerator.ALIGN_CENTER)

            # Generar QR como imagen PIL 1-bit
            qr = qrcode.QRCode(
                version=1,
                error_correction=qrcode.constants.ERROR_CORRECT_L,
                box_size=10,
                border=2,
            )
            qr.add_data(qr_content)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white").convert('1', dither=0)
            if module_px > 0:
                pixel_size = (qr.modules_count + 2 * qr.border) * module_px
            img = img.resize((pixel_size, pixel_size), Image.NEAREST)

            width_bytes = (pixel_size + 7) // 8
            height = pixel_size

            # ALIGN_CENTER se encarga del centrado; no agregar left_pad manual
            # (left_pad + ALIGN_CENTER producía doble offset → QR descentrado)
            xL = width_bytes & 0xFF
            xH = (width_bytes >> 8) & 0xFF
            yL = height & 0xFF
            yH = (height >> 8) & 0xFF

            # GS v 0 — impresión raster normal
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'v\x30\x00')
            commands.extend(bytes([xL, xH, yL, yH]))

            pixels = img.load()
            for y in range(height):
                for bx in range(width_bytes):
                    byte = 0
                    for bit in range(8):
                        x = bx * 8 + bit
                        if x < pixel_size and pixels[x, y] == 0:
                            byte |= (0x80 >> bit)
                    commands.extend(bytes([byte]))

            commands.extend(ESCPOSTicketGenerator.LF)
            return bytes(commands)

        except Exception as e:
            logger.error(f"Error generando QR raster ESC/POS: {e}")
            return None

    @staticmethod
    def _generate_logo_raster_escpos(image_path, max_width: int = 384, threshold: int = 190) -> Optional[bytes]:
        """
        Genera el logo del parking como imagen raster (GS v 0) centrada.

        Args:
            image_path: Ruta en disco del logo (ParkingSettings.logo.path).
            max_width: Ancho máximo en píxeles (se respeta el aspecto). 384 es
                       seguro para 58 y 80 mm; en 80 mm queda centrado.
            threshold: Umbral 0-255 para binarizar. Píxeles más oscuros → negro
                       sólido; más claros → blanco. Subir = menos negro.

        Returns:
            bytes: Comandos ESC/POS raster o None si falla / no hay logo.
        """
        try:
            img = Image.open(image_path)

            # Aplanar transparencia sobre blanco (logos PNG suelen tener alfa)
            if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
                img = img.convert('RGBA')
                bg = Image.new('RGBA', img.size, (255, 255, 255, 255))
                bg.alpha_composite(img)
                img = bg.convert('L')
            else:
                img = img.convert('L')

            # Redimensionar manteniendo aspecto si excede el ancho máximo
            w, h = img.size
            if w > max_width:
                h = max(1, int(h * max_width / w))
                w = max_width
                img = img.resize((w, h), Image.LANCZOS)

            # El ancho debe ser múltiplo de 8 para empaquetar en bytes → padding blanco
            width_bytes = (w + 7) // 8
            padded_w = width_bytes * 8
            if padded_w != w:
                canvas = Image.new('L', (padded_w, h), 255)
                canvas.paste(img, (0, 0))
                img = canvas

            # Binarizar con UMBRAL FIJO (sin dithering). El dithering Floyd-Steinberg
            # rompe los trazos de un logo de líneas en puntitos dispersos (sale
            # "granulado" en la impresora térmica). Un threshold da líneas negras
            # sólidas y limpias, como el logo original.
            img = img.point(lambda p: 0 if p < threshold else 255, mode='1')
            pixels = img.load()

            commands = bytearray()
            commands.extend(ESCPOSTicketGenerator.ALIGN_CENTER)
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'v\x30\x00')
            commands.extend(bytes([
                width_bytes & 0xFF, (width_bytes >> 8) & 0xFF,
                h & 0xFF, (h >> 8) & 0xFF,
            ]))
            for y in range(h):
                for bx in range(width_bytes):
                    byte = 0
                    for bit in range(8):
                        x = bx * 8 + bit
                        if pixels[x, y] == 0:  # negro
                            byte |= (0x80 >> bit)
                    commands.extend(bytes([byte]))
            commands.extend(ESCPOSTicketGenerator.LF)
            return bytes(commands)

        except Exception as e:
            logger.error(f"Error generando logo raster ESC/POS: {e}", exc_info=True)
            return None

    @staticmethod
    def _generate_qr_escpos(qr_url: str, size: int = 6) -> Optional[bytes]:
        """
        Genera comando ESC/POS para imprimir código QR

        Args:
            qr_url: URL a codificar en el QR
            size: Tamaño del QR (1-16). Rango estándar 1-8; algunos modelos soportan hasta 16.

        Returns:
            bytes: Comandos ESC/POS para QR o None si falla
        """
        try:
            commands = bytearray()

            # Centrar QR
            commands.extend(ESCPOSTicketGenerator.ALIGN_CENTER)

            # Comando para QR Code (modelo 2, compatible con mayoría de impresoras)
            # Formato: GS ( k pL pH cn fn n [datos]

            # Configurar modelo QR (modelo 2)
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'(k\x04\x00\x31\x41\x32\x00')  # Seleccionar modelo 2

            # Configurar tamaño del módulo (1-8)
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'(k\x03\x00\x31\x43')
            commands.extend(bytes([min(max(size, 1), 16)]))  # Tamaño 1-16 (estándar hasta 8, extendido hasta 16)

            # Configurar nivel de corrección de error (L=48, M=49, Q=50, H=51)
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'(k\x03\x00\x31\x45\x30')  # Nivel L (bajo, más datos)

            # Almacenar datos del QR
            qr_bytes = qr_url.encode('utf-8')
            data_len = len(qr_bytes) + 3
            pL = data_len & 0xFF
            pH = (data_len >> 8) & 0xFF

            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'(k')
            commands.extend(bytes([pL, pH]))
            commands.extend(b'\x31\x50\x30')
            commands.extend(qr_bytes)

            # Imprimir QR
            commands.extend(ESCPOSTicketGenerator.GS)
            commands.extend(b'(k\x03\x00\x31\x51\x30')

            commands.extend(ESCPOSTicketGenerator.LF)

            return bytes(commands)

        except Exception as e:
            logger.error(f"Error generando QR ESC/POS: {e}")
            return None


def generate_ticket_escpos(ticket, qr_size: int = 8, qr_pixel_size: int = None, use_barcode: bool = None, normalize_motion: bool = False, compact: bool = False) -> bytes:
    """
    Wrapper para generar comandos ESC/POS desde un objeto Ticket de Django.

    Los textos del ticket (encabezado, nombre, dirección, instrucciones, legal,
    pie) y el tipo de código salen de ParkingSettings (panel /settings/ticket/),
    con fallback a defaults si la BD no está disponible.

    Args:
        ticket: Objeto Ticket del modelo Django.
        qr_size: Tamaño módulo QR nativo (1-8). Solo se usa si qr_pixel_size=0.
        qr_pixel_size: Tamaño del QR raster en píxeles. None (default) = usar
                       settings.TICKET_QR_PIXEL_SIZE (raster, recomendado). 0 =
                       forzar QR nativo de la impresora (legacy, a veces falla).
        use_barcode: None (default) = decide ParkingSettings.ticket_code_type.
                     True = fuerza barcode CODE128; False = fuerza QR.
        normalize_motion: False (default, PEDESTAL/terminal) = salida idéntica a
                     siempre. True = fija la unidad de movimiento (GS P) para la
                     CAJA (SERFORCE TP57). Usar generate_ticket_escpos_caja().
        compact: True = versión corta del autocobro. Si el ticket ya está pagado
                     (CLOSED), agrega la hora del pago.

    Returns:
        bytes: Comandos ESC/POS
    """
    # Config del parking (singleton). Fallback resiliente: si la tabla/BD no está
    # disponible, cfg=None y se usan los defaults del módulo.
    cfg = None
    try:
        from apps.settings.models import ParkingSettings
        cfg = ParkingSettings.load()
    except Exception:
        cfg = None

    # Tipo de código: override explícito del caller gana; si None, decide la config.
    show_code = True
    if use_barcode is None:
        code_type = (getattr(cfg, 'ticket_code_type', None) or 'QR')
        use_barcode = (code_type == 'BARCODE')
        show_code = (code_type != 'NONE')

    # Por defecto, imprimir el QR como imagen raster (bitmap) en vez del comando QR
    # nativo de la impresora, que en algunos modelos no se renderiza.
    from django.conf import settings
    # Ticket ancho (80 mm): solo el del pedestal, ni caja ni autocobro.
    wide = bool(getattr(settings, 'TICKET_PEDESTAL_80MM', False)) and not compact and not normalize_motion
    if qr_pixel_size is None and not use_barcode:
        qr_pixel_size = int(getattr(settings, 'TICKET_QR_PIXEL_SIZE', 320))
        if wide:
            qr_pixel_size = int(getattr(settings, 'TICKET_PEDESTAL_QR_PIXEL_SIZE', qr_pixel_size))
    elif qr_pixel_size is None:
        qr_pixel_size = 0

    # QR encode full ticket_number; barcode encode solo el ID secuencial (6 dígitos mín.)
    # Esto permite barras más gruesas en el barcode (menos chars → module_size mayor).
    qr_content = str(ticket.ticket_number)
    barcode_content = f"{ticket.id:06d}"

    def _txt(attr, default):
        val = getattr(cfg, attr, None)
        return val if val not in (None, '') else default

    # Logo (opcional): ruta en disco si hay uno cargado en ParkingSettings
    logo_path = None
    try:
        if cfg and getattr(cfg, 'logo', None):
            logo_path = cfg.logo.path
    except Exception:
        logo_path = None

    ticket_data = {
        'ticket_number': ticket.ticket_number,
        'license_plate': ticket.license_plate or 'SIN PATENTE',
        'entry_time': ticket.entry_time,
        'vehicle_type': ticket.vehicle_type.label if ticket.vehicle_type else 'N/A',
        'logo_path': logo_path,
        'header': _txt('ticket_header', DEFAULT_TICKET_HEADER),
        'company_name': _txt('parking_name', DEFAULT_TICKET_COMPANY),
        'address': _txt('parking_address', ''),
        'instructions': _txt('ticket_instructions', DEFAULT_TICKET_INSTRUCTIONS),
        'legal_text': _txt('ticket_legal_text', DEFAULT_TICKET_LEGAL),
        'footer': _txt('ticket_footer', ''),
    }
    if show_code:
        ticket_data['qr_url'] = barcode_content if use_barcode else qr_content
    if compact and ticket.status == 'CLOSED' and ticket.exit_time:
        ticket_data['paid_text'] = f"PAGADO {localtime(ticket.exit_time).strftime('%d-%m-%Y %H:%M')}"
    elif ticket.status == 'ANULADO':
        cuando = ticket.voided_at or ticket.exit_time
        ticket_data['paid_text'] = f"ANULADO {localtime(cuando).strftime('%d-%m-%Y %H:%M')}" if cuando else "ANULADO"

    return ESCPOSTicketGenerator.generate_ticket_escpos(ticket_data, qr_size=qr_size, qr_pixel_size=qr_pixel_size, use_barcode=use_barcode, normalize_motion=normalize_motion, compact=compact, wide=wide)


def generate_ticket_escpos_caja(ticket, qr_size: int = 8, qr_pixel_size: int = None, use_barcode: bool = None) -> bytes:
    """
    Variante del ticket de parking EXCLUSIVA para la CAJA (CAJA_01, impresora
    SERFORCE TP57).

    Es idéntica a generate_ticket_escpos() salvo que fija la unidad de movimiento
    (GS P 203 dpi) para que el interlineado no se estire en la TP57. Los pedestales
    y la terminal de self-checkout siguen usando generate_ticket_escpos() y salen
    byte por byte iguales a como estaban — este cambio no los toca.
    """
    return generate_ticket_escpos(
        ticket,
        qr_size=qr_size,
        qr_pixel_size=qr_pixel_size,
        use_barcode=use_barcode,
        normalize_motion=True,
    )
