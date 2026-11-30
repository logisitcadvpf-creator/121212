"""
Preview legible del comprobante fiscal ESC/POS real.

Corre ESCPOSInvoiceGenerator.generate() con datos mock y decodifica los bytes
a texto, anotando alineación y tamaño de fuente. No imprime; solo muestra.
"""
import os
import sys

import django

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from apps.billing.escpos_invoice import ESCPOSInvoiceGenerator  # noqa: E402

ESC = 0x1B
GS = 0x1D


def decode(data: bytes) -> str:
    """Decodifica bytes ESC/POS a texto legible, anotando align/size por línea."""
    align = 'L'
    size = 'normal'
    bold = False
    out_lines = []
    cur = bytearray()
    i = 0
    n = len(data)

    def flush():
        text = cur.decode('latin-1', errors='replace')
        tag = []
        if size != 'normal':
            tag.append(size)
        if bold:
            tag.append('negrita')
        prefix = f'[{align}]'
        suffix = f'   <- {", ".join(tag)}' if tag else ''
        out_lines.append(f'{prefix} {text}{suffix}')
        cur.clear()

    while i < n:
        b = data[i]
        if b == ESC and i + 1 < n:
            c = data[i + 1]
            if c == ord('@'):      i += 2; continue          # INIT
            if c == ord('a'):                                 # align
                align = {0: 'L', 1: 'C', 2: 'R'}.get(data[i + 2], 'L'); i += 3; continue
            if c == ord('E'):      bold = bool(data[i + 2]); i += 3; continue
            if c == ord('M'):      i += 3; continue           # font A/B
            if c == ord('2'):      i += 2; continue           # line spacing default
            if c == ord('3'):      i += 3; continue           # line spacing n
            i += 2; continue
        if b == GS and i + 1 < n:
            c = data[i + 1]
            if c == ord('!'):                                 # size
                size = {0x00: 'normal', 0x01: 'alto-doble',
                        0x10: 'ANCHO-DOBLE', 0x11: 'DOBLE'}.get(data[i + 2], 'normal')
                i += 3; continue
            if c == ord('V'):      i += 3; out_lines.append('[ -- CORTE DE PAPEL -- ]'); continue
            if c == ord('('):      # GS ( k ...  -> bloque QR
                pL, pH = data[i + 3], data[i + 4]
                length = pL + pH * 256
                i += 5 + length
                if not (out_lines and out_lines[-1].endswith('QR AFIP ###]')):
                    out_lines.append('[C] ### QR AFIP ###]')
                continue
            if c == ord('w'):      i += 3; continue            # module size
            i += 2; continue
        if b == 0x0A:  # LF
            flush(); i += 1; continue
        cur.append(b); i += 1

    if cur:
        flush()
    return '\n'.join(out_lines)


def factura_b():
    return {
        'cbte_tipo': 6, 'pv': 4, 'number': 1235,
        'doc_tipo': 99, 'doc_nro': '0', 'customer_name': '',
        'items': [{'description': 'ESTADIA', 'amount': '5000.00'}],
        'total': '5000.00', 'imp_neto': '5000.00', 'imp_iva': '0',
        'payment_method': 'EFECTIVO',
        'cae': '75123456789012', 'cae_expiry': '08/07/2026',
        'date': '28/06/2026', 'time': '14:35:22',
        'cashier_name': 'caja01',
        'qr_url': 'https://www.afip.gob.ar/fe/qr/?p=eyJ2ZXIiOjF9',
    }


def factura_a():
    return {
        'cbte_tipo': 1, 'pv': 4, 'number': 87,
        'doc_tipo': 80, 'doc_nro': '30712345678',
        'customer_name': 'TRANSPORTES DEL SUR SA',
        'items': [{'description': 'ESTADIA', 'amount': '5000.00'}],
        'total': '6050.00', 'imp_neto': '5000.00', 'imp_iva': '1050.00',
        'payment_method': 'TARJETA',
        'cae': '75123456780099', 'cae_expiry': '08/07/2026',
        'date': '28/06/2026', 'time': '15:02:10',
        'cashier_name': 'caja01',
        'qr_url': 'https://www.afip.gob.ar/fe/qr/?p=eyJ2ZXIiOjF9',
    }


for titulo, data in [('FACTURA B (Consumidor Final)', factura_b()),
                     ('FACTURA A (Responsable Inscripto)', factura_a())]:
    raw = ESCPOSInvoiceGenerator.generate(data)
    print('=' * 60)
    print(f'  {titulo}   ({len(raw)} bytes)')
    print('=' * 60)
    print(decode(raw))
    print()
