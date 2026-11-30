"""
Página del convenio (ej. Universidad de San Andrés, #11): búsqueda de tickets y
datos que muestra el celular. El marcado en sí lo hacen `premarcar_descuento` y
`quitar_premarcado` (helpers/premarcado.py), que dejan el AuditLog.
"""
import re

from django.utils import timezone

from apps.ticket.models import Ticket

MAX_RESULTADOS = 10

MENSAJE_SIN_DESCUENTO = (
    "Tu usuario no tiene un descuento de convenio asignado. "
    "Pedile a la administración del estacionamiento que lo configure."
)
MENSAJE_DESCUENTO_INACTIVO = (
    "El descuento de tu convenio está desactivado. "
    "Pedile a la administración del estacionamiento que lo revise."
)

# Número completo: T + AAMMDD + secuencia (ej. T2611110042). El QR del ticket trae esto.
_RE_NUMERO_COMPLETO = re.compile(r"T\d{7,}")


def descuento_del_convenio(user):
    """Descuento asignado al usuario convenio, o None."""
    profile = getattr(user, "profile", None)
    if profile is None:
        return None
    return profile.convenio_discount


def error_de_descuento(discount):
    """Mensaje de error si el usuario no puede marcar con ese descuento, o None."""
    if discount is None:
        return MENSAJE_SIN_DESCUENTO
    if not discount.is_active:
        return MENSAJE_DESCUENTO_INACTIVO
    return None


def prefijo_de_hoy():
    """'T' + AAMMDD de hoy (hora local): los tickets de hoy empiezan así."""
    return "T" + timezone.localdate().strftime("%y%m%d")


def buscar_tickets(texto):
    """Busca tickets por lo que escribió o escaneó el usuario.

    - Número completo (`T2611110042`, también dentro del texto de un QR): ese ticket.
    - Solo dígitos: tickets de HOY cuyo número termina en esos dígitos. Primero el
      que tiene exactamente esa secuencia (ej. "42" → T…0042), después el resto.
      Diez dígitos (AAMMDD + secuencia sin la T) se toman como número completo.

    Devuelve (tickets, error). `error` es un texto para el usuario o None.
    """
    texto = (texto or "").strip().upper().replace(" ", "")
    if not texto:
        return [], "Escribí el número del ticket."

    completo = _RE_NUMERO_COMPLETO.search(texto)
    if completo:
        ticket = Ticket.objects.filter(ticket_number=completo.group(0)).select_related(
            "premarked_discount").first()
        return ([ticket] if ticket else []), None

    if not texto.isdigit():
        return [], "Número inválido. Escribí el número completo (T…) o los últimos dígitos del ticket."

    if len(texto) == 10:
        ticket = Ticket.objects.filter(ticket_number="T" + texto).select_related(
            "premarked_discount").first()
        return ([ticket] if ticket else []), None

    prefijo = prefijo_de_hoy()
    candidatos = list(
        Ticket.objects.filter(ticket_number__startswith=prefijo, ticket_number__endswith=texto)
        .select_related("premarked_discount")
        .order_by("-entry_time")[:50]
    )
    secuencia = int(texto)

    def es_exacto(t):
        resto = t.ticket_number[len(prefijo):]
        return resto.isdigit() and int(resto) == secuencia

    candidatos.sort(key=lambda t: 0 if es_exacto(t) else 1)
    return candidatos[:MAX_RESULTADOS], None


def ticket_para_convenio(ticket, discount):
    """Lo que la página del convenio muestra de un ticket (sin montos)."""
    local_entry = timezone.localtime(ticket.entry_time) if ticket.entry_time else None
    pre = ticket.premarked_discount
    es_abierto = ticket.status == "OPEN"
    tiene_el_mio = bool(discount and pre and pre.id == discount.id)
    return {
        "id": ticket.id,
        "ticket_number": ticket.ticket_number,
        "license_plate": ticket.license_plate or "",
        "entry_time": local_entry.strftime("%d/%m %H:%M") if local_entry else "",
        "status": ticket.status,
        "status_display": ticket.get_status_display(),
        "premarked_label": pre.label if pre else None,
        "premarked_es_mio": tiene_el_mio,
        "puede_marcar": es_abierto and pre is None,
        "puede_deshacer": es_abierto and tiene_el_mio,
    }


def marcados_hoy(user):
    """Tickets que este usuario pre-marcó hoy (siguen pre-marcados por él)."""
    hoy = timezone.localdate()
    return (
        Ticket.objects.filter(premarked_by=user, premarked_at__date=hoy)
        .select_related("premarked_discount")
        .order_by("-premarked_at")
    )
