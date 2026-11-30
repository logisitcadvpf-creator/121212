"""A qué corresponde cada comprobante: el ticket que paga, una renovación de abono o nada.

Es el mismo criterio para la columna de Facturación y para el Excel de reportes. Se calcula
al mostrar. Solo se deduce en los comprobantes históricos: de los nuevos se sabe qué son porque
los marca la renovación, o el cajero con la casilla "Asociar con renovación de abono".
"""
import re

from .models import NC_CBTE_TIPOS

SIN_TICKET = 'Sin ticket asociado'
RENOVACION = 'Renovación de abono'
NC_RENOVACION = 'NC de renovación de abono'
MENSUALIZADO = 'Mensualizado'

# Los cajeros suelen escribir solo el mes: "Septiembre 2026", "AGOSTO".
_TEXTO_DE_ABONO = re.compile(
    r'abono|mensual|\b(enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre'
    r'|octubre|noviembre|diciembre)\b',
    re.IGNORECASE,
)


def _sin_guiones(cuit):
    return (cuit or '').replace('-', '').replace(' ', '')


def _nombre(texto):
    return (texto or '').strip().upper()


class Abonados:
    """Importes mensuales de los abonados, por CUIT y por nombre. Se consulta una sola vez por lista."""

    def __init__(self):
        from apps.ticket.models import FrequentClient

        self.por_cuit = {}
        self.por_nombre = {}
        for cuit, nombre, razon_social, mensual in FrequentClient.objects.values_list(
            'cuit', 'full_name', 'razon_social', 'monthly_amount'
        ):
            if _sin_guiones(cuit):
                self.por_cuit.setdefault(_sin_guiones(cuit), set()).add(mensual)
            for texto in (nombre, razon_social):
                if _nombre(texto):
                    self.por_nombre.setdefault(_nombre(texto), set()).add(mensual)

    def es_abonado(self, factura):
        return factura.doc_nro not in ('', '0') and _sin_guiones(factura.doc_nro) in self.por_cuit

    def paga_su_mensual(self, factura):
        importes = self.por_cuit.get(_sin_guiones(factura.doc_nro), set()) | self.por_nombre.get(
            _nombre(factura.customer_name), set()
        )
        return factura.total in importes


def es_renovacion_de_abono(factura, abonados=None):
    """Las marcadas siempre lo son. Un comprobante nuevo sin marca nunca lo es, diga lo que diga.

    Los históricos se deducen, si no pagan un ticket: el ítem habla de abono o de un mes, o el
    receptor es un abonado y el importe es justo su mensual. Sus notas de crédito copian ítems,
    receptor, importe y la condición de histórico, así que también entran.
    """
    if factura.abonado_id or factura.abono_de:
        return True
    if factura.ticket_id is not None or not factura.historico:
        return False
    for item in factura.items or []:
        if isinstance(item, dict) and _TEXTO_DE_ABONO.search(str(item.get('description', ''))):
            return True
    return (abonados or Abonados()).paga_su_mensual(factura)


def asociacion(factura, abonados=None):
    """Devuelve (tipo, texto). tipo es ticket, abono, mensualizado o sin_ticket.

    Para listas conviene pasar un mismo Abonados() y no consultarlo por cada comprobante.
    """
    if factura.ticket_id is not None:
        return 'ticket', factura.ticket.ticket_number or f'#{factura.ticket_id}'
    abonados = abonados or Abonados()
    if es_renovacion_de_abono(factura, abonados):
        return 'abono', NC_RENOVACION if factura.cbte_tipo in NC_CBTE_TIPOS else RENOVACION
    if factura.historico and abonados.es_abonado(factura):
        return 'mensualizado', MENSUALIZADO
    return 'sin_ticket', SIN_TICKET
