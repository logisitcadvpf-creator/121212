"""
Descuento pre-marcado en un ticket abierto (ej. el convenio de la Universidad de
San Andrés). El autocobro lo aplica solo; la caja lo trae preseleccionado y el
cajero lo puede cambiar o quitar. El descuento que queda cobrado es
`Ticket.discount`, que lo pone `cerrar_ticket`.

Un QR del autocobro ya emitido guarda el descuento con que se calculó su monto,
así que pre-marcar o quitar el descuento con un QR en curso no cambia lo que se
cierra si el cliente paga ese QR (ver self_checkout_payments.finalize_payment).
"""
from django.db import transaction
from django.utils import timezone

from apps.ticket.models import Ticket


def premarcar_descuento(ticket, discount, user, request=None, no_pisar=False):
    """Pre-marca `discount` en un ticket abierto. Deja registro en AuditLog.

    Devuelve {"success": bool, "message": str, "ticket_id": int}.
    Con `no_pisar=True` (página del convenio), si el ticket ya tiene OTRO
    descuento pre-marcado no lo cambia y devuelve `conflicto=True`.
    Los permisos los valida quien llama.
    """
    from apps.audit.models import AuditLog

    if discount is None:
        return {"success": False, "message": "Falta el descuento."}
    if not discount.is_active:
        return {"success": False, "message": "El descuento está inactivo."}

    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
        if ticket.status == "ANULADO":
            return {"success": False, "message": "El ticket está anulado."}
        if ticket.status != "OPEN":
            return {"success": False, "message": "El ticket ya está cerrado."}
        if ticket.premarked_discount_id == discount.id:
            return {"success": True, "message": "El descuento ya estaba pre-marcado.", "ticket_id": ticket.id}
        if no_pisar and ticket.premarked_discount_id:
            return {
                "success": False, "conflicto": True, "ticket_id": ticket.id,
                "message": f"El ticket ya tiene pre-marcado el descuento {ticket.premarked_discount.label}. No se cambió.",
            }

        anterior = ticket.premarked_discount
        ticket.premarked_discount = discount
        ticket.premarked_by = user
        ticket.premarked_at = timezone.now()
        ticket.save(update_fields=["premarked_discount", "premarked_by", "premarked_at"])

        AuditLog.log_change(
            ticket, user, 'UPDATE',
            changes={"premarked_discount": {"old": anterior.label if anterior else None, "new": discount.label}},
            reason=f"Descuento pre-marcado: {discount.label}",
            request=request,
        )
    return {"success": True, "message": "Descuento pre-marcado.", "ticket_id": ticket.id}


def quitar_premarcado(ticket, user, request=None, solo_descuento=None):
    """Quita el descuento pre-marcado de un ticket abierto. Deja registro en AuditLog.

    Con `solo_descuento` (página del convenio) solo lo quita si el pre-marcado es
    ese descuento; si es otro, no lo toca y devuelve `conflicto=True`.
    """
    from apps.audit.models import AuditLog

    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
        if ticket.status != "OPEN":
            return {"success": False, "message": "Solo se puede cambiar un ticket abierto."}
        if not ticket.premarked_discount_id:
            return {"success": True, "message": "El ticket no tenía descuento pre-marcado.", "ticket_id": ticket.id}
        if solo_descuento is not None and ticket.premarked_discount_id != solo_descuento.id:
            return {
                "success": False, "conflicto": True, "ticket_id": ticket.id,
                "message": f"El ticket tiene pre-marcado otro descuento ({ticket.premarked_discount.label}). No se cambió.",
            }

        anterior = ticket.premarked_discount
        ticket.premarked_discount = None
        ticket.premarked_by = None
        ticket.premarked_at = None
        ticket.save(update_fields=["premarked_discount", "premarked_by", "premarked_at"])

        AuditLog.log_change(
            ticket, user, 'UPDATE',
            changes={"premarked_discount": {"old": anterior.label, "new": None}},
            reason=f"Se quitó el descuento pre-marcado: {anterior.label}",
            request=request,
        )
    return {"success": True, "message": "Descuento pre-marcado quitado.", "ticket_id": ticket.id}
