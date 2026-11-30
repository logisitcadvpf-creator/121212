"""
Generador ESC/POS para comprobantes fiscales (Tique / Factura)
==============================================================

Mismo formato que los tickets de estacionamiento pero con datos fiscales AFIP.
Reutiliza ESCPOSTicketGenerator._generate_qr_raster_escpos() para el QR AFIP.
"""

import logging
from typing import Optional
from django.conf import settings

from apps.ticket.escpos_printer import ESCPOSTicketGenerator, COMPACT_QR_MODULE_PX

logger = logging.getLogger(__name__)

# Constantes ESC/POS (alias para legibilidad)
_G = ESCPOSTicketGenerator
ESC = _G.ESC
GS  = _G.GS
INIT = _G.INIT
CUT  = _G.CUT
SET_MOTION_UNIT = _G.SET_MOTION_UNIT
ALIGN_LEFT   = _G.ALIGN_LEFT
ALIGN_CENTER = _G.ALIGN_CENTER
ALIGN_RIGHT  = _G.ALIGN_RIGHT
SIZE_NORMAL       = _G.SIZE_NORMAL
SIZE_DOUBLE       = _G.SIZE_DOUBLE
SIZE_DOUBLE_WIDTH = _G.SIZE_DOUBLE_WIDTH
BOLD_ON  = _G.BOLD_ON
BOLD_OFF = _G.BOLD_OFF
FONT_A = _G.FONT_A
FONT_B = _G.FONT_B
LINE_SPACING_COMFORTABLE = _G.LINE_SPACING_COMFORTABLE
LINE_SPACING_NARROW = _G.LINE_SPACING_NARROW
LF = _G.LF

# Mapa tipo de comprobante → texto impreso
CBTE_TIPO_PRINT = {
    83: 'TIQUE',
    11: 'TIQUE FACTURA A',
    6:  'FACTURA B',
    1:  'FACTURA A',
    8:  'NOTA DE CREDITO B',
    3:  'NOTA DE CREDITO A',
}

# Mapa tipo de comprobante → código de 3 dígitos impreso
CBTE_TIPO_COD = {
    83: '083',
    11: '011',
    6:  '006',
    1:  '001',
    8:  '008',
    3:  '003',
}

# Mapa doc_tipo → receptor_label (condición fiscal del receptor)
RECEPTOR_LABEL = {
    99: 'A CONSUMIDOR FINAL',
    80: 'RESPONSABLE INSCRIPTO',
    86: 'RESPONSABLE INSCRIPTO',
    96: 'CONSUMIDOR FINAL',
    87: 'CONSUMIDOR FINAL',
}

PAPER_WIDTH = 32  # columnas para 80mm con FONT_B


def _fmt_amount(amount_str: str) -> str:
    """Formatea monto a formato argentino: '$10.000,00'.
    Acepta tanto formato inglés ('10,000.00') como argentino ('10.000,00') o plano ('10000.00').
    """
    try:
        s = str(amount_str).strip()
        # Normalizar a punto decimal para float()
        if ',' in s and '.' in s:
            if s.rfind(',') > s.rfind('.'):
                # Formato AR: "10.000,50" → "10000.50"
                s = s.replace('.', '').replace(',', '.')
            else:
                # Formato EN: "10,000.50" → "10000.50"
                s = s.replace(',', '')
        elif ',' in s:
            # Solo coma → decimal AR: "960,36" → "960.36"
            s = s.replace(',', '.')
        val = float(s)
        return f'${val:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    except Exception:
        return f'${amount_str}'


def _line_two_col(left: str, right: str, width: int = PAPER_WIDTH) -> bytes:
    """Genera línea izquierda + derecha, con padding entre medio."""
    right_stripped = right
    space = width - len(left) - len(right_stripped)
    if space < 1:
        space = 1
    return (left + ' ' * space + right_stripped).encode('latin-1', errors='replace')


class ESCPOSInvoiceGenerator:
    """Genera comandos ESC/POS para comprobantes fiscales."""

    @staticmethod
    def generate(invoice_data: dict, compact: bool = False) -> bytes:
        """
        Genera bytes ESC/POS para imprimir un comprobante fiscal.

        compact=True: versión corta del autocobro (QR AFIP más chico y sin
        líneas en blanco). Con False (caja) la salida es la de siempre.

        invoice_data keys:
            cbte_tipo       int   83/11/6/1
            pv              int   punto de venta
            number          int   número de comprobante
            doc_tipo        int   99=CF, 80=CUIT, etc.
            doc_nro         str
            customer_name   str   (vacío para CF)
            items           list  [{"description": str, "amount": str}]
            total           str   importe total
            payment_method  str   EFECTIVO/TARJETA/etc.
            cae             str
            cae_expiry      str   'DD/MM/YYYY' (opcional)
            date            str   'DD/MM/YYYY'
            time            str   'HH:MM:SS'
            cashier_name    str
            qr_url          str   URL completa para QR AFIP
        """
        cmds = bytearray()

        # — Init —
        cmds.extend(INIT)
        # Fijar unidad de movimiento a 203 dpi: sin esto, el interlineado (ESC 3 n)
        # sale MUY LARGO en la SERFORCE TP57 (misma causa que el ticket de parking).
        cmds.extend(SET_MOTION_UNIT)
        cmds.extend(FONT_B)
        # Interlineado compacto (30 dots) para la factura: tiene muchas líneas de
        # encabezado y con COMFORTABLE (50) quedaba casi a doble espacio en la TP57.
        if compact:
            cmds.extend(_G.LINE_SPACING_TIGHT)
        else:
            cmds.extend(LINE_SPACING_NARROW)
            cmds.extend(LF)

        # ── ENCABEZADO EMISOR ──────────────────────────────────────────
        cmds.extend(ALIGN_CENTER)

        company = _cfg('BILLING_COMPANY_NAME', 'EMPRESA DEMO')
        owner   = _cfg('BILLING_OWNER_NAME',   'TITULAR DEMO')
        cuit    = _cfg('AFIP_CUIT',            '').replace('-', '')
        cuit_fmt = f'{cuit[:2]}-{cuit[2:10]}-{cuit[10:]}' if len(cuit) == 11 else cuit
        ing_brutos = _cfg('BILLING_ING_BRUTOS', '000000-00')
        address  = _cfg('BILLING_ADDRESS',  'CALLE 123 - CP.1000')
        city     = _cfg('BILLING_CITY',     'C.A.B.A.')
        start_dt = _cfg('BILLING_START_DATE', '01/01/2020')
        iva_cond = _cfg('BILLING_IVA_CONDITION', 'IVA RESPONSABLE INSCRIPTO')

        cmds.extend(BOLD_ON)
        cmds.extend(SIZE_DOUBLE_WIDTH)
        cmds.extend(company.encode('latin-1', errors='replace'))
        cmds.extend(SIZE_NORMAL)
        cmds.extend(BOLD_OFF)
        cmds.extend(LF)

        # Resto del emisor a la izquierda y compacto (como el comprobante viejo)
        cmds.extend(ALIGN_LEFT)
        cmds.extend(owner.encode('latin-1', errors='replace'))
        cmds.extend(LF)
        cmds.extend(f'CUIT Nro.: {cuit_fmt}'.encode('latin-1', errors='replace'))
        cmds.extend(LF)
        cmds.extend(f'Ing. Brutos {ing_brutos}'.encode('latin-1', errors='replace'))
        cmds.extend(LF)
        cmds.extend(f'Direcci\xf3n: {address}'.encode('latin-1', errors='replace'))
        cmds.extend(LF)
        cmds.extend(city.encode('latin-1', errors='replace'))
        cmds.extend(LF)
        cmds.extend(f'Inicio de Actividades: {start_dt}'.encode('latin-1', errors='replace'))
        cmds.extend(LF)
        cmds.extend(iva_cond.encode('latin-1', errors='replace'))
        cmds.extend(LF)

        # Receptor con identificación
        doc_tipo = invoice_data.get('doc_tipo', 99)
        imp_op_ex = float(invoice_data.get('imp_op_ex', '0') or '0')
        doc_nro = invoice_data.get('doc_nro', '0')
        customer_name = invoice_data.get('customer_name', '')
        if doc_tipo != 99 and doc_nro and doc_nro != '0':
            if customer_name:
                cmds.extend(customer_name.encode('latin-1', errors='replace'))
                cmds.extend(LF)
            cuit_raw = doc_nro.replace('-', '')
            cuit_fmt = f'{cuit_raw[:2]}-{cuit_raw[2:10]}-{cuit_raw[10]}' if len(cuit_raw) == 11 else doc_nro
            cmds.extend(f'CUIT Nro.: {cuit_fmt}'.encode('latin-1', errors='replace'))
            cmds.extend(LF)
            if imp_op_ex > 0:
                cmds.extend(b'IVA EXENTO')
                cmds.extend(LF)
        else:
            receptor_label = RECEPTOR_LABEL.get(doc_tipo, 'CONSUMIDOR FINAL')
            cmds.extend(receptor_label.encode('latin-1', errors='replace'))
            cmds.extend(LF)
            # Mostrar IVA EXENTO también para consumidor final si aplica
            if imp_op_ex > 0:
                cmds.extend(b'IVA EXENTO')
                cmds.extend(LF)

        cmds.extend(b'--------------------------------')
        cmds.extend(LF)

        # ── TIPO Y NÚMERO DE COMPROBANTE ──────────────────────────────
        cbte_tipo = invoice_data.get('cbte_tipo', 83)
        cbte_cod  = CBTE_TIPO_COD.get(cbte_tipo, str(cbte_tipo).zfill(3))
        cbte_name = CBTE_TIPO_PRINT.get(cbte_tipo, str(cbte_tipo))

        cmds.extend(ALIGN_LEFT)
        cmds.extend(f'C\xf3d. {cbte_cod} - {cbte_name}'.encode('latin-1', errors='replace'))
        cmds.extend(LF)

        pv     = invoice_data.get('pv', 0)
        number = invoice_data.get('number', 0)
        cmds.extend(f'P.V. Nro. {pv:05d} - Nro. T. {number:08d}'.encode('latin-1', errors='replace'))
        cmds.extend(LF)  # Un solo salto antes de Fecha (evita el hueco grande)

        # Comprobante asociado (notas de crédito)
        asociado = invoice_data.get('comprobante_asociado', '')
        if asociado:
            cmds.extend(f'Comp. Asoc: {asociado}'.encode('latin-1', errors='replace'))
            cmds.extend(LF)

        # ── FECHA / ÍTEMS / TOTAL / PAGO (letra chica, a la izquierda) ──
        cmds.extend(ALIGN_LEFT)

        date_str = invoice_data.get('date', '')
        time_str = invoice_data.get('time', '')
        date_line = f'Fecha {date_str}'
        time_part = f'Hora {time_str}'
        space = PAPER_WIDTH - len(date_line) - len(time_part)
        if space < 1:
            space = 1
        cmds.extend(ALIGN_LEFT)
        cmds.extend((date_line + ' ' * space + time_part).encode('latin-1', errors='replace'))
        cmds.extend(LF)

        cmds.extend(b'--------------------------------')
        cmds.extend(LF)

        # ── ÍTEMS ─────────────────────────────────────────────────────
        cbte_tipo = invoice_data.get('cbte_tipo', 6)
        items = invoice_data.get('items', [])
        for item in items:
            # Descripción completa (con el N° de ticket entero): se parte en renglones del
            # ancho del papel y el importe va a la derecha del último (o en uno propio).
            import textwrap
            desc   = str(item.get('description', ''))
            amount = _fmt_amount(str(item.get('amount', '0')))
            renglones = textwrap.wrap(desc, PAPER_WIDTH) or ['']
            ultimo = renglones.pop()
            for r in renglones:
                cmds.extend(r.encode('latin-1', errors='replace'))
                cmds.extend(LF)
            if len(ultimo) + 1 + len(amount) > PAPER_WIDTH:
                cmds.extend(ultimo.encode('latin-1', errors='replace'))
                cmds.extend(LF)
                ultimo = ''
            space_item = max(1, PAPER_WIDTH - len(ultimo) - len(amount))
            cmds.extend((ultimo + ' ' * space_item + amount).encode('latin-1', errors='replace'))
            cmds.extend(LF)

        cmds.extend(b'--------------------------------')
        cmds.extend(LF)

        # ── DESGLOSE IVA (solo Factura A gravada — exento no lleva desglose) ──
        imp_neto = invoice_data.get('imp_neto', '')
        imp_iva  = invoice_data.get('imp_iva', '')
        if cbte_tipo in (1, 3) and imp_neto and imp_iva and float(imp_neto) > 0:
            cmds.extend(ALIGN_LEFT)
            neto_label = 'SUBTOT.GRAVADO'
            neto_amt = _fmt_amount(str(imp_neto))
            space_neto = PAPER_WIDTH - len(neto_label) - len(neto_amt)
            if space_neto < 1:
                space_neto = 1
            cmds.extend((neto_label + ' ' * space_neto + neto_amt).encode('latin-1', errors='replace'))
            cmds.extend(LF)

            iva_label = 'Alic. 21%'
            iva_amt = _fmt_amount(str(imp_iva))
            space_iva = PAPER_WIDTH - len(iva_label) - len(iva_amt)
            if space_iva < 1:
                space_iva = 1
            cmds.extend((iva_label + ' ' * space_iva + iva_amt).encode('latin-1', errors='replace'))
            cmds.extend(LF)
            cmds.extend(b'--------------------------------')
            cmds.extend(LF)

        # ── TOTAL ─────────────────────────────────────────────────────
        total_str = _fmt_amount(str(invoice_data.get('total', '0')))
        total_label = 'TOTAL'
        space_total = PAPER_WIDTH - len(total_label) - len(total_str)
        if space_total < 1:
            space_total = 1
        cmds.extend(BOLD_ON)
        cmds.extend((total_label + ' ' * space_total + total_str).encode('latin-1', errors='replace'))
        cmds.extend(BOLD_OFF)
        cmds.extend(LF)

        # ── Régimen de Transparencia Fiscal al Consumidor (Ley 27.743): en los
        # comprobantes B (factura / NC) se informa el IVA contenido en el total.
        try:
            iva_contenido = float(imp_iva) if imp_iva not in ('', None) else 0.0
        except (TypeError, ValueError):
            iva_contenido = 0.0
        if cbte_tipo in (6, 8) and iva_contenido > 0:
            cmds.extend(b'Reg. Transparencia Fiscal al')
            cmds.extend(LF)
            cmds.extend(b'Consumidor (Ley 27.743)')
            cmds.extend(LF)
            cmds.extend(_line_two_col('IVA contenido', _fmt_amount(str(imp_iva))))
            cmds.extend(LF)

        cmds.extend(b'--------------------------------')
        cmds.extend(LF)

        # ── PAGO ──────────────────────────────────────────────────────
        cmds.extend(b'RECIBI(MOS)')
        cmds.extend(LF)

        payment_method = invoice_data.get('payment_method', 'EFECTIVO')
        pmethods = {
            'EFECTIVO':    'EFECTIVO',
            'TARJETA':     'TARJETA',
            'DEBITO':      'DEBITO',
            'MERCADOPAGO': 'MERCADOPAGO',
            'OTRO':        'OTRO',
        }
        pm_label = pmethods.get(payment_method, payment_method)
        space_pm = PAPER_WIDTH - len(pm_label) - len(total_str)
        if space_pm < 1:
            space_pm = 1
        cmds.extend((pm_label + ' ' * space_pm + total_str).encode('latin-1', errors='replace'))
        cmds.extend(LF)

        # Reset defensivo de tamaño/negrita antes del footer
        cmds.extend(SIZE_NORMAL)
        cmds.extend(BOLD_OFF)

        cmds.extend(b'--------------------------------')
        cmds.extend(LF)

        # ── FOOTER ────────────────────────────────────────────────────
        cmds.extend(ALIGN_LEFT)
        cmds.extend(b'147 TEL GRATUITO CABA AREA')
        cmds.extend(LF)
        cmds.extend(b'DE DEFENSA Y PROT. AL CONS.')
        cmds.extend(LF)

        cashier_name = invoice_data.get('cashier_name', '')
        if cashier_name:
            # Alineado a la derecha dentro de la línea
            pad = max(0, PAPER_WIDTH - len(cashier_name))
            cmds.extend((' ' * pad + cashier_name).encode('latin-1', errors='replace'))
            cmds.extend(LF)

        if not compact:
            cmds.extend(LF)

        # ── QR AFIP ───────────────────────────────────────────────────
        qr_url = invoice_data.get('qr_url', '')
        if qr_url:
            # QR como imagen raster (bitmap), NO el comando QR nativo `GS ( k`:
            # la SERFORCE TP57 no renderiza el nativo y el QR AFIP salía en blanco.
            # El ticket de parking ya usa raster por el mismo motivo.
            if compact:
                # La URL de AFIP es larga (QR denso): 4 puntos por módulo alcanzan para el celular
                qr_data = ESCPOSTicketGenerator._generate_qr_raster_escpos(qr_url, module_px=COMPACT_QR_MODULE_PX - 2)
            else:
                qr_data = ESCPOSTicketGenerator._generate_qr_raster_escpos(qr_url, pixel_size=360)
            if qr_data:
                cmds.extend(qr_data)

        if not compact:
            cmds.extend(LF)

        # ── CAE ───────────────────────────────────────────────────────
        cae = invoice_data.get('cae', '')
        if cae:
            cmds.extend(ALIGN_LEFT)
            cae_line = f'{cae}   V: 1.00'
            cmds.extend(cae_line.encode('latin-1', errors='replace'))
            cmds.extend(LF)

        # Sitio web
        if not compact:
            cmds.extend(LF)
        cmds.extend(ALIGN_CENTER)
        cmds.extend(b'www.rottec.ar')
        cmds.extend(LF)

        # Espacio final antes del corte: suficiente para alejar el texto del
        # cutter sin dejar una cola en blanco larga (4 líneas a 30 dots ≈ 15 mm).
        for _ in range(4):
            cmds.extend(LF)

        cmds.extend(CUT)
        return bytes(cmds)


# Mapeo nombre de setting → campo de FiscalConfig (fuente de verdad por panel).
_FISCAL_FIELD_BY_SETTING = {
    'BILLING_COMPANY_NAME': 'company_name',
    'BILLING_OWNER_NAME': 'owner_name',
    'AFIP_CUIT': 'cuit',
    'BILLING_ING_BRUTOS': 'ing_brutos',
    'BILLING_ADDRESS': 'address',
    'BILLING_CITY': 'city',
    'BILLING_START_DATE': 'start_date',
    'BILLING_IVA_CONDITION': 'iva_condition',
}


def _cfg(key: str, default: str = '') -> str:
    # FiscalConfig (panel) tiene prioridad; settings/.env queda como fallback.
    field = _FISCAL_FIELD_BY_SETTING.get(key)
    if field:
        try:
            from .models import FiscalConfig
            val = getattr(FiscalConfig.load(), field, None)
            if val:
                return val
        except Exception:
            pass
    return getattr(settings, key, default)


def generate_invoice_escpos(factura, compact: bool = False) -> bytes:
    """
    Wrapper que convierte un objeto Factura Django en bytes ESC/POS.

    Args:
        factura: Instancia de apps.billing.models.Factura
        compact: True = versión corta del autocobro.
    """
    from apps.billing.afip_service import AFIPService

    cuit = _cfg('AFIP_CUIT', '').replace('-', '')
    cuit_fmt = f'{cuit[:2]}-{cuit[2:10]}-{cuit[10:]}' if len(cuit) == 11 else cuit

    date_local = factura.date.astimezone() if factura.date else None
    date_str = date_local.strftime('%d/%m/%Y') if date_local else ''
    time_str = date_local.strftime('%H:%M:%S') if date_local else ''

    qr_url = ''
    if factura.cae:
        qr_url = AFIPService.build_afip_qr_url(
            cuit=cuit,
            pv=factura.pv,
            cbte_tipo=factura.cbte_tipo,
            number=factura.number,
            imp_total=factura.total,
            doc_tipo=factura.doc_tipo,
            doc_nro=factura.doc_nro,
            cae=factura.cae,
            fecha=date_str.replace('/', '-')[::-1].replace('-', '/')[::-1] if date_str else '',
        )

    cae_expiry_str = factura.cae_expiry.strftime('%d/%m/%Y') if factura.cae_expiry else ''

    cashier_name = factura.cashier.username.upper() if factura.cashier else ''

    asociado_str = ''
    if factura.comprobante_asociado_id and factura.comprobante_asociado:
        a = factura.comprobante_asociado
        a_label = CBTE_TIPO_PRINT.get(a.cbte_tipo, str(a.cbte_tipo))
        asociado_str = f'{a_label} {a.pv:05d}-{a.number:08d}'

    invoice_data = {
        'cbte_tipo':      factura.cbte_tipo,
        'pv':             factura.pv,
        'number':         factura.number,
        'doc_tipo':       factura.doc_tipo,
        'doc_nro':        factura.doc_nro,
        'customer_name':  factura.customer_name,
        'items':          factura.items,
        'total':          str(factura.total),
        'imp_neto':       str(factura.imp_neto),
        'imp_iva':        str(factura.imp_iva),
        'imp_op_ex':      str(factura.imp_op_ex),
        'payment_method': factura.payment_method,
        'cae':            factura.cae,
        'cae_expiry':     cae_expiry_str,
        'date':           date_str,
        'time':           time_str,
        'cashier_name':   cashier_name,
        'qr_url':         qr_url,
        'comprobante_asociado': asociado_str,
    }

    return ESCPOSInvoiceGenerator.generate(invoice_data, compact=compact)
