"""Ticket re-entrante: pase pagado por adelantado para entrar y salir varias veces.

Se vende por estadías completas (24 h) y, si la tarifa la tiene activa, media estadía
(12 h): "media estadía", "1 estadía", "2 estadías y media"... El precio es la estadía de
la tarifa por la cantidad de días más la media estadía de la tarifa, y el tiempo se cuenta
desde la entrada original. Al venderlo el ticket se cierra como cualquier otro cobrado, así
que caja, reportes y factura no cambian. Mientras esté vigente abre las barreras; si
venció, no abre y lo resuelve el cajero.

Cada entrada y salida que abre la barrera queda como movimiento en el panel, junto a los
de abonados (FrequentClientEvent ENTRY_PASS / EXIT_PASS).
"""
import json
import logging
from datetime import timedelta

from django.db import transaction
from django.utils.timezone import localtime, now

from apps.audit.models import AuditLog

from ..models import Tariff, Ticket
from core.redis_pool import get_redis

from . import plate_match

logger = logging.getLogger(__name__)

DIAS_MAXIMOS = 365
HORAS_MEDIA_ESTADIA = 12
SEGUNDOS_DUPLICADO = 60


def _a_bool(valor):
    """'1', 'true', True, 'on' → True. Lo demás → False."""
    if isinstance(valor, bool):
        return valor
    return str(valor or "").strip().lower() in ("1", "true", "on", "si", "sí")


def texto_estadias(dias, media):
    """'media estadía', '1 estadía', '1 estadía y media', '3 estadías y media'."""
    dias = int(dias or 0)
    if dias == 0:
        return "media estadía" if media else ""
    texto = f"{dias} estadía{'s' if dias != 1 else ''}"
    return f"{texto} y media" if media else texto


def media_disponible(tarifa):
    """La tarifa tiene media estadía activa y con precio."""
    return bool(tarifa and tarifa.half_day_enabled and tarifa.half_day_rate is not None)


def cotizar(ticket, dias, media=False):
    """Devuelve (precio, vencimiento, error). Si hay error, los dos primeros son None.

    `dias`: estadías completas (0 a 365). `media`: suma una media estadía (12 h).
    """
    media = _a_bool(media)
    if ticket.status != "OPEN":
        return None, None, "Solo un ticket abierto puede hacerse re-entrante."
    try:
        dias = int(dias if dias not in (None, "") else (0 if media else ""))
    except (TypeError, ValueError):
        return None, None, "Indique la cantidad de estadías."
    if not 0 <= dias <= DIAS_MAXIMOS:
        return None, None, f"La cantidad de estadías tiene que estar entre 0 y {DIAS_MAXIMOS}."
    if dias == 0 and not media:
        return None, None, "Elija al menos media estadía."
    if ticket.vehicle_type.code.upper() == "GENERICO":
        return None, None, "Elija el tipo de vehículo del ticket antes de hacerlo re-entrante."
    tarifa = Tariff.objects.filter(vehicle_type=ticket.vehicle_type).first()
    if tarifa is None:
        return None, None, f"El tipo {ticket.vehicle_type.label} no tiene tarifa cargada."
    if media and not media_disponible(tarifa):
        return None, None, f"La tarifa de {ticket.vehicle_type.label} no tiene media estadía cargada."
    hasta = ticket.entry_time + timedelta(days=dias, hours=HORAS_MEDIA_ESTADIA if media else 0)
    if hasta <= now():
        return None, None, "Ese tiempo ya pasó desde la entrada del ticket. Elija más estadías."
    precio = tarifa.daily_rate * dias + (tarifa.half_day_rate if media else 0)
    return precio, hasta, None


def vender(ticket_id, user, dias, metodo, request=None, media=False):
    """Cobra el pase y cierra el ticket. Devuelve un mensaje de error, o None si salió bien."""
    from apps.cashier.models import Shift
    from apps.settings.models import user_hides_gratification

    media = _a_bool(media)
    if metodo not in dict(Ticket.PAYMENT_METHOD_CHOICES):
        return "Elija el método de pago."
    if metodo == "GRATIFICATION" and user_hides_gratification(user):
        return "Método de pago no disponible."
    turno = Shift.objects.filter(cashier=user, status="OPEN").first()
    if turno is None:
        return "Debes tener un turno abierto para cobrar."

    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().select_related("vehicle_type").filter(id=ticket_id).first()
        if ticket is None:
            return "El ticket no existe."
        precio, hasta, error = cotizar(ticket, dias, media)
        if error:
            return error
        dias = int(dias or 0)
        ticket.status = "CLOSED"
        ticket.exit_time = now()
        ticket.total_amount = 0 if metodo == "CORTESIA" else precio
        ticket.payment_method = metodo
        ticket.shift = turno
        ticket.reentry_until = hasta
        ticket.reentry_days = dias
        ticket.reentry_half_day = media
        ticket.reentry_enabled_by = user
        ticket.reentry_enabled_at = now()
        ticket.save()
        AuditLog.log_change(
            instance=ticket, user=user, action="UPDATE",
            changes={"reentry_until": {"old": None, "new": hasta.isoformat()}},
            reason=f"Ticket re-entrante por {texto_estadias(dias, media)}, hasta {localtime(hasta):%d/%m %H:%M}",
            request=request,
        )
    return None


def registrar_movimiento(pase, entrada, camera_name="", patente=None, opened_by="ocr"):
    """Deja el movimiento del pase en el panel (junto a los de abonados) y avisa por SSE.

    Se llama después de abrir la barrera: nunca lanza, para no frenar la apertura.
    Una segunda lectura del mismo pase y sentido dentro de SEGUNDOS_DUPLICADO (la cámara
    que lee dos veces, el QR pasado dos veces) no agrega otra fila.
    """
    try:
        from ..models import FrequentClientEvent

        tipo = "ENTRY_PASS" if entrada else "EXIT_PASS"
        if FrequentClientEvent.objects.filter(
            ticket=pase, event_type=tipo, timestamp__gte=now() - timedelta(seconds=SEGUNDOS_DUPLICADO)
        ).exists():
            return None
        evento = FrequentClientEvent.objects.create(
            event_type=tipo,
            camera_name=(camera_name or ("Entrada" if entrada else "Salida"))[:100],
            license_plate=(patente or pase.license_plate or None),
            matched_plate=pase.license_plate or None,
            subscriber=None,
            subscriber_name=f"Ticket {pase.ticket_number}"[:100],
            ticket=pase,
            opened_by=opened_by,
        )
    except Exception as e:  # noqa: BLE001 — la barrera ya se abrió
        logger.error("No se pudo registrar el movimiento del pase %s: %s", getattr(pase, "ticket_number", "?"), e,
                     exc_info=True)
        return None
    try:
        get_redis().publish("tickets:events", json.dumps({
            "event": "pass_movement",
            "event_id": evento.id,
            "entrada": bool(entrada),
            "ticket_number": pase.ticket_number,
            "license_plate": pase.license_plate,
            "timestamp": evento.timestamp.isoformat(),
        }))
    except Exception as e:  # noqa: BLE001
        logger.warning("No se pudo avisar al panel el movimiento del pase: %s", e)
    return evento



def pase_vigente_por_patente(patente):
    """El pase vigente de esa lectura, o None. Tolera un casillero distinto, como las demás
    lecturas (ver plate_match). Si la lectura es justo la de un ticket abierto, es ese auto
    y no un error de lectura: no abre por el pase de una patente parecida.
    """
    if not patente:
        return None
    pases = (
        Ticket.objects.filter(status="CLOSED", reentry_until__gt=now())
        .exclude(license_plate__isnull=True)
        .order_by("-reentry_until")
    )
    pase, _similitud, motivo = plate_match.match_plate(patente, pases, key=lambda t: t.license_plate)
    if pase is None or motivo == "exacta":
        return pase
    if Ticket.objects.filter(status="OPEN", license_plate=plate_match.normalize(patente)).exists():
        return None
    return pase
