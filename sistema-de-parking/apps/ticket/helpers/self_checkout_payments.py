"""
Lógica de cobro del autocobro (self-checkout) con Mercado Pago.

La usan las vistas del kiosco (apps/ticket/self_checkout_views.py) y la tarea
periódica de conciliación (apps.ticket.tasks.reconcile_self_checkout_payments).

Flujo:
  1. El kiosco pide un QR: se crea una preferencia de MP y se guarda en Redis el
     monto, la hora y el descuento pre-marcado (si había) de ese QR (register_qr). Si pasa el tiempo y el kiosco pide
     otro QR, se guardan ambos: el cliente puede pagar cualquiera de los dos.
  2. Cuando MP informa pagos aprobados (find_approved_payments), se descartan los
     que ya se usaron (#24: un pago de MP se aplica UNA sola vez, ver
     uso_del_pago) y, con el que queda, finalize_payment:
       - verifica que lo pagado cubra el monto de alguno de los QR emitidos,
       - cierra el ticket por lo pagado, con la hora y el descuento del QR
         pagado (aunque después se haya pre-marcado, quitado o editado el
         descuento o la tarifa), imputándolo al turno de caja abierto (si no hay ninguno,
         lo cierra igual, sin turno, para que el cliente pueda salir),
       - guarda el N° de operación de MP en el registro de auditoría del ticket
         (sin cambiar la estructura de la base),
       - emite la Factura B a consumidor final (si ARCA no responde, queda
         pendiente, igual que en caja).
     Si el ticket ya estaba ANULADO o lo cobró otro medio, no se cierra ni se
     factura: queda un AvisoPagoMP para el cajero (helpers/avisos_pago.py, #17).
     Lo mismo con un segundo pago aprobado del mismo ticket (YA_COBRADO) y con
     el pago que ya cerró un ticket que después se reabrió (PAGO_REUSADO): el
     ticket reabierto necesita un pago nuevo.
  3. Si el kiosco dejó de consultar (cancelaron, se reinició, se cortó internet),
     la búsqueda del ticket y la tarea periódica vuelven a consultar a MP. Después
     de cobrar, la conciliación sigue mirando el ticket hasta que vence el QR
     (más un margen) para avisar un segundo pago.

No modifica cerrar_ticket ni la facturación de caja: solo las usa.
"""
import json
import logging
import time
from datetime import timedelta
from decimal import Decimal

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils.dateparse import parse_datetime
from django.utils.timezone import localtime, now

from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.models import Ticket

logger = logging.getLogger('apps')

MP_API = 'https://api.mercadopago.com'
QR_VALID_MINUTES = 30          # Vencimiento de la preferencia en MP
QR_RECORD_TTL = 3 * 60 * 60    # Cuánto se recuerdan los QR emitidos de un ticket (s)
PENDING_MAX_AGE = timedelta(hours=2)  # Ticket ABIERTO: pasado esto, la conciliación deja de consultarlo
# Ticket anulado, cerrado en caja o ya cobrado por el autocobro (#25): la preferencia
# vence a los QR_VALID_MINUTES y va con binary_mode (MP no deja pagos "in_process"
# que se aprueben tarde), así que después no puede aparecer un pago nuevo. El margen
# cubre la demora de la búsqueda de pagos de MP en mostrar un pago recién aprobado
# (de segundos a pocos minutos), un pago empezado justo antes del vencimiento y una
# diferencia de hora entre esta PC y MP. 15 min = ~7 consultas más.
MARGEN_PAGO_TARDIO = timedelta(minutes=15)
# Conciliación (corre cada 120 s y beat la descarta a los 110 s): no puede encimarse
# con la siguiente. Corta la vuelta al pasar este tiempo; lo que queda, en la próxima.
RECONCILE_MAX_SECONDS = 75
RECONCILE_MP_TIMEOUT = 8       # s por consulta a MP en la conciliación (el kiosco usa 15)
RECONCILE_MAX_FALLOS = 2       # fallas seguidas de MP: probablemente está caído, se corta la vuelta
AMOUNT_TOLERANCE = Decimal('0.50')    # Redondeos de MP
PENDING_SET_KEY = 'selfcheckout:pending'
WATCH_KEY = 'selfcheckout:vigilar:{}'   # hasta cuándo mirar un ticket ya cobrado por el autocobro
SYSTEM_USERNAME = 'autocobro'


# ── Configuración ────────────────────────────────────────────────────────────

def mp_token():
    return getattr(settings, 'MP_ACCESS_TOKEN', None) or None


def mock_enabled():
    """Pago simulado: solo si se activó explícitamente y NO hay token de MP."""
    return bool(getattr(settings, 'SELF_CHECKOUT_MOCK', False)) and not mp_token()


# ── Registro de QR emitidos (Redis) ──────────────────────────────────────────

def _redis():
    from core.redis_pool import get_redis
    return get_redis()


def _qr_key(ticket_id):
    return f'selfcheckout:qrs:{ticket_id}'


def register_qr(ticket_id, amount, created_at, preference_id='', discount_id=None, discount_percent=None):
    """Recuerda el monto, la hora y el descuento (id y porcentaje aplicado, o None)
    de un QR emitido para este ticket. El cierre usa ese mismo descuento: es el
    que dio el monto."""
    try:
        r = _redis()
        record = json.dumps({
            'amount': str(amount),
            'created_at': created_at.isoformat(),
            'preference_id': preference_id,
            'discount_id': discount_id,
            'discount_percent': str(discount_percent) if discount_percent is not None else None,
        })
        pipe = r.pipeline()
        pipe.rpush(_qr_key(ticket_id), record)
        pipe.expire(_qr_key(ticket_id), QR_RECORD_TTL)
        pipe.sadd(PENDING_SET_KEY, str(ticket_id))
        pipe.execute()
    except Exception as e:
        # Sin Redis el cobro sigue funcionando; solo se pierde la hora congelada
        # y la conciliación de respaldo para este ticket.
        logger.error(f'[AUTOCOBRO] No se pudo registrar el QR del ticket {ticket_id} en Redis: {e}')


def get_qrs(ticket_id):
    try:
        raw = _redis().lrange(_qr_key(ticket_id), 0, -1)
    except Exception as e:
        logger.error(f'[AUTOCOBRO] No se pudieron leer los QR del ticket {ticket_id}: {e}')
        return []
    qrs = []
    for item in raw:
        try:
            data = json.loads(item)
            qrs.append({
                'amount': Decimal(data['amount']),
                'created_at': parse_datetime(data['created_at']),
                'preference_id': data.get('preference_id', ''),
                # QR anteriores a esta versión no lo traen: se calcularon sin descuento.
                'discount_id': data.get('discount_id'),
                'discount_percent': Decimal(data['discount_percent']) if data.get('discount_percent') else None,
            })
        except Exception:
            continue
    return qrs


def has_pending_qr(ticket_id):
    try:
        return bool(_redis().exists(_qr_key(ticket_id)))
    except Exception:
        return False


def qr_en_curso(ticket_id):
    """True si el autocobro emitió para este ticket un QR que todavía no venció
    (QR_VALID_MINUTES desde que se generó): el cliente puede estar pagándolo.

    Si Redis no responde devuelve False y deja un warning: una caída de Redis no
    puede trabar la caja."""
    try:
        raw = _redis().lrange(_qr_key(ticket_id), 0, -1)
    except Exception as e:
        logger.warning(f'[AUTOCOBRO] No se pudo consultar si el ticket {ticket_id} tiene un QR en curso: {e}')
        return False
    limite = now() - timedelta(minutes=QR_VALID_MINUTES)
    for item in raw or []:
        try:
            creado = parse_datetime(json.loads(item)['created_at'])
        except Exception:
            continue
        if creado and creado > limite:
            return True
    return False


def forget_ticket(ticket_id):
    try:
        r = _redis()
        r.delete(_qr_key(ticket_id))
        r.delete(WATCH_KEY.format(ticket_id))
        r.srem(PENDING_SET_KEY, str(ticket_id))
    except Exception as e:
        logger.error(f'[AUTOCOBRO] No se pudo limpiar el ticket {ticket_id} de Redis: {e}')


def vigilar_ticket_cobrado(ticket_id, qrs):
    """Después de cobrar por el autocobro se borran los QR del ticket, pero la
    conciliación lo sigue mirando hasta que vence el último QR + MARGEN_PAGO_TARDIO,
    por si el cliente pagó dos veces (#24: el segundo pago queda como aviso)."""
    ultimo = max((q['created_at'] for q in qrs if q.get('created_at')), default=None)
    hasta = ultimo + timedelta(minutes=QR_VALID_MINUTES) + MARGEN_PAGO_TARDIO if ultimo else None
    if not mp_token() or hasta is None or hasta <= now():
        forget_ticket(ticket_id)
        return
    try:
        r = _redis()
        r.delete(_qr_key(ticket_id))
        r.set(WATCH_KEY.format(ticket_id), hasta.isoformat(),
              ex=int((hasta - now()).total_seconds()) + 60)
        r.sadd(PENDING_SET_KEY, str(ticket_id))
    except Exception as e:
        logger.error(f'[AUTOCOBRO] No se pudo dejar en vigilancia el ticket {ticket_id}: {e}')
        forget_ticket(ticket_id)


def vigilancia_hasta(ticket_id):
    """Hasta cuándo se mira un ticket cobrado por el autocobro, o None."""
    try:
        raw = _redis().get(WATCH_KEY.format(ticket_id))
    except Exception:
        return None
    if not raw:
        return None
    try:
        return parse_datetime(raw.decode() if isinstance(raw, bytes) else str(raw))
    except Exception:
        return None


def pending_ticket_ids():
    try:
        return [int(x) for x in _redis().smembers(PENDING_SET_KEY)]
    except Exception as e:
        logger.error(f'[AUTOCOBRO] No se pudo leer la lista de pagos pendientes: {e}')
        return []


# ── Mercado Pago ─────────────────────────────────────────────────────────────

def qr_expiration(created_at):
    """Vencimiento en hora argentina con su offset real (antes se pegaba -03:00
    a una hora UTC y el QR vencía 3,5 h después en lugar de 30 min)."""
    return localtime(created_at + timedelta(minutes=QR_VALID_MINUTES)).isoformat(timespec='milliseconds')


def _csv_setting(name):
    return [x.strip() for x in str(getattr(settings, name, '') or '').split(',') if x.strip()]


def payment_methods_config(include_methods=True):
    """Medios de pago que MP no debe ofrecer: por defecto solo Mercado Crédito.
    El dinero en cuenta no se puede excluir en Checkout Pro. Configurable por .env."""
    config = {}
    types = _csv_setting('MP_EXCLUDED_PAYMENT_TYPES')
    if types:
        config['excluded_payment_types'] = [{'id': t} for t in types]
    methods = _csv_setting('MP_EXCLUDED_PAYMENT_METHODS')
    if include_methods and methods:
        config['excluded_payment_methods'] = [{'id': m} for m in methods]
    return config


def _post_preference(preference_data):
    response = requests.post(
        f'{MP_API}/checkout/preferences',
        json=preference_data,
        headers={'Authorization': f'Bearer {mp_token()}'},
        timeout=15,
    )
    return response.status_code, response.json()


def create_preference(ticket, amount, created_at):
    """Crea la preferencia de Checkout Pro. Devuelve el JSON de MP (lanza si falla)."""
    preference_data = {
        'items': [{
            'title': f'Estacionamiento - Ticket #{ticket.ticket_number}',
            'quantity': 1,
            'unit_price': float(amount),
            'currency_id': 'ARS',
        }],
        'external_reference': str(ticket.id),
        'binary_mode': True,
        'expires': True,
        'expiration_date_to': qr_expiration(created_at),
        'payment_methods': payment_methods_config(),
    }
    status, data = _post_preference(preference_data)
    if status == 400 and 'excluded_payment_methods' in preference_data['payment_methods']:
        # Si MP no reconoce algún medio excluido (p. ej. Mercado Crédito), se reintenta
        # sin esa exclusión, para no dejar el autocobro sin funcionar.
        logger.error(f'[AUTOCOBRO] MP rechazó los medios excluidos ({data}); se reintenta sin excluded_payment_methods')
        preference_data['payment_methods'] = payment_methods_config(include_methods=False)
        status, data = _post_preference(preference_data)
    if status != 201:
        raise RuntimeError(f'MP respondió {status}: {data}')
    return data


def find_approved_payments(ticket_id, timeout=15):
    """TODOS los pagos aprobados en MP para este ticket (lista, puede estar vacía).
    Lanza si MP no responde. Cuál se usa lo decide procesar_pagos_aprobados: un
    pago que ya se aplicó no se vuelve a usar (#24)."""
    response = requests.get(
        f'{MP_API}/v1/payments/search',
        params={'external_reference': str(ticket_id), 'status': 'approved'},
        headers={'Authorization': f'Bearer {mp_token()}'},
        timeout=timeout,
    )
    results = response.json().get('results') or []
    if len(results) > 1:
        logger.warning(f'[AUTOCOBRO] Ticket {ticket_id}: {len(results)} pagos aprobados en MP '
                       f'({[p.get("id") for p in results if isinstance(p, dict)]}).')
    return [p for p in results if isinstance(p, dict)]


# ── Cierre del ticket ────────────────────────────────────────────────────────

def _current_shift():
    """Turno de caja abierto más reciente (opción A: el autocobro se imputa ahí)."""
    from apps.cashier.models import Shift
    return (Shift.objects
            .filter(status='OPEN', workday__status='OPEN')
            .select_related('cashier')
            .order_by('-opened_at')
            .first())


def _system_user():
    """Usuario "autocobro" (inactivo, sin contraseña): firma las facturas y el
    registro de auditoría de los cobros del kiosco. Se crea solo la primera vez."""
    User = get_user_model()
    user, created = User.objects.get_or_create(
        username=SYSTEM_USERNAME,
        defaults={'first_name': 'Autocobro', 'is_active': False},
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=['password'])
    return user


MP_AUDIT_REASON = 'Cobro por autocobro (Mercado Pago)'


def record_mp_payment(ticket, payment_id, paid, user):
    """Deja el N° de operación de MP en el registro de auditoría del ticket."""
    from apps.audit.models import AuditLog
    AuditLog.log_change(
        instance=ticket,
        user=user,
        action='UPDATE',
        changes={
            'mp_payment_id': {'old': None, 'new': payment_id},
            'mp_amount': {'old': None, 'new': str(paid)},
        },
        reason=MP_AUDIT_REASON,
    )


def get_mp_payment_id(ticket):
    """N° de operación de MP con que se cobró el ticket en el autocobro, o None."""
    from apps.audit.models import AuditLog
    from django.contrib.contenttypes.models import ContentType
    log = (AuditLog.objects
           .filter(content_type=ContentType.objects.get_for_model(Ticket), object_id=ticket.pk,
                   reason=MP_AUDIT_REASON)
           .order_by('-timestamp')
           .first())
    if not log:
        return None
    return (log.changes.get('mp_payment_id') or {}).get('new')


def pago_aplicado(ticket, payment_id):
    """True si el autocobro cerró este ticket con ESTE pago de MP (queda en la
    auditoría). Un ticket CLOSED sin ese registro lo cobró otro medio."""
    from apps.audit.models import AuditLog
    from django.contrib.contenttypes.models import ContentType
    logs = (AuditLog.objects
            .filter(content_type=ContentType.objects.get_for_model(Ticket), object_id=ticket.pk,
                    reason=MP_AUDIT_REASON)
            .values_list('changes', flat=True))
    return any(str((c or {}).get('mp_payment_id', {}).get('new')) == str(payment_id) for c in logs)


def uso_del_pago(payment_id, ticket):
    """Si este pago de MP ya se usó: (aplicado_en, tiene_aviso).

    aplicado_en: None (nunca cerró un ticket), 'este_ticket' u 'otro_ticket'.
    Fuente de verdad: PagoMPAplicado (payment_id único); para los cobros de antes
    de esa tabla, la auditoría MP_AUDIT_REASON de este ticket. tiene_aviso: ya
    dejó un AvisoPagoMP (pago sobre anulado, segundo pago, pago reusado)."""
    from apps.ticket.models import AvisoPagoMP, PagoMPAplicado
    pid = str(payment_id)
    aplicado = PagoMPAplicado.objects.filter(payment_id=pid).only('id', 'ticket_id').first()
    if aplicado is not None:
        aplicado_en = 'este_ticket' if aplicado.ticket_id == ticket.pk else 'otro_ticket'
    elif pago_aplicado(ticket, pid):
        aplicado_en = 'este_ticket'
    else:
        aplicado_en = None
    return aplicado_en, AvisoPagoMP.objects.filter(payment_id=pid).exists()


def _cubre_un_qr(ticket, payment):
    """El pago cubre alguno de los QR registrados (o no hay registro: Redis caído)."""
    paid = Decimal(str(payment.get('transaction_amount') or 0))
    qr, had_qrs = _match_qr(ticket, paid)
    return qr is not None or not had_qrs


def procesar_pagos_aprobados(ticket_id, pagos):
    """Aplica al ticket los pagos aprobados que informó MP (#24).

    - Un pago que ya cerró este ticket no lo vuelve a cerrar. Si el ticket está
      abierto (se reabrió), deja un aviso PAGO_REUSADO: necesita un pago nuevo.
    - Un pago ya aplicado a otro ticket se ignora; uno que ya tiene aviso, con el
      ticket abierto también (con el ticket anulado o cerrado, finalize devuelve
      ese mismo aviso, sin crear otro).
    - Entre los pagos nuevos va primero el que cubre un QR emitido (no el primero
      que devuelve MP). Cerrado el ticket, cada pago nuevo de más queda como
      aviso YA_COBRADO (lo hace finalize_payment).

    Devuelve {'resultado': dict de finalize_payment del pago principal, o None si
    no hay ningún pago nuevo (sigue pendiente); 'avisos': avisos creados}.
    """
    ticket = Ticket.objects.filter(pk=ticket_id).only('id', 'status').first()
    if ticket is None:
        return {'resultado': None, 'avisos': 0}
    avisos = 0
    nuevos = []
    for pago in pagos:
        pid = str(pago.get('id') or '')
        if not pid:
            logger.error(f'[AUTOCOBRO] Ticket {ticket_id}: MP informó un pago aprobado sin id; se ignora.')
            continue
        aplicado_en, tiene_aviso = uso_del_pago(pid, ticket)
        if aplicado_en == 'otro_ticket':
            logger.error(f'[AUTOCOBRO] Ticket {ticket_id}: el pago MP {pid} ya se aplicó a otro ticket; se ignora.')
            continue
        if aplicado_en == 'este_ticket':
            if ticket.status == 'OPEN' and not tiene_aviso:
                r = finalize_payment(ticket_id, pago)  # deja el aviso PAGO_REUSADO
                avisos += 1 if r.get('aviso_nuevo') else 0
            continue
        if tiene_aviso and ticket.status == 'OPEN':
            continue  # con el ticket anulado o cerrado, finalize devuelve el aviso que ya existe
        nuevos.append(pago)

    if ticket.status == 'OPEN' and len(nuevos) > 1:
        nuevos.sort(key=lambda p: 0 if _cubre_un_qr(ticket, p) else 1)  # estable: si no, el orden de MP

    principal = None
    for pago in nuevos:
        r = finalize_payment(ticket_id, pago)
        avisos += 1 if r.get('aviso_nuevo') else 0
        if (principal is None
                or (r.get('closed_now') and not principal.get('closed_now'))
                or (r['ok'] and not principal['ok'])):
            principal = r
    return {'resultado': principal, 'avisos': avisos}


class _PagoYaAplicado(Exception):
    """Otro proceso registró este payment_id mientras se cerraba: se deshace el cierre."""


def _match_qr(ticket, paid):
    """El QR más caro que lo pagado cubre. None si no hay QR registrados."""
    qrs = get_qrs(ticket.id)
    if not qrs:
        return None, False
    covered = [q for q in qrs if paid + AMOUNT_TOLERANCE >= q['amount']]
    if not covered:
        return None, True
    return max(covered, key=lambda q: q['amount']), True


def _discount(discount_id):
    from apps.ticket.models import Discount
    return Discount.objects.filter(pk=discount_id).first() if discount_id else None


def _monto_sin_registro(ticket, paid, momento):
    """Sin registro del QR: id del descuento con que cerrar en `momento` (None = sin
    descuento), o False si lo pagado no corresponde.

    Sin descuento vale lo de siempre: lo pagado cubre el monto actual. Con el
    descuento pre-marcado, lo pagado tiene que coincidir con el monto con
    descuento (si pagó de más, el pago no es de ese monto y va a la caja).
    """
    from apps.ticket.helpers.pricing import descuento_vigente, precio_con_descuento
    if paid + AMOUNT_TOLERANCE >= ticket.calculate_total(checkout_time=momento):
        return None
    discount = descuento_vigente(ticket)
    if discount is not None:
        con_descuento = precio_con_descuento(ticket, discount, momento)
        if abs(paid - con_descuento) <= AMOUNT_TOLERANCE:
            return discount.id
    return False


def _avisar_si_cambio_el_monto(ticket, qr, discount, paid, payment_id):
    """El ticket se cierra por lo pagado. Si la tarifa o el descuento se editaron
    entre el QR y el pago, el recálculo ya no da ese monto: queda en el log."""
    from apps.ticket.helpers.pricing import precio_con_descuento
    if abs(paid - qr['amount']) > AMOUNT_TOLERANCE:
        logger.warning(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: pago MP {payment_id} de ${paid} '
                       f'por un QR de ${qr["amount"]}. Se cierra por lo pagado.')
    try:
        recalculado = precio_con_descuento(ticket, discount, qr['created_at'])
    except Exception as e:
        logger.warning(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: no se pudo recalcular el monto del QR: {e}')
        return
    if abs(recalculado - qr['amount']) > AMOUNT_TOLERANCE:
        logger.warning(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: el QR pagado (MP {payment_id}) era de '
                       f'${qr["amount"]} y hoy el cálculo da ${recalculado} (¿cambió la tarifa o el descuento?). '
                       f'Se cierra por lo pagado (${paid}).')


def finalize_payment(ticket_id, payment):
    """
    Cierra el ticket por un pago aprobado de MP. Seguro ante llamadas repetidas o
    concurrentes (kiosco + tarea periódica): solo una lo cierra y factura.

    Returns dict:
        ok (bool), closed_now (bool), ticket (Ticket), factura (Factura|None),
        reason (str, si ok=False)
    """
    payment_id = str(payment.get('id') or '')
    paid = Decimal(str(payment.get('transaction_amount') or 0))
    try:
        return _finalize_payment(ticket_id, payment_id, paid)
    except _PagoYaAplicado as e:
        logger.error(f'[AUTOCOBRO] Ticket {ticket_id}: el pago MP {payment_id} ya estaba registrado como '
                     f'aplicado. No se cierra ni se factura.')
        return {'ok': False, 'ticket': e.args[0], 'reason': 'pago_ya_aplicado'}


def _finalize_payment(ticket_id, payment_id, paid):
    from apps.ticket.helpers.avisos_pago import registrar_aviso
    from apps.ticket.models import PagoMPAplicado
    shift = None

    with transaction.atomic():
        ticket = Ticket.objects.select_for_update().get(pk=ticket_id)
        if not payment_id:
            logger.error(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: pago de MP sin id. No se cierra.')
            return {'ok': False, 'ticket': ticket, 'reason': 'pago_sin_id'}
        aplicado_en, tiene_aviso = uso_del_pago(payment_id, ticket)
        if aplicado_en == 'otro_ticket':
            logger.error(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: el pago MP {payment_id} ya cerró otro '
                         f'ticket. No se usa.')
            return {'ok': False, 'ticket': ticket, 'reason': 'pago_de_otro_ticket'}
        if ticket.status == 'CLOSED' and aplicado_en == 'este_ticket':
            # Ya lo cerró este mismo pago (otra llamada del kiosco o la conciliación).
            return {'ok': True, 'closed_now': False, 'ticket': ticket, 'factura': None}
        if ticket.status == 'OPEN' and aplicado_en == 'este_ticket':
            # #24: este pago ya cerró (y facturó) el ticket, que después se reabrió. Un
            # pago se aplica una sola vez: el ticket sigue abierto y necesita un pago
            # nuevo (caja o QR nuevo). Queda un aviso para revisar el doble cobro.
            aviso, creado = registrar_aviso(ticket, payment_id, paid, _system_user(), motivo='PAGO_REUSADO')
            return {'ok': False, 'ticket': ticket, 'reason': 'pago_ya_aplicado',
                    'aviso': aviso, 'aviso_nuevo': creado}
        if ticket.status == 'OPEN' and tiene_aviso:
            # El pago ya dejó un aviso (p. ej. llegó con el ticket anulado y después lo
            # reabrieron): no se aplica solo; lo resuelve el encargado desde el aviso.
            logger.warning(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: el pago MP {payment_id} ya tiene un '
                           f'aviso pendiente de revisión. No se usa para cerrar.')
            return {'ok': False, 'ticket': ticket, 'reason': 'pago_con_aviso'}
        if ticket.status in ('ANULADO', 'CLOSED'):
            # Pago aprobado sobre un ticket anulado o que ya cobró otro medio u otro
            # pago (#17, #24): el ticket no se toca ni se factura; queda un aviso.
            aviso, creado = registrar_aviso(ticket, payment_id, paid, _system_user())
            forget_ticket(ticket_id)  # la conciliación deja de consultar este ticket
            if ticket.status == 'CLOSED':
                # Para el kiosco no cambia nada: el ticket ya estaba cobrado.
                return {'ok': True, 'closed_now': False, 'ticket': ticket, 'factura': None,
                        'aviso': aviso, 'aviso_nuevo': creado}
            return {'ok': False, 'ticket': ticket, 'reason': 'ticket_anulado', 'aviso': aviso,
                    'aviso_nuevo': creado}

        qrs = get_qrs(ticket.id)
        qr, had_qrs = _match_qr(ticket, paid)
        if qr is None and had_qrs:
            logger.error(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: pago MP {payment_id} de ${paid} '
                         f'no cubre ningún QR emitido. No se cierra.')
            return {'ok': False, 'ticket': ticket, 'reason': 'amount_mismatch'}
        if qr is None:
            # Sin registro de QR (Redis caído): se exige que lo pagado coincida con el
            # monto actual, con o sin el descuento pre-marcado.
            checkout_time = now()
            discount_id = _monto_sin_registro(ticket, paid, checkout_time)
            if discount_id is False:
                logger.error(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: pago MP {payment_id} de ${paid} '
                             f'no coincide con el monto actual. No se cierra.')
                return {'ok': False, 'ticket': ticket, 'reason': 'amount_mismatch'}
        else:
            checkout_time = qr['created_at']
            discount_id = qr.get('discount_id')
            discount = _discount(discount_id)
            if discount_id and discount is None:
                # Borraron el descuento con el QR en curso: el pago ya está aprobado,
                # se cierra igual por lo pagado, sin descuento registrado.
                logger.warning(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: el descuento {discount_id} del QR '
                               f'pagado (MP {payment_id}) ya no existe. Se cierra por lo pagado sin descuento.')
                discount_id = None
            _avisar_si_cambio_el_monto(ticket, qr, discount, paid, payment_id)

        shift = _current_shift()
        result = ActionsTicket.cerrar_ticket(
            ticket_id=ticket.id,
            payment_method='MERCADOPAGO',
            user=shift.cashier if shift else None,  # sin turno abierto: cierra igual, sin turno
            checkout_time=checkout_time,             # monto congelado al del QR pagado
            adjustment_id=discount_id,               # el descuento con que se calculó ese QR (o ninguno)
            permitir_ajuste_inactivo=True,           # ya está cobrado: aunque lo hayan desactivado después
            monto_cobrado=paid,                      # total = lo pagado en MP = lo que se factura
        )
        if not result.get('success'):
            logger.error(f'[AUTOCOBRO] Ticket {ticket.ticket_number}: pago MP {payment_id} aprobado '
                         f'pero no se pudo cerrar: {result.get("message")}')
            return {'ok': False, 'ticket': ticket, 'reason': result.get('message', 'close_failed')}

        if qr is not None and qr.get('discount_percent') is not None:
            # El porcentaje que se cobró es el del QR, aunque después editaran el descuento.
            Ticket.objects.filter(pk=ticket.pk).update(discount_percent=qr['discount_percent'])

        try:
            with transaction.atomic():
                PagoMPAplicado.objects.create(payment_id=payment_id, ticket=ticket,
                                              ticket_number=ticket.ticket_number or '', monto=paid)
        except IntegrityError:
            raise _PagoYaAplicado(ticket)  # deshace el cierre: el pago ya se usó
        record_mp_payment(ticket, payment_id, paid, _system_user())

    vigilar_ticket_cobrado(ticket_id, qrs)  # por si llega un segundo pago (#24)
    ticket.refresh_from_db()
    if not shift:
        logger.warning(f'[AUTOCOBRO] Ticket {ticket.ticket_number} cobrado sin turno de caja abierto '
                       f'(no figura en ningún arqueo).')
    logger.info(f'[AUTOCOBRO] Ticket {ticket.ticket_number} cerrado por MP {payment_id} (${ticket.total_amount}).')
    factura = emit_invoice(ticket, shift)
    return {'ok': True, 'closed_now': True, 'ticket': ticket, 'factura': factura}


# ── Factura B a consumidor final ─────────────────────────────────────────────

def emit_invoice(ticket, shift):
    """
    Emite Factura B a consumidor final, con el IVA 21% discriminado ante ARCA igual
    que la caja (ver FacturaCreateSerializer). Si ARCA no responde, la factura queda
    guardada sin CAE (pendiente), igual que en caja. Nunca lanza: el ticket ya
    está cerrado y el cliente tiene que poder salir.
    """
    try:
        from apps.billing.afip_service import AFIPService, AFIPAuthError, AFIPRequestError
        from apps.billing.iva import desglosar_iva_21
        from apps.billing.models import Factura, FiscalConfig

        total = Decimal(str(ticket.total_amount or 0))
        if total <= 0:
            return None
        imp_neto, imp_iva = desglosar_iva_21(total)
        pv = FiscalConfig.load().punto_venta or getattr(settings, 'AFIP_PV', 1)
        number, cae, cae_expiry, afip_error = 0, '', None, ''
        try:
            cae_info = AFIPService().solicitar_cae(
                cbte_tipo=6, pv=pv, doc_tipo=99, doc_nro='0',
                imp_total=total, imp_neto=imp_neto, imp_iva=imp_iva,
                fecha=localtime(now()).strftime('%Y%m%d'),
            )
            number, cae, cae_expiry = cae_info['number'], cae_info['cae'], cae_info['cae_expiry']
        except (AFIPAuthError, AFIPRequestError) as e:
            logger.error(f'[AUTOCOBRO] Error AFIP facturando ticket {ticket.ticket_number}: {e}')
            afip_error = str(e)
        except Exception as e:
            logger.exception(f'[AUTOCOBRO] Error inesperado AFIP facturando ticket {ticket.ticket_number}: {e}')
            afip_error = f'Error inesperado: {e}'

        return Factura.objects.create(
            ticket=ticket,
            shift=shift,
            cbte_tipo=6,
            pv=pv,
            number=number,
            doc_tipo=99,
            doc_nro='0',
            customer_name='',
            items=[{'description': f'Estacionamiento - Ticket {ticket.ticket_number}', 'amount': str(total)}],
            total=total,
            imp_neto=imp_neto,
            imp_iva=imp_iva,
            imp_op_ex=Decimal('0'),
            payment_method='MERCADOPAGO',
            cae=cae,
            cae_expiry=cae_expiry,
            afip_error=afip_error,
            # Siempre firmada por el usuario "autocobro" (es lo que se imprime en la
            # factura y se ve en el listado); el turno sí es el de caja abierto.
            cashier=_system_user(),
            station_id='AUTOCOBRO',
        )
    except Exception as e:
        logger.exception(f'[AUTOCOBRO] No se pudo registrar la factura del ticket {ticket.ticket_number}: {e}')
        return None


def invoice_summary(factura):
    """Datos de la factura para mostrar en el kiosco."""
    if not factura:
        return None
    from apps.billing.afip_service import AFIPService
    from apps.billing.escpos_invoice import _cfg

    summary = {
        'label': factura.cbte_tipo_label,
        'number': f'{factura.pv:05d}-{factura.number:08d}' if factura.number else None,
        'cae': factura.cae or None,
        'cae_expiry': factura.cae_expiry.strftime('%d/%m/%Y') if factura.cae_expiry else None,
        'qr_url': None,
        'pending': not factura.cae,
    }
    if factura.cae:
        try:
            summary['qr_url'] = AFIPService.build_afip_qr_url(
                cuit=_cfg('AFIP_CUIT', ''),
                pv=factura.pv,
                cbte_tipo=factura.cbte_tipo,
                number=factura.number,
                imp_total=factura.total,
                doc_tipo=factura.doc_tipo,
                doc_nro=factura.doc_nro,
                cae=factura.cae,
                fecha=localtime(factura.date).strftime('%Y-%m-%d'),
            )
        except Exception as e:
            logger.error(f'[AUTOCOBRO] No se pudo armar el QR de ARCA de la factura {factura.id}: {e}')
    return summary


# ── Conciliación de respaldo (tarea periódica) ───────────────────────────────

_reloj = time.monotonic  # se reemplaza en los tests


def reconcile_pending_payments():
    """Cierra tickets pagados en MP que el kiosco no llegó a confirmar y avisa los
    pagos que no se pueden aplicar.

    Acotada (#25): los tickets abiertos se consultan hasta PENDING_MAX_AGE desde
    el último QR; los anulados, cerrados en caja o ya cobrados por el autocobro,
    solo hasta que vence el QR + MARGEN_PAGO_TARDIO. Primero los abiertos (hay un
    cliente esperando). La vuelta se corta a los RECONCILE_MAX_SECONDS o con
    RECONCILE_MAX_FALLOS fallas seguidas de MP; lo que falta queda para la próxima."""
    stats = {'checked': 0, 'closed': 0, 'errors': 0, 'expired': 0, 'avisos': 0, 'cortada': False}
    if not mp_token():
        return stats
    from apps.ticket.models import AvisoPagoMP
    inicio = _reloj()
    limite_no_abierto = timedelta(minutes=QR_VALID_MINUTES) + MARGEN_PAGO_TARDIO

    candidatos = []
    for ticket_id in pending_ticket_ids():
        ticket = Ticket.objects.filter(pk=ticket_id).only('id', 'status').first()
        if not ticket:
            forget_ticket(ticket_id)
            continue
        if ticket.status == 'CLOSED' and get_mp_payment_id(ticket):
            # Cobrado por el autocobro: se mira hasta que vence su QR, por un segundo pago.
            hasta = vigilancia_hasta(ticket_id)
            if hasta is None or now() > hasta:
                forget_ticket(ticket_id)
                continue
            candidatos.append((2, ticket_id))
            continue
        if ticket.status != 'OPEN' and AvisoPagoMP.objects.filter(ticket_id=ticket_id).exists():
            # Ya quedó el aviso de su pago (#17): no se vuelve a consultar a MP.
            forget_ticket(ticket_id)
            continue
        qrs = get_qrs(ticket_id)
        last_qr = max((q['created_at'] for q in qrs), default=None)
        limite = PENDING_MAX_AGE if ticket.status == 'OPEN' else limite_no_abierto
        if not last_qr or now() - last_qr > limite:
            forget_ticket(ticket_id)
            stats['expired'] += 1
            continue
        candidatos.append((0 if ticket.status == 'OPEN' else 1, ticket_id))

    fallos_seguidos = 0
    for _, ticket_id in sorted(candidatos):
        if _reloj() - inicio > RECONCILE_MAX_SECONDS:
            stats['cortada'] = True
            logger.warning(f'[AUTOCOBRO] Conciliación cortada por tiempo ({RECONCILE_MAX_SECONDS} s); '
                           f'el resto queda para la próxima vuelta.')
            break
        stats['checked'] += 1
        try:
            pagos = find_approved_payments(ticket_id, timeout=RECONCILE_MP_TIMEOUT)
        except Exception as e:
            logger.warning(f'[AUTOCOBRO] Conciliación: MP no respondió para ticket {ticket_id}: {e}')
            stats['errors'] += 1
            fallos_seguidos += 1
            if fallos_seguidos >= RECONCILE_MAX_FALLOS:
                stats['cortada'] = True
                logger.warning('[AUTOCOBRO] Conciliación cortada: MP no responde.')
                break
            continue
        fallos_seguidos = 0
        if not pagos:
            continue
        proc = procesar_pagos_aprobados(ticket_id, pagos)
        stats['avisos'] += proc['avisos']
        result = proc['resultado']
        if result is None:
            continue
        if result['ok'] and result.get('closed_now'):
            stats['closed'] += 1
            logger.warning(f'[AUTOCOBRO] Conciliación cerró el ticket {ticket_id} (el kiosco no lo había confirmado).')
        elif not result['ok'] and result.get('aviso') is None:
            stats['errors'] += 1
    return stats
