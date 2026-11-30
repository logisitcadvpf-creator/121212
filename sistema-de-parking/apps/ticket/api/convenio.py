"""
APIs de la página del convenio (#11). Solo usuarios con rol CONVENIO.

POST /api/ticket/convenio/mark/    {"ticket_id": 123}  → pre-marca el descuento del convenio
POST /api/ticket/convenio/unmark/  {"ticket_id": 123}  → lo quita (solo si es el del convenio)

Sesión de Django con CSRF (SessionAuthentication de DRF lo exige).
Respuestas: 200 ok, 400 sin descuento asignado / ticket no abierto,
404 ticket inexistente, 409 el ticket tiene otro descuento pre-marcado.
"""
import logging

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.settings.convenio import EsUsuarioConvenio
from apps.ticket.helpers.convenio import (
    descuento_del_convenio, error_de_descuento, ticket_para_convenio,
)
from apps.ticket.helpers.premarcado import premarcar_descuento, quitar_premarcado
from apps.ticket.models import Ticket

logger = logging.getLogger(__name__)


def _ticket_del_pedido(request):
    """(ticket, respuesta_de_error)."""
    raw = request.data.get("ticket_id") if hasattr(request.data, "get") else None
    try:
        ticket_id = int(raw)
    except (TypeError, ValueError):
        return None, Response({"success": False, "message": "Falta el ticket."},
                              status=status.HTTP_400_BAD_REQUEST)
    ticket = Ticket.objects.filter(pk=ticket_id).first()
    if ticket is None:
        return None, Response({"success": False, "message": "Ticket no encontrado."},
                              status=status.HTTP_404_NOT_FOUND)
    return ticket, None


def _responder(result, ticket, discount):
    ticket.refresh_from_db()
    datos = {
        "success": bool(result.get("success")),
        "message": result.get("message"),
        "ticket": ticket_para_convenio(ticket, discount),
    }
    if result.get("success"):
        return Response(datos, status=status.HTTP_200_OK)
    codigo = status.HTTP_409_CONFLICT if result.get("conflicto") else status.HTTP_400_BAD_REQUEST
    return Response(datos, status=codigo)


@api_view(["POST"])
@permission_classes([IsAuthenticated, EsUsuarioConvenio])
def convenio_mark(request):
    """Pre-marca el descuento del convenio del usuario. No pisa otro descuento."""
    discount = descuento_del_convenio(request.user)
    error = error_de_descuento(discount)
    if error:
        return Response({"success": False, "message": error}, status=status.HTTP_400_BAD_REQUEST)

    ticket, resp = _ticket_del_pedido(request)
    if resp:
        return resp

    result = premarcar_descuento(ticket, discount, request.user, request=request, no_pisar=True)
    if result.get("success"):
        logger.info("Convenio: %s pre-marcó %s en %s", request.user.username, discount.label, ticket.ticket_number)
    return _responder(result, ticket, discount)


@api_view(["POST"])
@permission_classes([IsAuthenticated, EsUsuarioConvenio])
def convenio_unmark(request):
    """Quita el descuento del convenio de un ticket abierto (no toca otros descuentos)."""
    discount = descuento_del_convenio(request.user)
    if discount is None:
        return Response({"success": False, "message": error_de_descuento(None)},
                        status=status.HTTP_400_BAD_REQUEST)

    ticket, resp = _ticket_del_pedido(request)
    if resp:
        return resp

    result = quitar_premarcado(ticket, request.user, request=request, solo_descuento=discount)
    if result.get("success"):
        logger.info("Convenio: %s quitó %s de %s", request.user.username, discount.label, ticket.ticket_number)
    return _responder(result, ticket, discount)
