"""Desglose de IVA de los comprobantes. Toda emisión gravada tiene que pasar por acá."""
from decimal import Decimal, ROUND_HALF_UP

CENTAVO = Decimal('0.01')
DIVISOR_IVA_21 = Decimal('1.21')  # Alícuota 21%: divisor para extraer el neto del precio final


def desglosar_iva_21(total):
    """Separa un precio final con IVA 21% incluido. Devuelve (neto, iva), que suman el total."""
    total = Decimal(str(total)).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    neto = (total / DIVISOR_IVA_21).quantize(CENTAVO, rounding=ROUND_HALF_UP)
    return neto, total - neto
