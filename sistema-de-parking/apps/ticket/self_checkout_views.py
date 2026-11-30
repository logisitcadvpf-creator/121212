import base64
import logging
import re
from datetime import timedelta
from django.utils.decorators import method_decorator
from django.utils.timezone import now
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse, HttpResponse, Http404
from django.shortcuts import get_object_or_404
from django.views import View
from django.views.generic import TemplateView
from django.urls import reverse
from django.conf import settings
from .models import Ticket
from .helpers import self_checkout_payments as payments
from .helpers import plate_match
from .helpers.pricing import calcular_precio, descuento_vigente, precio_con_descuento

logger = logging.getLogger('apps')

MSG_GO_TO_CASHIER = ('No pudimos confirmar su pago automáticamente. '
                     'Diríjase a la caja con el comprobante de Mercado Pago.')
MSG_UNAVAILABLE = 'El autopago no está disponible en este momento. Diríjase a la caja.'
MSG_NOT_FOUND = 'No encontramos su vehículo. Diríjase a la caja.'


# Búsqueda por patente (exacta o parecida): solo tickets abiertos que entraron en
# las últimas SELF_CHECKOUT_PLATE_SEARCH_HOURS (48 h por defecto). En producción hay
# cientos de tickets viejos sin cerrar: sin límite el kiosco podía mostrar uno de
# esos (otro auto, o el mismo de otro día). Solo el 0,2% de las estadías supera 48 h;
# esos van a la caja. Escaneando el ticket impreso no hay límite.


def _plate_search_since():
    return now() - timedelta(hours=getattr(settings, 'SELF_CHECKOUT_PLATE_SEARCH_HOURS', 48))


def _one_char_apart(a, b):
    """Mismo largo y un solo casillero distinto (misma regla C que los abonados)."""
    return plate_match.one_position_apart(a, b)


def _similar_open_ticket(plate):
    """Ticket abierto cuya patente difiere en un carácter de la buscada.

    Devuelve None si no hay ninguno, si hay más de uno (no se puede saber cuál
    es) o si el candidato no tiene foto (el cliente no tendría cómo confirmarlo).
    """
    if not 6 <= len(plate) <= 7:
        return None
    candidates = [
        t for t in Ticket.objects.filter(
            status='OPEN',
            entry_time__gte=_plate_search_since(),
        ).exclude(license_plate__startswith='SIN').only(
            'id', 'license_plate', 'entry_image', 'entry_image_category',
        )
        if _one_char_apart(plate, (t.license_plate or '').upper())
    ]
    if len(candidates) != 1:
        if candidates:
            logger.info(f"[AUTOCOBRO] Búsqueda '{plate}' ambigua: {len(candidates)} tickets parecidos, no se propone ninguno")
        return None
    ticket = candidates[0]
    if not (ticket.entry_image or ticket.entry_image_category):
        return None
    return Ticket.objects.get(pk=ticket.pk)


def _discount_payload(precio):
    """Línea del descuento para la pantalla del kiosco, o None."""
    discount = precio["discount"]
    if discount is None:
        return None
    return {
        "label": discount.label,
        "kind": discount.kind,
        "percent": float(discount.percent) if discount.percent is not None else None,
        "amount_off": float(precio["base"] - precio["total"]),
    }


class KioskAccessMixin:
    """Restringe el autocobro a las IPs de PEDESTAL_ALLOWED_IPS ('*' = todas)."""

    def dispatch(self, request, *args, **kwargs):
        allowed = [ip.strip() for ip in getattr(settings, 'PEDESTAL_ALLOWED_IPS', ['*']) if ip.strip()]
        if '*' not in allowed and request.META.get('REMOTE_ADDR') not in allowed:
            logger.warning(f"[AUTOCOBRO] Acceso rechazado desde {request.META.get('REMOTE_ADDR')} a {request.path}")
            return JsonResponse({"success": False, "error": "Acceso no permitido"}, status=403)
        return super().dispatch(request, *args, **kwargs)


def _closed_payload(ticket, factura=None):
    """Respuesta al kiosco para un ticket ya cerrado."""
    mp_payment_id = payments.get_mp_payment_id(ticket)
    if not mp_payment_id:
        # Lo cerró la caja (u otro medio): no es un pago del autocobro.
        return {"success": True, "status": "closed_elsewhere"}
    if factura is None:
        from apps.billing.models import Factura
        factura = Factura.objects.filter(ticket=ticket, station_id='AUTOCOBRO').order_by('-id').first()
    return {
        "success": True,
        "status": "approved",
        "receipt": {
            "ticket_id": ticket.id,
            "ticket_number": ticket.ticket_number,
            "amount": float(ticket.total_amount or 0),
            "mp_payment_id": mp_payment_id,
            "paid_at": ticket.exit_time.isoformat() if ticket.exit_time else None,
            "invoice": payments.invoice_summary(factura),
        },
    }


def _check_and_finalize(ticket):
    """Consulta MP y, si hay pago aprobado, cierra el ticket. Devuelve la respuesta al kiosco."""
    try:
        pagos = payments.find_approved_payments(ticket.id)
    except Exception as e:
        logger.warning(f'[AUTOCOBRO] MP no respondió al consultar ticket {ticket.id}: {e}')
        return {"success": False, "status": "pending", "error": "Sin respuesta de Mercado Pago"}
    # Los pagos que ya se usaron (ticket reabierto, aviso) no cuentan (#24): si no
    # queda ninguno nuevo, el cliente tiene que pagar un QR nuevo.
    result = payments.procesar_pagos_aprobados(ticket.id, pagos)['resultado'] if pagos else None
    if result is None:
        return {"success": True, "status": "pending"}
    if result['ok']:
        return _closed_payload(result['ticket'], result.get('factura'))
    return {"success": True, "status": "error", "message": MSG_GO_TO_CASHIER}


class SelfCheckoutView(KioskAccessMixin, TemplateView):
    template_name = "ticket/ticket/self_checkout.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['mp_public_key'] = getattr(settings, 'MP_PUBLIC_KEY', '')
        # Solo en pruebas (pago simulado, sin token de MP): impresora simulada para
        # probar el kiosco en una PC sin la impresora USB.
        context['simulated_printer'] = payments.mock_enabled()
        return context


class SelfCheckoutSearchAPI(KioskAccessMixin, View):
    def get(self, request, *args, **kwargs):
        search_value = request.GET.get('license_plate', '').strip().upper()

        if not search_value:
            return JsonResponse({"success": False, "error": "Requerido"}, status=400)

        ticket = None
        approximate = False
        is_ticket_number = search_value.startswith('T') and search_value[1:].isdigit()
        # 1) Número de ticket impreso (ej: T2608030245) — es lo que trae el QR del ticket
        if is_ticket_number:
            ticket = Ticket.objects.filter(ticket_number=search_value).order_by('-entry_time').first()
        # 2) Patente (solo tickets abiertos y recientes). Ya no se busca por ID interno:
        #    permitía recorrer todos los tickets y ver patentes y fotos ajenas.
        plate = re.sub(r'[^A-Z0-9]', '', search_value)
        if not ticket and plate:
            ticket = Ticket.objects.filter(
                license_plate=plate, status='OPEN', entry_time__gte=_plate_search_since(),
            ).order_by('-entry_time').first()
        # 3) Patente parecida: el OCR pudo leer mal un carácter.
        # Por patente (exacta o parecida) el kiosco no cobra: pide confirmar con las
        # fotos y reimprime el ticket, que el cliente escanea para pagar.
        if not ticket and not is_ticket_number:
            ticket = _similar_open_ticket(plate)
            approximate = ticket is not None
            if approximate:
                logger.info(f"[AUTOCOBRO] Búsqueda '{plate}' sin coincidencia exacta; "
                            f"se propone {ticket.ticket_number} ({ticket.license_plate}) para confirmar con foto")

        if not ticket:
            return JsonResponse({"success": True, "found": False, "message": MSG_NOT_FOUND})

        if ticket.status == 'ANULADO':
            # Anulado: no se cobra. Puede salir dentro de la tolerancia desde la anulación.
            vencida = ticket.tolerancia_vencida()
            return JsonResponse({"success": True, "found": True, "ticket": {
                "status": ticket.status,
                "voided": True,
                "pass_expired": False,
                "tolerance_expired": vencida,
                "message": ("Pasó el tiempo para salir. Diríjase a la caja." if vencida
                            else "Ticket anulado, puede salir."),
            }})

        if ticket.status != 'OPEN':
            # Solo el estado: no se exponen datos de tickets cerrados.
            return JsonResponse({"success": True, "found": True, "ticket": {
                "status": ticket.status,
                "pass_expired": ticket.es_pase() and not ticket.reentry_is_valid(),
                "tolerance_expired": ticket.tolerancia_vencida(),
            }})

        # Si ya se le generó un QR, puede que haya pagado y el kiosco no llegó a
        # confirmarlo (canceló, se reinició): consultar a MP antes de mostrarlo.
        if payments.mp_token() and payments.has_pending_qr(ticket.id):
            check = _check_and_finalize(ticket)
            if check.get("status") in ("approved", "error"):
                return JsonResponse({"success": True, "found": True, "payment": check})

        # Mismo cálculo que la preferencia de MP y el cierre: con el descuento
        # pre-marcado, si el ticket tiene uno vigente.
        precio = calcular_precio(ticket, descuento_vigente(ticket))
        return JsonResponse({
            "success": True,
            "found": True,
            "ticket": {
                "id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "license_plate": ticket.license_plate,
                "vehicle_type": ticket.vehicle_type.label if ticket.vehicle_type else 'N/A',
                "entry_time": ticket.entry_time.isoformat(),
                "status": ticket.status,
                "total_amount": float(precio["total"]),
                "base_amount": float(precio["base"]),
                "discount": _discount_payload(precio),
                "entry_image_url": ticket.entry_image.url if ticket.entry_image else None,
                "entry_image_category_url": ticket.entry_image_category.url if ticket.entry_image_category else None,
                "by_plate": ticket.ticket_number != search_value,
                "approximate": approximate,
                "searched": plate,
            }
        })


class SelfCheckoutMPPreferenceAPI(KioskAccessMixin, View):
    def get(self, request, id, *args, **kwargs):
        ticket = get_object_or_404(Ticket, id=id)
        if ticket.status != 'OPEN':
            return JsonResponse({"success": False, "error": "Ticket ya cerrado"}, status=400)

        # La hora del QR es la del cálculo: al pagar se cierra con esa misma hora y
        # el mismo descuento, así el monto cobrado es el de la preferencia.
        created_at = now()
        precio = calcular_precio(ticket, descuento_vigente(ticket), created_at)
        amount = precio["total"]
        discount_id = precio["discount"].id if precio["discount"] else None
        qr_descuento = {"discount_id": discount_id, "discount_percent": precio["percent"]}
        if amount <= 0:
            return JsonResponse({"success": False, "error": "Este ticket no tiene cargo. Diríjase a la caja."}, status=400)

        if not payments.mp_token():
            if payments.mock_enabled():
                mock_link = request.build_absolute_uri(reverse('ticket.self_checkout_mock_pay', kwargs={'id': ticket.id}))
                payments.register_qr(ticket.id, amount, created_at, 'SIMULADO', **qr_descuento)
                return JsonResponse({"success": True, "qr_data": mock_link, "is_mock": True, "amount": float(amount)})
            # Antes caía en modo simulado sin avisar: sin token, cualquiera salía gratis.
            logger.error('[AUTOCOBRO] MP_ACCESS_TOKEN no configurado: autocobro deshabilitado.')
            return JsonResponse({"success": False, "error": MSG_UNAVAILABLE}, status=503)

        try:
            res_data = payments.create_preference(ticket, amount, created_at)
        except Exception as e:
            logger.error(f'[AUTOCOBRO] Error creando preferencia MP para ticket {ticket.id}: {e}')
            return JsonResponse({"success": False, "error": "Error al generar el QR de pago"}, status=500)

        payments.register_qr(ticket.id, amount, created_at, res_data.get('id', ''), **qr_descuento)
        return JsonResponse({
            "success": True,
            "preference_id": res_data['id'],
            "qr_data": res_data['init_point'],
            "amount": float(amount)
        })


class SelfCheckoutCheckStatusAPI(KioskAccessMixin, View):
    def get(self, request, id, *args, **kwargs):
        ticket = get_object_or_404(Ticket, id=id)
        if ticket.status == 'CLOSED':
            return JsonResponse(_closed_payload(ticket))

        if not payments.mp_token():
            if payments.mock_enabled():
                return JsonResponse({"success": True, "status": "pending"})
            return JsonResponse({"success": False, "status": "error", "message": MSG_UNAVAILABLE})

        return JsonResponse(_check_and_finalize(ticket))


@method_decorator(csrf_exempt, name='dispatch')  # El kiosco no tiene sesión (igual que el pedestal)
class SelfCheckoutReprintAPI(KioskAccessMixin, View):
    """Reimpresión del ticket de ingreso en la impresora del propio kiosco.

    Se usa cuando el cliente no tiene su ticket: busca por patente, confirma con
    las fotos que es su vehículo y recién ahí se reimprime, para que lo escanee y
    pague. Recibe el ticket elegido y la patente que escribió; se vuelve a
    verificar que coincidan (exacta o a un carácter), así no sirve para imprimir
    tickets ajenos por número interno.

    Devuelve el ticket en ESC/POS (base64), en la versión compacta del kiosco
    (mismos datos que el del pedestal, menos papel); la página del kiosco lo
    manda por WebUSB a la impresora.
    """
    def post(self, request, *args, **kwargs):
        plate = re.sub(r'[^A-Z0-9]', '', request.POST.get('license_plate', '').upper())
        ticket_id = request.POST.get('ticket_id', '')
        if not plate or not ticket_id.isdigit():
            return JsonResponse({"success": False, "error": "Ingrese su patente."}, status=400)

        ticket = Ticket.objects.filter(
            id=int(ticket_id), status='OPEN', entry_time__gte=_plate_search_since(),
        ).first()
        ticket_plate = (ticket.license_plate or '').upper() if ticket else ''
        if not ticket or not (ticket_plate == plate or _one_char_apart(plate, ticket_plate)):
            return JsonResponse({"success": False, "error": MSG_NOT_FOUND}, status=404)

        try:
            from .escpos_printer import generate_ticket_escpos
            escpos_data = generate_ticket_escpos(ticket, compact=True)  # Versión corta del kiosco
        except Exception as e:
            logger.error(f"[AUTOCOBRO] Error generando reimpresión del ticket {ticket.id}: {e}")
            return JsonResponse({"success": False, "error": "Error interno al preparar la impresión."}, status=500)

        logger.info(f"[AUTOCOBRO] Reimpresión del ticket {ticket.ticket_number}")
        return JsonResponse({
            "success": True,
            "ticket_number": ticket.ticket_number,
            "escpos_b64": base64.b64encode(escpos_data).decode('ascii'),
        })


PARTIAL_CUT = b'V'  # GS V 1: corte parcial (deja una puntita sin cortar)


def _corte_parcial(escpos):
    """Cambia el corte total del final por uno parcial.

    La impresora del kiosco (Cashino EP-385C) no tiene presentador: con corte total
    el papel cae solo. Con corte parcial queda colgando de la boca hasta que el
    cliente lo tira, y recién ahí se separa."""
    from .escpos_printer import ESCPOSTicketGenerator as G
    if escpos.endswith(G.CUT):
        return escpos[:-len(G.CUT)] + PARTIAL_CUT
    return escpos


class SelfCheckoutPaidPrintAPI(KioskAccessMixin, View):
    """Lo que imprime el kiosco al terminar el pago: el ticket (marcado como
    pagado, para salir) y la factura del autocobro, ambos en ESC/POS (base64) y
    en versión compacta. Solo tickets pagados por el autocobro y dentro de los
    minutos posteriores al pago (no sirve para recorrer tickets ni facturas).

    La factura puede faltar (ARCA no respondió y quedó sin CAE): el ticket se
    devuelve igual y `invoice_error` explica qué hacer."""
    PRINT_WINDOW = timedelta(minutes=15)

    def get(self, request, id, *args, **kwargs):
        from apps.billing.models import Factura
        from apps.billing.escpos_invoice import generate_invoice_escpos
        from .escpos_printer import generate_ticket_escpos

        ticket = get_object_or_404(Ticket, id=id, status='CLOSED')
        if (not ticket.exit_time or now() - ticket.exit_time > self.PRINT_WINDOW
                or not payments.get_mp_payment_id(ticket)):
            return JsonResponse({"success": False, "error": "Para una copia, diríjase a la caja."}, status=403)

        try:
            ticket_escpos = generate_ticket_escpos(ticket, compact=True)
        except Exception as e:
            logger.error(f"[AUTOCOBRO] Error generando impresión del ticket pagado {ticket.id}: {e}")
            return JsonResponse({"success": False, "error": "Error al preparar la impresión."}, status=500)

        invoice_b64 = None
        invoice_error = ''
        factura = (Factura.objects
                   .filter(ticket=ticket, station_id='AUTOCOBRO')
                   .exclude(cae='')
                   .order_by('-id')
                   .first())
        if not factura:
            invoice_error = "La factura está en proceso. Si la necesita, solicítela en caja."
        else:
            try:
                invoice_b64 = base64.b64encode(_corte_parcial(generate_invoice_escpos(factura, compact=True))).decode('ascii')
            except Exception as e:
                logger.error(f"[AUTOCOBRO] Error generando impresión de la factura {factura.id}: {e}")
                invoice_error = "No se pudo preparar la factura. Solicítela en la caja."

        return JsonResponse({
            "success": True,
            "ticket_escpos_b64": base64.b64encode(_corte_parcial(ticket_escpos)).decode('ascii'),
            "invoice_escpos_b64": invoice_b64,
            "invoice_error": invoice_error,
        })


class SelfCheckoutMockPayAPI(KioskAccessMixin, View):
    """Pago simulado para pruebas. Solo existe con SELF_CHECKOUT_MOCK=True y sin token de MP."""
    def get(self, request, id, *args, **kwargs):
        if not payments.mock_enabled():
            raise Http404()
        ticket = get_object_or_404(Ticket, id=id)
        qrs = payments.get_qrs(ticket.id)
        amount = max((q['amount'] for q in qrs), default=precio_con_descuento(ticket, descuento_vigente(ticket)))
        fake_payment = {'id': f'SIMULADO-{ticket.id}-{int(now().timestamp())}', 'transaction_amount': float(amount)}
        result = payments.finalize_payment(ticket.id, fake_payment)
        if result['ok']:
            return HttpResponse("<h1>Pago simulado exitoso</h1><script>setTimeout(() => window.close(), 2000);</script>")
        return HttpResponse(f"<h1>No se pudo cerrar el ticket</h1><p>{result.get('reason')}</p>", status=409)
