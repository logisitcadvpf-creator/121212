"""Secuencia completa de tickets para los reportes (#9).

El Resumen de turno, el Arqueo de cierre y el Excel mensual muestran TODOS los
tickets de un rango en orden de número, con una leyenda de estado, más los números
de la secuencia diaria que ya no existen (borrados). Es solo visualización: el monto
de una fila se muestra únicamente si ese ticket ya está contado en los totales del
reporte (`contados`), y los totales siguen saliendo de las funciones de siempre.
"""
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Optional

from django.db.models import Q
from django.utils import timezone

from apps.ticket.models import Ticket, TicketDailyCounter

NUMERO_RE = re.compile(r"^T(\d{6})(\d+)$")

COBRADO = "COBRADO"
COBRADO_OTRO = "COBRADO_OTRO"
ABIERTO = "ABIERTO"
ANULADO = "ANULADO"
ANULADO_CONTROL = "ANULADO_CONTROL"
INEXISTENTE = "INEXISTENTE"

LEYENDA_INEXISTENTE = "Nº inexistente (eliminado)"


@dataclass
class FilaSecuencia:
    numero: str
    ticket: Optional[Ticket]
    estado: str
    leyenda: str
    monto: Optional[Decimal] = None  # solo si el ticket ya suma en los totales del reporte


def _parse_numero(numero):
    """`T{yymmdd}{NNNN}` -> (fecha, secuencia), o None si no tiene ese formato."""
    m = NUMERO_RE.match(numero or "")
    if not m:
        return None
    try:
        dia = datetime.strptime(m.group(1), "%y%m%d").date()
    except ValueError:
        return None
    return dia, int(m.group(2))


def _fecha(dt):
    return timezone.localtime(dt).strftime("%d/%m %H:%M") if dt else ""


def _nombre(user):
    if user is None:
        return ""
    return user.get_full_name() or user.get_username()


def leyenda_ticket(ticket, contado):
    """(estado, leyenda) de un ticket. `contado` = el reporte ya lo suma en sus totales."""
    if ticket.status == "ANULADO":
        cuando = _fecha(ticket.voided_at or ticket.exit_time)
        quien = _nombre(ticket.voided_by)
        por = f" por {quien}" if quien else ""
        if ticket.void_reason == "CONTROL_GENERAL" or ticket.void_control_id:
            return ANULADO_CONTROL, f"Anulado por control general el {cuando}{por}"
        razon = ticket.get_void_reason_display() if ticket.void_reason else ""
        if ticket.void_note:
            razon = f"{razon}: {ticket.void_note}" if razon else ticket.void_note
        return ANULADO, f"Anulado el {cuando}{por}" + (f" — {razon}" if razon else "")
    if ticket.status == "CLOSED":
        if contado:
            return COBRADO, "Cobrado"
        return COBRADO_OTRO, f"Cobrado el {_fecha(ticket.exit_time)}" if ticket.exit_time else "Cobrado"
    return ABIERTO, "Abierto"


def _faltantes(desde, hasta):
    """Números de la secuencia diaria que no existen en la base (ticket borrado) y que
    se crearon dentro de [desde, hasta).

    Un número borrado no guarda su hora: se sabe que se creó entre el ticket anterior
    y el siguiente de ese día (o el comienzo/fin del día). Se incluye si esa ventana
    toca el rango. Los tickets ocultos para el usuario (gratificación) existen: no
    cuentan como borrados.
    """
    primer_dia = timezone.localtime(desde).date()
    ultimo_dia = timezone.localtime(hasta).date()
    contadores = {c.day: c.value for c in TicketDailyCounter.objects.filter(day__range=(primer_dia, ultimo_dia))}
    if not contadores:
        return []

    existentes = {}  # dia -> {seq: entry_time}
    tope = ultimo_dia + timedelta(days=1)
    for numero, entrada in (Ticket.objects
                            .filter(ticket_number__gte=f"T{primer_dia:%y%m%d}",
                                    ticket_number__lt=f"T{tope:%y%m%d}")
                            .values_list("ticket_number", "entry_time")):
        parsed = _parse_numero(numero)
        if parsed:
            existentes.setdefault(parsed[0], {})[parsed[1]] = entrada

    tz = timezone.get_current_timezone()
    faltantes = []
    for dia, valor in sorted(contadores.items()):
        del_dia = existentes.get(dia, {})
        ultimo = max([valor, *del_dia.keys()])
        inicio_dia = timezone.make_aware(datetime.combine(dia, time.min), tz)
        fin_dia = inicio_dia + timedelta(days=1)
        anterior = inicio_dia
        pendientes = []  # números borrados desde el último existente
        for seq in range(1, ultimo + 1):
            if seq in del_dia:
                siguiente = del_dia[seq]
                if pendientes and anterior < hasta and siguiente >= desde:
                    faltantes.extend((dia, s) for s in pendientes)
                pendientes = []
                anterior = del_dia[seq]
            else:
                pendientes.append(seq)
        if pendientes and anterior < hasta and fin_dia >= desde:
            faltantes.extend((dia, s) for s in pendientes)
    return faltantes


def secuencia_tickets(desde, hasta=None, base=None, contados=None):
    """Filas de la secuencia completa de [desde, hasta), ordenadas por número.

    - `base`: queryset de tickets visibles para el usuario (por ejemplo sin
      gratificación si la tiene oculta). Por defecto, todos.
    - `contados`: ids de los tickets que el reporte ya suma en sus totales. Solo esas
      filas llevan monto y la leyenda "Cobrado"; siempre aparecen, aunque se hayan
      cobrado fuera del rango.

    Entran los tickets que ingresaron en el rango, los cobrados o anulados en el
    rango, los `contados` y los números borrados de cada día ("Nº inexistente").
    """
    hasta = hasta or timezone.now()
    base = Ticket.objects.all() if base is None else base
    contados = set(contados or ())

    filtro = (Q(entry_time__gte=desde, entry_time__lt=hasta)
              | Q(status__in=Ticket.ESTADOS_SALIDA, exit_time__gte=desde, exit_time__lt=hasta))
    if contados:
        filtro |= Q(pk__in=contados)
    tickets = base.filter(filtro).select_related(
        "vehicle_type", "voided_by", "void_control", "void_control__created_by"
    )

    filas = []
    for t in tickets:
        contado = t.pk in contados and t.status == "CLOSED"
        estado, leyenda = leyenda_ticket(t, contado)
        monto = (t.total_amount or Decimal("0.00")) if contado else None
        parsed = _parse_numero(t.ticket_number)
        clave = (0, parsed[0], parsed[1]) if parsed else (1, t.entry_time.date(), t.pk)
        filas.append((clave, FilaSecuencia(t.ticket_number or "", t, estado, leyenda, monto)))

    for dia, seq in _faltantes(desde, hasta):
        filas.append(((0, dia, seq), FilaSecuencia(f"T{dia:%y%m%d}{seq:04d}", None, INEXISTENTE,
                                                   LEYENDA_INEXISTENTE)))

    filas.sort(key=lambda par: par[0])
    return [fila for _, fila in filas]
