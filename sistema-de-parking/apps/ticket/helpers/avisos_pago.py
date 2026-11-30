"""
Avisos de pagos de Mercado Pago que no se pudieron aplicar (#17).

Caso: MP aprueba un pago del autocobro para un ticket que ya estaba ANULADO (o
que ya cobró la caja por otro medio). El ticket NO se toca: sigue anulado (o
cerrado) y no se factura solo. La plata quedó cobrada en MP, así que se deja:
  - un AvisoPagoMP (uno por pago de MP, aunque la conciliación reintente),
  - un registro de auditoría en el ticket,
  - un log CRITICAL,
y el panel del cajero lo muestra en rojo hasta que alguien de staff lo marca
como resuelto con una nota (devolvió el pago, reabrió y cobró, etc.).
"""
import logging

from django.db import transaction
from django.utils.timezone import now

logger = logging.getLogger('apps')

AUDIT_REASON_AVISO = 'Pago de MP recibido sobre ticket anulado o ya cobrado'
AUDIT_REASON_RESUELTO = 'Aviso de pago de MP resuelto'
TEXTO_AVISO = 'Pago de MP recibido sobre ticket anulado: revisar'
TEXTO_AVISO_YA_COBRADO = 'Pago de MP recibido sobre ticket ya cobrado: revisar'
TEXTO_AVISO_REUSADO = ('Ticket cobrado por el autocobro y reabierto: su pago de MP ya está facturado '
                       'y no se vuelve a usar. Revisar que no se cobre dos veces')
TEXTOS = {
    'ANULADO': TEXTO_AVISO,
    'YA_COBRADO': TEXTO_AVISO_YA_COBRADO,
    'PAGO_REUSADO': TEXTO_AVISO_REUSADO,
}


def motivo_para(ticket):
    """Motivo del aviso según el estado del ticket."""
    return 'ANULADO' if ticket.status == 'ANULADO' else 'YA_COBRADO'


def registrar_aviso(ticket, payment_id, monto, user=None, motivo=None):
    """Crea el aviso del pago (si no existía) y deja la auditoría.

    `motivo` por defecto sale del estado del ticket (ANULADO / YA_COBRADO);
    PAGO_REUSADO lo pasa el autocobro cuando un ticket reabierto vuelve a traer
    el pago que ya lo había cerrado (#24).

    Idempotente: el payment_id es único; si ya hay un aviso para ese pago no se
    crea otro ni se repite la auditoría. Devuelve (aviso, creado)."""
    from apps.audit.models import AuditLog
    from apps.ticket.models import AvisoPagoMP

    motivo = motivo or motivo_para(ticket)
    aviso, creado = AvisoPagoMP.objects.get_or_create(
        payment_id=str(payment_id),
        defaults={
            'ticket': ticket,
            'ticket_number': ticket.ticket_number or '',
            'monto': monto,
            'motivo': motivo,
        },
    )
    if not creado:
        return aviso, False

    if user is None:
        from apps.ticket.helpers.self_checkout_payments import _system_user
        user = _system_user()  # el registro de auditoría exige un usuario
    AuditLog.log_change(
        instance=ticket,
        user=user,
        action='UPDATE',
        changes={
            'mp_payment_id': {'old': None, 'new': str(payment_id)},
            'mp_amount': {'old': None, 'new': str(monto)},
            'aviso_pago_mp': {'old': None, 'new': aviso.pk},
            'estado_ticket': {'old': ticket.status, 'new': ticket.status},
        },
        reason=AUDIT_REASON_AVISO,
    )
    logger.critical(
        f'[AUTOCOBRO] Pago MP {payment_id} de ${monto} aprobado sobre el ticket {ticket.ticket_number} '
        f'en estado {ticket.status} (motivo {motivo}). No se cerró ni se facturó con ese pago: queda el '
        f'aviso {aviso.pk} en el panel para resolverlo a mano.'
    )
    return aviso, True


def avisos_pendientes():
    from apps.ticket.models import AvisoPagoMP
    return AvisoPagoMP.objects.filter(estado='PENDIENTE').order_by('-detectado_at')


def aviso_para_panel(aviso):
    """Datos del aviso para el panel del cajero."""
    from django.utils.timezone import localtime
    return {
        'id': aviso.pk,
        'texto': TEXTOS.get(aviso.motivo, TEXTO_AVISO_YA_COBRADO),
        'motivo': aviso.motivo,
        'motivo_label': aviso.get_motivo_display(),
        'ticket_id': aviso.ticket_id,
        'ticket_number': aviso.ticket_number,
        'monto': float(aviso.monto),
        'payment_id': aviso.payment_id,
        'fecha': localtime(aviso.detectado_at).strftime('%d/%m/%Y %H:%M') if aviso.detectado_at else None,
    }


def resolver_aviso(aviso_id, user, nota, request=None):
    """Marca el aviso como resuelto. Solo staff y con nota obligatoria.

    Devuelve (ok, mensaje, status_http)."""
    from apps.audit.models import AuditLog
    from apps.ticket.models import AvisoPagoMP

    if not user or not getattr(user, 'is_authenticated', False) or not user.is_staff:
        return False, 'Solo un usuario administrador puede marcar el aviso como resuelto.', 403
    nota = (nota or '').strip()
    if not nota:
        return False, 'Escribí una nota con lo que se hizo (por ejemplo: se devolvió el pago).', 400

    with transaction.atomic():
        aviso = AvisoPagoMP.objects.select_for_update().filter(pk=aviso_id).first()
        if aviso is None:
            return False, 'El aviso no existe.', 404
        if aviso.estado == 'RESUELTO':
            return False, 'El aviso ya estaba resuelto.', 409
        aviso.estado = 'RESUELTO'
        aviso.resuelto_por = user
        aviso.resuelto_at = now()
        aviso.nota = nota
        aviso.save(update_fields=['estado', 'resuelto_por', 'resuelto_at', 'nota'])

        AuditLog.log_change(
            instance=aviso,
            user=user,
            action='UPDATE',
            changes={
                'estado': {'old': 'PENDIENTE', 'new': 'RESUELTO'},
                'nota': {'old': '', 'new': nota},
                'payment_id': {'old': None, 'new': aviso.payment_id},
                'ticket_number': {'old': None, 'new': aviso.ticket_number},
            },
            reason=AUDIT_REASON_RESUELTO,
            request=request,
        )
    logger.warning(f'[AUTOCOBRO] Aviso de pago MP {aviso.payment_id} (ticket {aviso.ticket_number}) '
                   f'resuelto por {user.get_username()}: {nota}')
    return True, 'Aviso marcado como resuelto.', 200
