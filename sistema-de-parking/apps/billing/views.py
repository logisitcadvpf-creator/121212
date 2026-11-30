"""
Vistas API para facturación (billing).

Endpoints:
    POST   /api/billing/              — Crear factura (AFIP → guardar → imprimir)
    GET    /api/billing/              — Listar facturas
    GET    /api/billing/{id}/         — Detalle de una factura
    POST   /api/billing/{id}/reprint/ — Reimprimir factura
"""

import io
import logging
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.http import HttpResponse, JsonResponse
from django.urls import reverse_lazy
from django.views import View
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from view_breadcrumbs import BaseBreadcrumbMixin

from .afip_service import AFIPService, AFIPAuthError, AFIPRequestError
from .conceptos import Abonados, asociacion
from .escpos_invoice import generate_invoice_escpos, _cfg
from .models import Factura, FiscalConfig
from .serializers import FacturaCreateSerializer, FacturaSerializer

logger = logging.getLogger(__name__)


def _fmt_ar(amount) -> str:
    """Formatea monto a formato argentino: '$10.000,00'. Acepta Decimal, float, int o str."""
    try:
        s = str(amount).strip()
        if ',' in s and '.' in s:
            if s.rfind(',') > s.rfind('.'):
                s = s.replace('.', '').replace(',', '.')
            else:
                s = s.replace(',', '')
        elif ',' in s:
            s = s.replace(',', '.')
        val = float(s)
        return f'${val:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')
    except Exception:
        return f'${amount}'


_CBTE_TIPO_MAP  = {6: 'FACTURA B', 1: 'FACTURA A', 8: 'NOTA DE CRÉDITO B', 3: 'NOTA DE CRÉDITO A'}
_CBTE_CODE_MAP  = {6: '006',      1: '001',      8: '008',              3: '003'}
_NC_TIPOS       = (3, 8)   # Tipos de comprobante que son notas de crédito
_PM_LABEL_MAP   = {
    'EFECTIVO':    'EFECTIVO',
    'TARJETA':     'TARJETA CRÉDITO',
    'DEBITO':      'TARJETA DÉBITO',
    'MERCADOPAGO': 'MERCADOPAGO',
    'OTRO':        'OTRO',
}


# ─── HTML views ───────────────────────────────────────────────────────────────

class BillingIndexView(LoginRequiredMixin, TemplateView):
    template_name = 'billing/index.html'
    login_url = 'login'


class BillingDataTablesView(LoginRequiredMixin, View):
    login_url = 'login'

    def get(self, request):
        from datetime import datetime, timedelta
        from django.db.models import Q
        from django.utils.timezone import localtime, make_aware

        draw   = int(request.GET.get('draw', 1))
        start  = int(request.GET.get('start', 0))
        length = int(request.GET.get('length', 20))
        search = request.GET.get('search[value]', '').strip()

        qs = Factura.objects.select_related('cashier', 'ticket').order_by('-date')
        total = qs.count()

        # Filtro por rango de fecha (hora local, para coincidir con la fecha que se
        # muestra en la tabla). 'date' se guarda en UTC, así que anclamos los
        # límites a la medianoche local y convertimos con make_aware.
        def _parse_day(value):
            try:
                return datetime.strptime(value.strip(), '%Y-%m-%d')
            except (ValueError, AttributeError):
                return None

        date_from = _parse_day(request.GET.get('date_from', ''))
        date_to   = _parse_day(request.GET.get('date_to', ''))
        if date_from:
            qs = qs.filter(date__gte=make_aware(datetime(date_from.year, date_from.month, date_from.day)))
        if date_to:
            end = make_aware(datetime(date_to.year, date_to.month, date_to.day)) + timedelta(days=1)
            qs = qs.filter(date__lt=end)

        if search:
            qs = qs.filter(
                Q(cae__icontains=search) |
                Q(customer_name__icontains=search) |
                Q(doc_nro__icontains=search) |
                Q(cashier__username__icontains=search) |
                Q(ticket__ticket_number__icontains=search) |
                Q(abono_de__icontains=search)
            )

        filtered = qs.count()
        page = list(qs[start:start + length])
        abonados = Abonados()

        # Facturas de esta página que ya tienen una nota de crédito con CAE:
        # deshabilitan la acción "Generar Nota de Crédito".
        nc_origen_ids = set(
            Factura.objects
            .filter(comprobante_asociado_id__in=[f.id for f in page])
            .exclude(cae='')
            .values_list('comprobante_asociado_id', flat=True)
        )

        rows = []
        for f in page:
            dl = localtime(f.date)
            receptor = (
                f.customer_name if f.customer_name
                else (f'CUIT {f.doc_nro}' if f.doc_nro and f.doc_nro != '0'
                      else 'Consumidor Final')
            )
            asociado_tipo, asociado = asociacion(f, abonados)
            rows.append({
                'id':             f.id,
                'date':           dl.strftime('%d/%m/%Y %H:%M'),
                'cbte_tipo':      f'{_CBTE_CODE_MAP.get(f.cbte_tipo, "?")} — {_CBTE_TIPO_MAP.get(f.cbte_tipo, str(f.cbte_tipo))}',
                'number':         f'{f.pv:05d}-{f.number:08d}' if f.number else '—',
                'receptor':       receptor,
                'total':          str(f.total),
                'payment_method': _PM_LABEL_MAP.get(f.payment_method, f.payment_method),
                'ticket':         asociado,
                'ticket_tipo':    asociado_tipo,
                'ticket_reentrante': bool(f.ticket_id and f.ticket.reentry_until),
                'abono_de':       f.abono_de,
                'cae':           f.cae or '',
                'cashier':        f.cashier.username if f.cashier else '—',
                'has_cae':        bool(f.cae),
                'doc_nro':        f.doc_nro or '',
                'customer_name':  f.customer_name or '',
                'es_nota_credito':  f.cbte_tipo in _NC_TIPOS,
                'has_nota_credito': f.id in nc_origen_ids,
            })

        return JsonResponse({'draw': draw, 'recordsTotal': total, 'recordsFiltered': filtered, 'data': rows})


class FacturaPDFView(LoginRequiredMixin, View):
    login_url = 'login'

    def get(self, request, pk):
        from django.http import Http404
        try:
            factura = Factura.objects.select_related('cashier', 'ticket').get(pk=pk)
        except Factura.DoesNotExist:
            raise Http404

        buf = _generate_factura_pdf(factura)
        resp = HttpResponse(buf, content_type='application/pdf')
        resp['Content-Disposition'] = f'inline; filename="factura_{factura.id}.pdf"'
        return resp


def _generate_factura_pdf(factura: Factura) -> io.BytesIO:
    """Genera PDF de la factura con formato 80mm (igual que el ticket térmico)."""
    from reportlab.pdfgen import canvas as pdf_canvas
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from django.utils.timezone import localtime
    import qrcode

    SEP = '-' * 32

    width   = 80 * mm
    n_items = len(factura.items) if factura.items else 1
    # Aumentar altura base por letra más grande (de 170 a 190)
    height  = (190 + n_items * 15) * mm

    buf = io.BytesIO()
    c   = pdf_canvas.Canvas(buf, pagesize=(width, height))
    y   = height - 4 * mm

    def line(text, bold=False, size=6.5, center=True, right=None):
        nonlocal y
        c.setFont('Helvetica-Bold' if bold else 'Helvetica', size)
        if right is not None:
            c.drawRightString(width - 2 * mm, y, right)
            c.drawString(2 * mm, y, text)
        elif center:
            c.drawCentredString(width / 2, y, text)
        else:
            c.drawString(2 * mm, y, text)
        # Ajustar espaciado según tamaño de fuente
        y -= size + (2.5 if size >= 9 else 1.5)

    def sep():
        line(SEP, size=6.5)

    dl = localtime(factura.date)

    # ── Encabezado ────────────────────────────────────────────────────────────
    line(_cfg('BILLING_COMPANY_NAME', 'MI EMPRESA'), bold=True, size=8)
    line(_cfg('BILLING_OWNER_NAME', 'SLIAK ADOLFO ISAAC'))
    cuit = _cfg('AFIP_CUIT', '').replace('-', '')
    if len(cuit) == 11:
        cuit_fmt = f'{cuit[:2]}-{cuit[2:10]}-{cuit[10]}'
    else:
        cuit_fmt = cuit
    line(f'CUIT Nro.: {cuit_fmt}')
    line(f'Ing. Brutos {_cfg("BILLING_ING_BRUTOS", "082087-03")}')
    line(f'Direccion: {_cfg("BILLING_ADDRESS", "CALLE FALSA 123")}')
    line(_cfg('BILLING_CITY', 'C.A.B.A.'))
    line(f'Inicio de Actividades: {_cfg("BILLING_START_DATE", "01/08/2002")}')
    line(_cfg('BILLING_IVA_CONDITION', 'IVA RESPONSABLE INSCRIPTO'))

    # Condición del receptor (solo cuando aporta info diferente al emisor)
    if factura.doc_tipo == 80 and factura.imp_op_ex:
        line('IVA EXENTO')
    elif factura.doc_tipo != 80:
        line('A CONSUMIDOR FINAL')
        # Mostrar IVA EXENTO también para consumidor final si aplica
        if factura.imp_op_ex and factura.imp_op_ex > 0:
            line('IVA EXENTO')

    sep()

    # ── Tipo y número ─────────────────────────────────────────────────────────
    tipo_code  = _CBTE_CODE_MAP.get(factura.cbte_tipo, str(factura.cbte_tipo))
    tipo_label = _CBTE_TIPO_MAP.get(factura.cbte_tipo, str(factura.cbte_tipo))
    line(f'Cod. {tipo_code} - {tipo_label}', bold=True, size=7.5)
    line(f'P.V. Nro. {factura.pv:05d} - Nro. T. {factura.number:08d}' if factura.number else f'P.V. Nro. {factura.pv:05d}')

    # Comprobante asociado (notas de crédito)
    if factura.comprobante_asociado_id and factura.comprobante_asociado:
        a = factura.comprobante_asociado
        a_label = _CBTE_TIPO_MAP.get(a.cbte_tipo, str(a.cbte_tipo))
        line(f'Comp. Asoc: {a_label} {a.pv:05d}-{a.number:08d}', size=6.5)

    # Salto de línea adicional antes de Fecha (más pronunciado)
    y -= 8

    date_str = dl.strftime('%d/%m/%Y')
    time_str = dl.strftime('%H:%M:%S')
    # Aumentar tamaño desde Fecha hasta EFECTIVO
    line(f'Fecha {date_str}', bold=True, size=9, center=False, right=f'Hora {time_str}')

    # Receptor con identificación
    if factura.doc_tipo != 99 and factura.doc_nro and factura.doc_nro != '0':
        if factura.customer_name:
            line(factura.customer_name, bold=True, size=9, center=False)
        cuit_raw = factura.doc_nro.replace('-', '')
        cuit_fmt = f'{cuit_raw[:2]}-{cuit_raw[2:10]}-{cuit_raw[10]}' if len(cuit_raw) == 11 else factura.doc_nro
        line(f'CUIT Nro.: {cuit_fmt}', bold=True, size=9, center=False)
        if factura.imp_op_ex:
            line('IVA EXENTO', bold=True, size=9, center=False)

    sep()

    # ── Ítems ─────────────────────────────────────────────────────────────────
    for item in (factura.items or []):
        # Descripción completa (N° de ticket entero), en dos renglones si hace falta.
        import textwrap
        desc = str(item.get('description', ''))
        amt  = _fmt_ar(item.get('amount', 0))
        renglones = textwrap.wrap(desc, 28) or ['']
        for r in renglones[:-1]:
            line(r, bold=True, size=9, center=False)
        line(renglones[-1], bold=True, size=9, center=False, right=amt)

    sep()

    # ── Desglose IVA (solo comprobante A gravado — exento no lleva desglose) ─
    if factura.cbte_tipo in (1, 3) and factura.imp_neto:
        line('SUBTOT.GRAVADO', bold=True, size=9, center=False, right=_fmt_ar(factura.imp_neto))
        line('Alic. 21%', bold=True, size=9, center=False, right=_fmt_ar(factura.imp_iva))
        sep()

    # ── Total ─────────────────────────────────────────────────────────────────
    line('TOTAL', bold=True, size=9, center=False, right=_fmt_ar(factura.total))

    # Régimen de Transparencia Fiscal al Consumidor (Ley 27.743): IVA contenido en B.
    if factura.cbte_tipo in (6, 8) and factura.imp_iva and factura.imp_iva > 0:
        line('Reg. Transparencia Fiscal al Consumidor (Ley 27.743)', size=6, center=False)
        line('', size=3)  # aire: el renglón grande que sigue no se pisa con la leyenda
        line('IVA contenido', bold=True, size=9, center=False, right=_fmt_ar(factura.imp_iva))

    sep()

    # ── Pago ──────────────────────────────────────────────────────────────────
    pm_label = _PM_LABEL_MAP.get(factura.payment_method, factura.payment_method)
    line('RECIBI(MOS)', bold=True, size=9, center=False)
    line(pm_label, bold=True, size=9, center=False, right=_fmt_ar(factura.total))

    sep()

    # ── Footer ────────────────────────────────────────────────────────────────
    line('147 TEL GRATUITO CABA AREA', center=False, size=6)
    line('DE DEFENSA Y PROT. AL CONS.', center=False, size=6)

    if factura.cashier:
        line(factura.cashier.username, center=False, right='', size=6)

    # ── QR AFIP ───────────────────────────────────────────────────────────────
    if factura.cae:
        try:
            qr_url = AFIPService.build_afip_qr_url(
                cuit=_cfg('AFIP_CUIT', ''),
                pv=factura.pv,
                cbte_tipo=factura.cbte_tipo,
                number=factura.number,
                imp_total=factura.total,
                doc_tipo=factura.doc_tipo,
                doc_nro=factura.doc_nro,
                cae=factura.cae,
                fecha=dl.strftime('%Y-%m-%d'),
            )
            qr = qrcode.QRCode(version=1, box_size=3, border=2)
            qr.add_data(qr_url)
            qr.make(fit=True)
            qr_img = qr.make_image(fill_color='black', back_color='white')
            qr_buf = io.BytesIO()
            qr_img.save(qr_buf, format='PNG')
            qr_buf.seek(0)
            qr_size = 20 * mm
            qr_x    = (width - qr_size) / 2
            y      -= 2 * mm
            c.drawImage(ImageReader(qr_buf), qr_x, y - qr_size, width=qr_size, height=qr_size)
            y -= qr_size + 3 * mm
        except Exception:
            pass

        # ── CAE ───────────────────────────────────────────────────────────────
        line(f'{factura.cae}   V: 1.00', center=False, size=6)

    c.showPage()
    c.save()
    buf.seek(0)
    return buf


class FacturaPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 200


class FacturaListCreateView(APIView):
    """
    GET  — Lista de facturas (más recientes primero, paginado).
    POST — Crea factura: obtiene CAE de AFIP, guarda y envía a imprimir.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        qs = Factura.objects.select_related('cashier', 'ticket').order_by('-date')
        paginator = FacturaPagination()
        page = paginator.paginate_queryset(qs, request)
        serializer = FacturaSerializer(page, many=True)
        return paginator.get_paginated_response(serializer.data)

    def post(self, request):
        serializer = FacturaCreateSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data

        # Resolver ticket opcional
        ticket = None
        ticket_id = data.get('ticket_id')
        if ticket_id:
            try:
                from apps.ticket.models import Ticket
                ticket = Ticket.objects.get(id=ticket_id)
            except Ticket.DoesNotExist:
                return Response({'error': f'Ticket {ticket_id} no encontrado.'}, status=status.HTTP_400_BAD_REQUEST)

        # Renovación de abono: se valida ANTES de pedir el CAE. La renovación se confirma
        # después de facturar y exige turno abierto, así que sin turno quedaría una
        # factura legal de una renovación que nunca se hizo.
        cliente = None
        abono_de = ''
        frequent_client_id = data.get('frequent_client_id')
        if frequent_client_id:
            from apps.cashier.models import Shift
            from apps.ticket.models import FrequentClient
            cliente = FrequentClient.objects.filter(id=frequent_client_id).first()
            if cliente is None:
                return Response({'error': 'El cliente del abono no existe.'}, status=status.HTTP_400_BAD_REQUEST)
            if not Shift.objects.filter(cashier=request.user, status='OPEN').exists():
                return Response({'error': 'Debes tener un turno abierto para renovar abonos.'},
                                status=status.HTTP_400_BAD_REQUEST)
            abono_de = f'{cliente.full_name} ({cliente.license_plate})'

        # Factura por afuera con "extender": la fecha se valida antes de pedir el CAE.
        extender_hasta = None
        if data.get('extender_hasta'):
            from datetime import datetime, time
            from django.utils.timezone import make_aware, now as ahora
            if not frequent_client_id:
                return Response({'error': 'Para extender el vencimiento hay que elegir el abonado.'},
                                status=status.HTTP_400_BAD_REQUEST)
            extender_hasta = make_aware(datetime.combine(data['extender_hasta'], time(23, 59, 59)))
            if extender_hasta <= ahora():
                return Response({'error': 'La fecha de vencimiento debe ser futura.'},
                                status=status.HTTP_400_BAD_REQUEST)

        # Obtener fecha del servidor (Argentina)
        from django.utils.timezone import now, localtime
        now_local = localtime(now())
        fecha_afip = now_local.strftime('%Y%m%d')   # 'YYYYMMDD' para AFIP

        # Punto de venta: el panel (FiscalConfig) manda; .env es fallback.
        pv = FiscalConfig.load().punto_venta or getattr(settings, 'AFIP_PV', 1)

        # ── Solicitar CAE a AFIP ───────────────────────────────────────
        cae = ''
        cae_expiry = None
        afip_error = ''
        number = 0

        try:
            afip = AFIPService()
            cae_info = afip.solicitar_cae(
                cbte_tipo=data['cbte_tipo'],
                pv=pv,
                doc_tipo=data['doc_tipo'],
                doc_nro=data['doc_nro'],
                imp_total=Decimal(str(data['total'])),
                imp_neto=Decimal(str(data['imp_neto'])),
                imp_iva=Decimal(str(data['imp_iva'])),
                fecha=fecha_afip,
                imp_op_ex=Decimal(str(data.get('imp_op_ex', '0'))),
                iva_exento=data.get('iva_exento', False),
            )
            number     = cae_info['number']
            cae        = cae_info['cae']
            cae_expiry = cae_info['cae_expiry']

        except (AFIPAuthError, AFIPRequestError) as e:
            logger.error(f'Error AFIP al solicitar CAE: {e}')
            afip_error = str(e)
            # Guardamos la factura igual pero sin CAE (para reintentar reimpresión)
            number = 0

        except Exception as e:
            logger.exception(f'Error inesperado AFIP: {e}')
            afip_error = f'Error inesperado: {e}'
            number = 0

        # ── Guardar en base de datos ───────────────────────────────────
        items_serializable = [
            {'description': str(i['description']), 'amount': str(i['amount'])}
            for i in data['items']
        ]

        # Turno abierto del cajero, para que la factura entre en su arqueo de cierre.
        from apps.cashier.models import Shift
        current_shift = Shift.objects.filter(
            cashier=request.user, status='OPEN'
        ).first()

        factura = Factura.objects.create(
            ticket=ticket,
            shift=current_shift,
            abonado=cliente,
            abono_de=abono_de,
            cbte_tipo=data['cbte_tipo'],
            pv=pv,
            number=number,
            doc_tipo=data['doc_tipo'],
            doc_nro=data['doc_nro'],
            customer_name=data.get('customer_name', ''),
            items=items_serializable,
            total=data['total'],
            imp_neto=data['imp_neto'],
            imp_iva=data['imp_iva'],
            imp_op_ex=data.get('imp_op_ex', Decimal('0')),
            payment_method=data['payment_method'],
            cae=cae,
            cae_expiry=cae_expiry,
            afip_error=afip_error,
            cashier=request.user,
            station_id=data.get('station_id', 'CAJA_01'),
        )

        # La factura es el registro del cobro: igual que en las renovaciones con
        # comprobante, no se crea movimiento de caja.
        if extender_hasta:
            cliente.subscription_end = extender_hasta
            cliente.is_active = True
            cliente.save()

        # ── Imprimir ───────────────────────────────────────────────────
        printed = False
        print_error = ''

        if cae and not data.get('skip_print', False) and getattr(settings, 'AUTO_PRINT_TICKETS', True):
            try:
                from apps.ticket.printer_redis_client import get_printer_client
                escpos_data = generate_invoice_escpos(factura)
                printer_client = get_printer_client()
                result = printer_client.send_print_job(
                    escpos_data=escpos_data,
                    station_id=factura.station_id,
                    copies=1,
                    job_metadata={
                        'factura_id': factura.id,
                        'cbte_tipo': factura.cbte_tipo,
                        'number': factura.number,
                        'cae': factura.cae,
                        'print_mode': 'escpos_invoice',
                    },
                )
                printed = result.get('success', False)
                if not printed:
                    print_error = result.get('error', 'Sin respuesta de impresora')
            except Exception as e:
                logger.error(f'Error imprimiendo factura {factura.id}: {e}')
                print_error = str(e)

        response_data = FacturaSerializer(factura).data
        response_data['printed'] = printed
        if print_error:
            response_data['print_error'] = print_error
        if afip_error:
            response_data['afip_error_detail'] = afip_error

        status_code = status.HTTP_201_CREATED if not afip_error else status.HTTP_207_MULTI_STATUS
        return Response(response_data, status=status_code)


class ClienteSearchView(APIView):
    """
    GET /api/billing/clientes/ — Busca clientes por CUIT o razón social.
    Combina historial de facturas + clientes frecuentes con CUIT cargado.
    ?q=     busca en doc_nro/customer_name (facturas) y cuit/razon_social/full_name (abonados)
    ?limit= máximo de resultados (default 10)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.db.models import Count, Max, Q
        from apps.ticket.models import FrequentClient

        q     = request.GET.get('q', '').strip()
        limit = min(int(request.GET.get('limit', 10)), 50)
        cuit_q = q.replace('-', '').replace(' ', '') if q else ''

        # ── 1. Facturas existentes ────────────────────────────────────
        fqs = (
            Factura.objects
            .filter(doc_tipo=80)
            .exclude(doc_nro='0').exclude(doc_nro='')
        )
        if q:
            fqs = fqs.filter(Q(doc_nro__icontains=cuit_q) | Q(customer_name__icontains=q))

        facturas_agg = (
            fqs.values('doc_nro', 'customer_name')
            .annotate(total_facturas=Count('id'), ultima_factura=Max('date'))
            .order_by('-ultima_factura')[:limit]
        )

        results = {}   # key: cuit_raw → dict
        for row in facturas_agg:
            cuit = row['doc_nro']
            cuit_fmt = f'{cuit[:2]}-{cuit[2:10]}-{cuit[10]}' if len(cuit) == 11 else cuit
            results[cuit] = {
                'doc_nro':        cuit,
                'cuit_fmt':       cuit_fmt,
                'customer_name':  row['customer_name'] or '',
                'total_facturas': row['total_facturas'],
                'ultima_factura': row['ultima_factura'].strftime('%d/%m/%Y %H:%M') if row['ultima_factura'] else '',
                'es_abonado':     False,
            }

        # ── 2. Clientes frecuentes con CUIT cargado ───────────────────
        fc_qs = FrequentClient.objects.exclude(cuit__isnull=True).exclude(cuit='')
        if q:
            fc_qs = fc_qs.filter(
                Q(cuit__icontains=cuit_q) |
                Q(razon_social__icontains=q) |
                Q(full_name__icontains=q)
            )
        else:
            fc_qs = fc_qs.order_by('-subscription_start')

        for fc in fc_qs[:limit]:
            cuit_raw = fc.cuit.replace('-', '').replace(' ', '')
            if not cuit_raw:
                continue
            cuit_fmt = f'{cuit_raw[:2]}-{cuit_raw[2:10]}-{cuit_raw[10]}' if len(cuit_raw) == 11 else cuit_raw
            nombre = fc.razon_social or fc.full_name
            if cuit_raw in results:
                results[cuit_raw]['es_abonado'] = True
                # Actualizar nombre con el de razon_social si está cargado
                if fc.razon_social:
                    results[cuit_raw]['customer_name'] = fc.razon_social
            else:
                results[cuit_raw] = {
                    'doc_nro':        cuit_raw,
                    'cuit_fmt':       cuit_fmt,
                    'customer_name':  nombre,
                    'total_facturas': 0,
                    'ultima_factura': '',
                    'es_abonado':     True,
                }

        # Ordenar: con facturas primero (por fecha desc), luego solo abonados
        sorted_results = sorted(
            results.values(),
            key=lambda x: (x['ultima_factura'] == '', x['ultima_factura']),
        )
        return Response(sorted_results[:limit])


class FacturaDetailView(APIView):
    """GET /api/billing/{id}/ — Detalle de una factura."""
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        try:
            factura = Factura.objects.select_related('cashier', 'ticket').get(pk=pk)
        except Factura.DoesNotExist:
            return Response({'error': 'Factura no encontrada.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(FacturaSerializer(factura).data)


class FacturaReprintView(APIView):
    """POST /api/billing/{id}/reprint/ — Reimprimir factura existente."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        try:
            factura = Factura.objects.select_related('cashier').get(pk=pk)
        except Factura.DoesNotExist:
            return Response({'error': 'Factura no encontrada.'}, status=status.HTTP_404_NOT_FOUND)

        if not factura.cae:
            return Response(
                {'error': 'La factura no tiene CAE. No se puede reimprimir.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        station_id = request.data.get('station_id', factura.station_id)

        try:
            from apps.ticket.printer_redis_client import get_printer_client
            escpos_data = generate_invoice_escpos(factura)
            printer_client = get_printer_client()
            result = printer_client.send_print_job(
                escpos_data=escpos_data,
                station_id=station_id,
                copies=1,
                job_metadata={
                    'factura_id': factura.id,
                    'cbte_tipo': factura.cbte_tipo,
                    'number': factura.number,
                    'cae': factura.cae,
                    'print_mode': 'escpos_invoice',
                    'is_reprint': True,
                },
            )

            if result.get('success'):
                return Response({
                    'success': True,
                    'message': f'Factura {factura} enviada a impresión.',
                    'job_id': result.get('job_id'),
                })
            else:
                return Response({
                    'success': False,
                    'error': result.get('error', 'Sin respuesta de impresora'),
                }, status=status.HTTP_502_BAD_GATEWAY)

        except Exception as e:
            logger.error(f'Error reimprimiendo factura {factura.id}: {e}')
            return Response({'success': False, 'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class NotaCreditoCreateView(APIView):
    """
    POST /api/billing/{id}/nota-credito/ — Emite una nota de crédito que anula
    la factura {id} por su importe total. Espeja ítems/importes/receptor de la
    original, la referencia como comprobante asociado, pide CAE a AFIP e imprime.
    """
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        from apps.billing.models import NOTA_CREDITO_TIPO

        try:
            original = Factura.objects.select_related('cashier', 'ticket').get(pk=pk)
        except Factura.DoesNotExist:
            return Response({'error': 'Factura no encontrada.'}, status=status.HTTP_404_NOT_FOUND)

        if not original.cae:
            return Response(
                {'error': 'La factura no tiene CAE; no se puede anular con nota de crédito.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if original.cbte_tipo in _NC_TIPOS:
            return Response(
                {'error': 'No se puede emitir una nota de crédito de otra nota de crédito.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        nc_tipo = NOTA_CREDITO_TIPO.get(original.cbte_tipo)
        if not nc_tipo:
            return Response(
                {'error': f'No hay nota de crédito definida para el comprobante tipo {original.cbte_tipo}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Evitar duplicar: si ya existe una NC con CAE para esta factura, no re-emitir.
        if original.notas_credito.exclude(cae='').exists():
            return Response(
                {'error': 'Esta factura ya tiene una nota de crédito emitida.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from django.utils.timezone import now, localtime
        fecha_afip = localtime(now()).strftime('%Y%m%d')

        pv = FiscalConfig.load().punto_venta or getattr(settings, 'AFIP_PV', 1)
        iva_exento = bool(original.imp_op_ex and original.imp_op_ex > 0)

        cae = ''
        cae_expiry = None
        afip_error = ''
        number = 0

        try:
            afip = AFIPService()
            cae_info = afip.solicitar_cae(
                cbte_tipo=nc_tipo,
                pv=pv,
                doc_tipo=original.doc_tipo,
                doc_nro=original.doc_nro,
                imp_total=original.total,
                imp_neto=original.imp_neto,
                imp_iva=original.imp_iva,
                fecha=fecha_afip,
                imp_op_ex=original.imp_op_ex,
                iva_exento=iva_exento,
                cbtes_asoc=[{'tipo': original.cbte_tipo, 'pv': original.pv, 'number': original.number}],
            )
            number     = cae_info['number']
            cae        = cae_info['cae']
            cae_expiry = cae_info['cae_expiry']

        except (AFIPAuthError, AFIPRequestError) as e:
            logger.error(f'Error AFIP al solicitar CAE (NC de factura {original.id}): {e}')
            afip_error = str(e)
        except Exception as e:
            logger.exception(f'Error inesperado AFIP (NC de factura {original.id}): {e}')
            afip_error = f'Error inesperado: {e}'

        # Turno abierto del cajero, para que la NC (devolución) entre en su arqueo.
        from apps.cashier.models import Shift
        current_shift = Shift.objects.filter(
            cashier=request.user, status='OPEN'
        ).first()

        nc = Factura.objects.create(
            ticket=original.ticket,
            shift=current_shift,
            abonado=original.abonado,
            abono_de=original.abono_de,
            historico=original.historico,
            cbte_tipo=nc_tipo,
            pv=pv,
            number=number,
            doc_tipo=original.doc_tipo,
            doc_nro=original.doc_nro,
            customer_name=original.customer_name,
            items=original.items,
            total=original.total,
            imp_neto=original.imp_neto,
            imp_iva=original.imp_iva,
            imp_op_ex=original.imp_op_ex,
            payment_method=original.payment_method,
            comprobante_asociado=original,
            cae=cae,
            cae_expiry=cae_expiry,
            afip_error=afip_error,
            cashier=request.user,
            station_id=original.station_id,
        )

        # ── Imprimir ───────────────────────────────────────────────────
        printed = False
        print_error = ''

        if cae and getattr(settings, 'AUTO_PRINT_TICKETS', True):
            try:
                from apps.ticket.printer_redis_client import get_printer_client
                escpos_data = generate_invoice_escpos(nc)
                printer_client = get_printer_client()
                result = printer_client.send_print_job(
                    escpos_data=escpos_data,
                    station_id=nc.station_id,
                    copies=1,
                    job_metadata={
                        'factura_id': nc.id,
                        'cbte_tipo': nc.cbte_tipo,
                        'number': nc.number,
                        'cae': nc.cae,
                        'print_mode': 'escpos_invoice',
                    },
                )
                printed = result.get('success', False)
                if not printed:
                    print_error = result.get('error', 'Sin respuesta de impresora')
            except Exception as e:
                logger.error(f'Error imprimiendo NC {nc.id}: {e}')
                print_error = str(e)

        response_data = FacturaSerializer(nc).data
        response_data['printed'] = printed
        if print_error:
            response_data['print_error'] = print_error
        if afip_error:
            response_data['afip_error_detail'] = afip_error

        status_code = status.HTTP_201_CREATED if not afip_error else status.HTTP_207_MULTI_STATUS
        return Response(response_data, status=status_code)


# ============================================================================
# Configuración Fiscal (datos de negocio + certificados AFIP, por panel)
# ============================================================================

def _read_uploaded_bytes(uploaded):
    """Lee el contenido del archivo subido y deja el puntero al inicio."""
    data = uploaded.read()
    try:
        uploaded.seek(0)
    except Exception:
        pass
    return data


def _cert_expiry_str(cert):
    """Fecha de vencimiento del cert, compatible con varias versiones de cryptography."""
    dt = getattr(cert, 'not_valid_after_utc', None) or getattr(cert, 'not_valid_after', None)
    try:
        return dt.strftime('%d/%m/%Y') if dt else ''
    except Exception:
        return ''


def _validate_cert(uploaded):
    """Valida que el archivo sea un certificado PEM. Retorna (ok, msg, info)."""
    from cryptography import x509
    try:
        cert = x509.load_pem_x509_certificate(_read_uploaded_bytes(uploaded))
    except Exception:
        return False, 'El certificado no es un PEM válido (.crt/.pem).', None
    info = {'subject': cert.subject.rfc4514_string(), 'not_valid_after': _cert_expiry_str(cert)}
    return True, '', info


def _validate_key(uploaded):
    """Valida que el archivo sea una clave privada PEM. Retorna (ok, msg)."""
    from cryptography.hazmat.primitives import serialization
    try:
        serialization.load_pem_private_key(_read_uploaded_bytes(uploaded), password=None)
        return True, ''
    except Exception:
        return False, 'La clave privada no es un PEM válido o está protegida con contraseña.'


def _cert_info(cfg):
    """Datos legibles del certificado cargado (CUIT del subject + vencimiento)."""
    if not cfg or not cfg.cert_file:
        return None
    from cryptography import x509
    try:
        with open(cfg.cert_file.path, 'rb') as f:
            cert = x509.load_pem_x509_certificate(f.read())
        return {'subject': cert.subject.rfc4514_string(), 'not_valid_after': _cert_expiry_str(cert)}
    except Exception:
        return None


class FiscalConfigView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Página de configuración fiscal (datos del emisor + certificados AFIP)."""
    template_name = 'billing/fiscal_config.html'
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True
    crumbs = [("Configuración", reverse_lazy("settings_index")), ("Facturación", None)]

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        cfg = FiscalConfig.load()
        ctx['cfg'] = cfg
        ctx['env_choices'] = FiscalConfig.ENV_CHOICES
        ctx['cert_info'] = _cert_info(cfg)
        return ctx


class UpdateFiscalConfigView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Guarda la configuración fiscal: datos de negocio + subida de cert/clave."""
    login_url = 'login'
    permission_required = 'settings.change_parkingsettings'
    raise_exception = True

    def post(self, request, *args, **kwargs):
        cfg = FiscalConfig.load()
        try:
            cfg.company_name = request.POST.get('company_name', cfg.company_name)
            cfg.owner_name = request.POST.get('owner_name', cfg.owner_name)
            cfg.cuit = request.POST.get('cuit', cfg.cuit)
            cfg.ing_brutos = request.POST.get('ing_brutos', cfg.ing_brutos)
            cfg.address = request.POST.get('address', cfg.address)
            cfg.city = request.POST.get('city', cfg.city)
            cfg.start_date = request.POST.get('start_date', cfg.start_date)
            cfg.iva_condition = request.POST.get('iva_condition', cfg.iva_condition)

            # Punto de venta: vacío = "no configurado" (None) → se usa el .env.
            pv_raw = (request.POST.get('punto_venta') or '').strip()
            if pv_raw == '':
                cfg.punto_venta = None
            else:
                try:
                    cfg.punto_venta = int(pv_raw)
                except (ValueError, TypeError):
                    return JsonResponse({'success': False, 'message': 'Punto de venta debe ser un número.'}, status=400)

            # Entorno: vacío = "no configurado" → se usa el .env.
            env = (request.POST.get('environment') or '').strip()
            if env != '' and env not in dict(FiscalConfig.ENV_CHOICES):
                return JsonResponse({'success': False, 'message': f'Entorno inválido: {env}'}, status=400)
            cfg.environment = env
            cfg.mock_mode = request.POST.get('mock_mode') == 'on'

            # Certificado (.crt/.pem) — validar antes de guardar
            cert_up = request.FILES.get('cert_file')
            if cert_up:
                ok, msg, _ = _validate_cert(cert_up)
                if not ok:
                    return JsonResponse({'success': False, 'message': msg}, status=400)
                if cfg.cert_file:
                    cfg.cert_file.delete(save=False)
                cfg.cert_file = cert_up
            elif request.POST.get('remove_cert') == 'on' and cfg.cert_file:
                cfg.cert_file.delete(save=False)
                cfg.cert_file = None

            # Clave privada (.key/.pem) — validar antes de guardar
            key_up = request.FILES.get('key_file')
            if key_up:
                ok, msg = _validate_key(key_up)
                if not ok:
                    return JsonResponse({'success': False, 'message': msg}, status=400)
                if cfg.key_file:
                    cfg.key_file.delete(save=False)
                cfg.key_file = key_up
            elif request.POST.get('remove_key') == 'on' and cfg.key_file:
                cfg.key_file.delete(save=False)
                cfg.key_file = None

            cfg.save()
            return JsonResponse({'success': True, 'message': 'Configuración fiscal actualizada correctamente'})
        except Exception as e:
            logger.error(f'Error guardando configuración fiscal: {e}', exc_info=True)
            return JsonResponse({'success': False, 'message': f'Error al guardar: {str(e)}'}, status=500)
