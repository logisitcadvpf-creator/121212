from django.shortcuts import render
from django.contrib.auth.mixins import LoginRequiredMixin
from django.views.generic import TemplateView
from django.views import View
from django.http import JsonResponse
from django.utils.timezone import now, localtime, make_aware
from django.db.models import Sum, Count, Q, Exists, OuterRef
from datetime import timedelta, datetime
from decimal import Decimal

from apps.ticket.models import Ticket, FrequentClient, VehicleType
from apps.settings.models import user_hides_gratification
from view_breadcrumbs import BaseBreadcrumbMixin
from apps.home.views import IndexView
from .exports import build_xlsx_response, build_workbook_response, wants_xlsx


def _ticket_base(request):
    """Queryset base de tickets según el usuario: para quienes tienen oculta la
    gratificación, los tickets con ese método de pago se excluyen por completo
    (como si no existieran) de todo el dashboard y sus reportes."""
    if user_hides_gratification(getattr(request, 'user', None)):
        return Ticket.objects.exclude(payment_method='GRATIFICATION')
    return Ticket.objects.all()


_MONTHS_ES = [
    'enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio',
    'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre',
]


def _add_month(year, month, delta):
    """Suma `delta` meses a (year, month) y devuelve (year, month) normalizado."""
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


def _today_local():
    """00:00 de hoy en hora local (Buenos Aires). El negocio opera en hora local,
    así que "hoy" y los buckets de día se anclan a la medianoche local, no UTC."""
    return localtime(now()).replace(hour=0, minute=0, second=0, microsecond=0)


def _month_bucket_local(year, month):
    """Rango [inicio, fin) del mes en hora local, mismo criterio que el detalle
    por día. Se ancla a la medianoche local para coincidir con /billing/."""
    start = make_aware(datetime(year, month, 1))
    ny, nm = _add_month(year, month, 1)
    end = make_aware(datetime(ny, nm, 1))
    return start, end


def _system_first_month():
    """(year, month) del dato más antiguo del sistema (tickets, facturas y
    movimientos de caja). Es el tope hacia atrás del navegador de meses. Si no
    hay datos, devuelve el mes actual."""
    from apps.billing.models import Factura
    from apps.cashier.models import CashMovement

    candidates = []
    t = Ticket.objects.order_by('entry_time').values_list('entry_time', flat=True).first()
    f = Factura.objects.order_by('date').values_list('date', flat=True).first()
    m = CashMovement.objects.order_by('created_at').values_list('created_at', flat=True).first()
    for value in (t, f, m):
        if value:
            candidates.append(value)

    if not candidates:
        n = now()
        return n.year, n.month

    earliest = min(candidates)
    return earliest.year, earliest.month


def _parse_month(month_str):
    """Parsea 'YYYY-MM' → (year, month). Devuelve None si es inválido."""
    if not month_str:
        return None
    try:
        d = datetime.strptime(month_str, '%Y-%m')
    except ValueError:
        return None
    return d.year, d.month


def _parse_date_local(date_str):
    """Parsea 'YYYY-MM-DD' → datetime a las 00:00 hora local. None si es inválido."""
    if not date_str:
        return None
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d')
    except ValueError:
        return None
    return make_aware(datetime(d.year, d.month, d.day))


def _system_first_date_local():
    """00:00 hora local del día del dato más antiguo del sistema (tickets, facturas
    y movimientos). Es el tope hacia atrás de la ventana de ingresos."""
    from apps.billing.models import Factura
    from apps.cashier.models import CashMovement

    candidates = []
    t = Ticket.objects.order_by('entry_time').values_list('entry_time', flat=True).first()
    f = Factura.objects.order_by('date').values_list('date', flat=True).first()
    m = CashMovement.objects.order_by('created_at').values_list('created_at', flat=True).first()
    for value in (t, f, m):
        if value:
            candidates.append(value)

    base = min(candidates) if candidates else now()
    return localtime(base).replace(hour=0, minute=0, second=0, microsecond=0)


def _range_label(a, b):
    """Etiqueta legible de un rango de fechas (objetos date)."""
    if a == b:
        return f"{a.day} de {_MONTHS_ES[a.month - 1]}"
    if (a.year, a.month) == (b.year, b.month):
        return f"{a.day} al {b.day} de {_MONTHS_ES[b.month - 1]}"
    return (f"{a.day} de {_MONTHS_ES[a.month - 1]} "
            f"al {b.day} de {_MONTHS_ES[b.month - 1]}")


def _resolve_export_range(request):
    """Resuelve el rango a exportar desde los parámetros del request.

    Prioridad: ?start=&end= (rango o día si son iguales) > ?month=YYYY-MM > mes
    actual (default). Nunca exporta más allá de hoy. Devuelve
    (start_bucket, end_bucket_exclusivo, etiqueta_legible, nombre_archivo)."""
    today = _today_local()
    current = today

    start_p = _parse_date_local(request.GET.get('start'))
    end_p = _parse_date_local(request.GET.get('end'))
    month_p = _parse_month(request.GET.get('month'))

    if start_p and end_p:
        start_day, end_day = start_p, end_p
    else:
        y, m = month_p if month_p else (current.year, current.month)
        start_day, month_end = _month_bucket_local(y, m)
        end_day = month_end - timedelta(days=1)

    if end_day < start_day:
        start_day, end_day = end_day, start_day
    if end_day > today:
        end_day = today
    if start_day > today:
        start_day = today

    a, b = start_day.date(), end_day.date()
    label = _range_label(a, b)
    last_of_month = (_month_bucket_local(a.year, a.month)[1] - timedelta(days=1)).date()
    if a == b:
        stem = f"{a:%Y-%m-%d}"
    elif a.day == 1 and b == last_of_month:
        stem = f"{a:%Y-%m}"
    else:
        stem = f"{a:%Y-%m-%d}_a_{b:%Y-%m-%d}"

    return start_day, end_day + timedelta(days=1), label, stem


# Métodos de pago unificados: el ticket y la factura usan enums distintos; los
# mapeamos a categorías comunes para que el desglose por método de pago no
# duplique conceptos (Efectivo, Crédito, Débito, MercadoPago, …).
_PM_UNIFIED_TICKET = {
    'CASH':          'Efectivo',
    'CREDIT_CARD':   'Crédito',
    'DEBIT_CARD':    'Débito',
    'MERCADOPAGO':   'MercadoPago',
    'GRATIFICATION': 'Gratificación',
    'OTHER':         'Otro',
    # Ticket cerrado sin cobro (salida ≤5 min vía close-free): total 0 y sin
    # método de pago. No es "efectivo": es una cortesía por tiempo mínimo.
    None:            'Cortesía',
}
_PM_UNIFIED_FACTURA = {
    'EFECTIVO':    'Efectivo',
    'TARJETA':     'Crédito',
    'DEBITO':      'Débito',
    'MERCADOPAGO': 'MercadoPago',
    'OTRO':        'Otro',
}


def _tickets_with_factura(qs):
    """Restringe un queryset de tickets a los que tienen al menos un comprobante
    (vista fiscal). Usa Exists para no multiplicar filas al agregar montos."""
    from apps.billing.models import Factura
    return qs.filter(Exists(Factura.objects.filter(ticket=OuterRef('pk'))))


def _period_revenue(base, start, end, fiscal_only=False):
    """Ingreso real de [start, end). Delega en `_revenue_breakdown` para usar
    EXACTAMENTE el mismo criterio que el desglose por método/comprobante: tickets
    cerrados + facturas SIN ticket − notas de crédito (las NC ligadas anulan la
    venta del ticket), sin doble conteo. Así la barra, los KPIs y el detalle del
    día siempre dan el mismo total que el resto del reporte."""
    return _revenue_breakdown(start, end, base, fiscal_only)['total']


def _closed_count(base, start, end, fiscal_only=False):
    """Cantidad de tickets cerrados en [start, end); en vista fiscal cuenta solo
    los que tienen comprobante (coherente con la barra/modal)."""
    qs = base.filter(status="CLOSED", exit_time__gte=start, exit_time__lt=end)
    if fiscal_only:
        qs = _tickets_with_factura(qs)
    return qs.count()


def _renovaciones_sin_factura(start, end, fiscal_only=False):
    """Abonos cobrados sin comprobante: el movimiento de caja es su único registro.
    Las cortesías quedan afuera porque son en $0. Vista fiscal: solo lo facturado."""
    from apps.cashier.models import CashMovement

    if fiscal_only:
        return CashMovement.objects.none()
    return CashMovement.objects.filter(
        created_at__gte=start, created_at__lt=end, description__startswith='Renovación suscripción',
    ).exclude(amount=0)


def _total_facturado(facturas):
    """Suma de comprobantes con las notas de crédito restando."""
    from apps.billing.models import NC_CBTE_TIPOS

    total = facturas.aggregate(t=Sum('total'))['t'] or Decimal('0.00')
    notas = facturas.filter(cbte_tipo__in=NC_CBTE_TIPOS).aggregate(t=Sum('total'))['t'] or Decimal('0.00')
    return total - 2 * notas


def _revenue_breakdown(start, end, base=None, fiscal_only=False):
    """Desglose de ingresos de un período [start, end).

    Modelo de dinero SIN doble conteo: cada peso se cuenta una sola vez como un
    "evento de ingreso" y los desgloses son sólo agrupaciones del mismo conjunto,
    así que Σ(por método) = Σ(por comprobante) = total.

      - Abono sin factura → monto del movimiento de caja, igual que en el arqueo.
        Como la factura sin ticket, no tiene tipo de vehículo.

      - Ticket cerrado → monto = total_amount; método/vehículo del ticket; el
        comprobante es la factura vinculada (A/B) o "Sin comprobante".
      - Factura SIN ticket → ingreso adicional (no está en ningún ticket); monto =
        total; método de la factura; comprobante A/B. NO tiene tipo de vehículo:
        no entra en el desglose por vehículo, sino en `vehicle_income_reconciliation`.

    Por eso "Por tipo de vehículo" agrupa sólo ingresos por tickets. Para llegar
    al gran total hay que sumarle `vehicle_income_reconciliation` (facturas sin
    ticket). El resto de desgloses (método, comprobante) sí suman el total directo.

    Las facturas VINCULADAS a un ticket nunca se suman aparte: su plata ya está
    contada en el ticket. `base` es el queryset de tickets ya filtrado por
    visibilidad del usuario (ver `_ticket_base`).

    `fiscal_only`: vista fiscal para perfiles que ocultan la gratificación. Se
    excluyen por completo los tickets SIN comprobante (su monto sale del total),
    de modo que sólo se ve lo facturado."""
    from collections import defaultdict
    from apps.billing.models import Factura, CBTE_TIPO_LABELS, NC_CBTE_TIPOS

    if base is None:
        base = Ticket.objects.all()

    tickets = list(
        base.filter(status="CLOSED", exit_time__gte=start, exit_time__lt=end)
            .select_related('vehicle_type')
    )
    ticket_ids = [t.id for t in tickets]

    # Comprobantes vinculados a cada ticket. Separamos la factura de VENTA (primer
    # comprobante que NO es nota de crédito) de las NC ligadas: la NC anula/reduce
    # esa venta y se procesa aparte como un evento NEGATIVO explícito.
    linked_cbte = {}                    # ticket_id -> cbte_tipo de la factura de venta
    linked_ncs = defaultdict(list)      # ticket_id -> [ {cbte_tipo, payment_method, total}, ... ]
    if ticket_ids:
        # Las NC del autocobro sin turno corrigen un comprobante, no devuelven plata: el
        # cobro sigue en pie y el arqueo tampoco las descuenta.
        for f in (Factura.objects
                  .filter(ticket_id__in=ticket_ids)
                  .exclude(cbte_tipo__in=NC_CBTE_TIPOS, station_id='AUTOCOBRO', shift__isnull=True)
                  .order_by('ticket_id', 'date')
                  .values('ticket_id', 'cbte_tipo', 'payment_method', 'total')):
            if f['cbte_tipo'] in NC_CBTE_TIPOS:
                linked_ncs[f['ticket_id']].append(f)
            else:
                linked_cbte.setdefault(f['ticket_id'], f['cbte_tipo'])

    # Facturas SIN ticket emitidas en el período → ingreso adicional.
    facturas_solo = list(
        Factura.objects
        .filter(ticket__isnull=True, date__gte=start, date__lt=end)
        .values('cbte_tipo', 'payment_method', 'total')
    )

    pay = defaultdict(lambda: [0, 0.0])   # label -> [count, total]
    veh = defaultdict(lambda: [0, 0.0])
    cbte = defaultdict(lambda: [0, 0.0])
    cross = defaultdict(float)            # (comprobante, método) -> total
    pm_seen = set()
    facturado = [0, 0.0]                  # eventos CON comprobante fiscal
    no_facturado = [0, 0.0]              # tickets SIN comprobante
    tickets_con_factura = 0
    total = 0.0

    def _add(bucket, key, amount):
        bucket[key][0] += 1
        bucket[key][1] += amount

    def _event(pm_label, veh_label, cbte_label, amount, has_factura):
        nonlocal total, tickets_con_factura
        total += amount
        _add(pay, pm_label, amount)
        # veh_label=None → el ingreso no vino de un vehículo (factura sin ticket):
        # no ocupa fila en "Por tipo de vehículo". Ver reconciliación al final.
        if veh_label is not None:
            _add(veh, veh_label, amount)
        _add(cbte, cbte_label, amount)
        cross[(cbte_label, pm_label)] += amount
        pm_seen.add(pm_label)
        estado = facturado if has_factura else no_facturado
        estado[0] += 1
        estado[1] += amount

    closed_count = 0
    counted_ids = set()
    for t in tickets:
        ct = linked_cbte.get(t.id)
        has_factura = ct is not None
        if fiscal_only and not has_factura:
            continue  # vista fiscal: el ticket sin comprobante no se cuenta
        closed_count += 1
        counted_ids.add(t.id)
        if has_factura:
            tickets_con_factura += 1
        _event(
            _PM_UNIFIED_TICKET.get(t.payment_method, 'Sin especificar'),
            (t.vehicle_type.label if t.vehicle_type else None) or 'Sin especificar',
            CBTE_TIPO_LABELS.get(ct, str(ct)) if has_factura else 'Sin comprobante',
            float(t.total_amount or 0),
            has_factura,
        )

    # Notas de crédito LIGADAS a un ticket: anulan/reducen esa venta. Se registran
    # como su propio comprobante ("NOTA DE CRÉDITO A/B") con monto NEGATIVO, y restan
    # del total, del método de pago y del tipo de vehículo del ticket anulado. Solo
    # se netean las NC de tickets efectivamente contados (respeta la vista fiscal).
    ticket_by_id = {t.id: t for t in tickets}
    for tid in counted_ids:
        t = ticket_by_id[tid]
        for nc in linked_ncs.get(tid, ()):
            amount = -float(nc['total'] or 0)
            _event(
                _PM_UNIFIED_FACTURA.get(nc['payment_method'],
                                        _PM_UNIFIED_TICKET.get(t.payment_method, 'Otro')),
                (t.vehicle_type.label if t.vehicle_type else None) or 'Sin especificar',
                CBTE_TIPO_LABELS.get(nc['cbte_tipo'], str(nc['cbte_tipo'])),
                amount,
                True,
            )

    facturas_sueltas_total = 0.0
    for f in facturas_solo:
        # Las notas de crédito restan del ingreso (monto con signo negativo).
        sign = -1 if f['cbte_tipo'] in NC_CBTE_TIPOS else 1
        amount = sign * float(f['total'] or 0)
        facturas_sueltas_total += amount
        _event(
            _PM_UNIFIED_FACTURA.get(f['payment_method'], 'Otro'),
            None,  # factura sin ticket: no es un tipo de vehículo (ver reconciliación)
            CBTE_TIPO_LABELS.get(f['cbte_tipo'], str(f['cbte_tipo'])),
            amount,
            True,
        )

    renovaciones = list(_renovaciones_sin_factura(start, end, fiscal_only))
    for m in renovaciones:
        amount = float(m.amount)
        facturas_sueltas_total += amount
        _event(_PM_UNIFIED_TICKET.get(m.payment_method, 'Otro'), None, 'Sin comprobante', amount, False)

    def _rows(bucket):
        return [{'label': k, 'count': v[0], 'total': v[1]}
                for k, v in sorted(bucket.items(), key=lambda kv: kv[1][1], reverse=True)]

    # Matriz comprobante × método de pago: filas = comprobante (por monto desc),
    # columnas = métodos presentes (en orden canónico), celda = monto.
    _PM_ORDER = ['Efectivo', 'Crédito', 'Débito', 'MercadoPago',
                 'Gratificación', 'Otro', 'Cortesía', 'Sin especificar']
    columns = [pm for pm in _PM_ORDER if pm in pm_seen]
    columns += sorted(pm for pm in pm_seen if pm not in _PM_ORDER)
    row_order = [k for k, _ in sorted(cbte.items(), key=lambda kv: kv[1][1], reverse=True)]
    matrix_rows = [{
        'label': c,
        'count': cbte[c][0],
        'total': round(cbte[c][1], 2),
        'cells': [round(cross.get((c, pm), 0.0), 2) for pm in columns],
    } for c in row_order]
    col_totals = [round(sum(cross.get((c, pm), 0.0) for c in row_order), 2) for pm in columns]

    return {
        'closed_count': closed_count,
        'income_count': closed_count + len(facturas_solo) + len(renovaciones),
        'total': total,
        'payment_methods': _rows(pay),
        'vehicle_types': _rows(veh),
        # "Por tipo de vehículo" solo cuenta ingresos por tickets (con vehículo).
        # Las facturas sin ticket no son un vehículo: se listan aparte como línea
        # de reconciliación para que la tabla siga cerrando en el gran total.
        'vehicle_income_reconciliation': {
            'label': 'Sin ticket (abonos y otras facturas)',
            'count': len(facturas_solo) + len(renovaciones),
            'total': round(facturas_sueltas_total, 2),
        },
        'facturas': _rows(cbte),
        'comprobante_matrix': {
            'columns': columns,
            'rows': matrix_rows,
            'col_totals': col_totals,
            'grand_total': round(total, 2),
            'grand_count': sum(cbte[c][0] for c in row_order),
        },
        'billing_status': {
            'facturado': {'count': facturado[0], 'total': round(facturado[1], 2)},
            'no_facturado': {'count': no_facturado[0], 'total': round(no_facturado[1], 2)},
            'tickets_con_factura': tickets_con_factura,
            'tickets_sin_factura': closed_count - tickets_con_factura,
            'facturas_sueltas': len(facturas_solo) + len(renovaciones),
        },
    }


class DashboardView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    template_name = 'dashboard/parking_dashboard.html'
    login_url = 'login'
    parent_breadcrumb = IndexView
    crumbs = [
        ("Dashboard", None),
    ]


class ReportsHubView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """Centro de reportes. Las secciones se muestran según los módulos activos
    (active_modules, vía context processor): los reportes de un módulo solo
    aparecen si ese módulo está activo. Reutiliza los endpoints de reportes del
    dashboard (cada uno soporta ?format=xlsx)."""
    template_name = 'dashboard/reports.html'
    login_url = 'login'
    parent_breadcrumb = IndexView
    crumbs = [("Reportes", None)]


class DashboardKPIsView(LoginRequiredMixin, View):
    """
    Endpoint para obtener KPIs del dashboard
    """
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        today_start = _today_local()
        today_end = today_start + timedelta(days=1)
        base = _ticket_base(request)
        # Vista fiscal (perfil que oculta gratificación): solo lo facturado.
        fiscal_only = user_hides_gratification(request.user)

        # KPI 1: Tickets abiertos actualmente
        open_tickets = base.filter(status="OPEN").count()

        # KPI 2: Tickets cerrados hoy
        closed_today = _closed_count(base, today_start, today_end, fiscal_only)

        # KPI 3: Ingresos del día (mismo criterio que la barra: tickets +
        # facturas sueltas, sin doble conteo y respetando la vista fiscal).
        revenue_today = _period_revenue(base, today_start, today_end, fiscal_only)

        # KPI 4: Vehículos con estadía > 24h
        threshold_24h = now() - timedelta(hours=24)
        long_stay = base.filter(
            status="OPEN",
            entry_time__lt=threshold_24h
        ).count()

        # Calcular porcentajes de cambio (comparar con ayer)
        yesterday_start = today_start - timedelta(days=1)
        yesterday_end = today_start

        closed_yesterday = _closed_count(base, yesterday_start, yesterday_end, fiscal_only)
        revenue_yesterday = _period_revenue(base, yesterday_start, yesterday_end, fiscal_only)

        # KPI 5: Facturado hoy (suma de comprobantes emitidos hoy) y su % sobre
        # el ingreso del día.
        from apps.billing.models import Factura
        billed_today = _total_facturado(Factura.objects.filter(date__gte=today_start))
        billed_pct = round(float(billed_today) / float(revenue_today) * 100, 1) if revenue_today else 0.0

        # Calcular cambios porcentuales
        closed_change = self._calculate_percentage_change(closed_yesterday, closed_today)
        revenue_change = self._calculate_percentage_change(float(revenue_yesterday), float(revenue_today))

        return JsonResponse({
            'open_tickets': open_tickets,
            'closed_today': closed_today,
            'revenue_today': float(revenue_today),
            'long_stay': long_stay,
            'closed_change': closed_change,
            'revenue_change': revenue_change,
            'billed_today': float(billed_today),
            'billed_pct': billed_pct,
        })

    def _calculate_percentage_change(self, old_value, new_value):
        """Calcula el cambio porcentual entre dos valores"""
        if old_value == 0:
            return 100.0 if new_value > 0 else 0.0
        return round(((new_value - old_value) / old_value) * 100, 1)


class DashboardRevenueChartView(LoginRequiredMixin, View):
    """
    Endpoint para datos del gráfico de ingresos: una ventana de 7 días.

    Recibe ?end=YYYY-MM-DD (día más a la derecha de la ventana; default: hoy) y
    devuelve hasta 7 barras diarias que terminan en ese día. La ventana se puede
    deslizar de a 7 días con las flechas del gráfico; el tope hacia adelante es
    hoy y hacia atrás el inicio del sistema. Cada bucket de día es
    [00:00 local, +1 día), el mismo criterio que DashboardRevenueDayDetailView,
    para que el click en una barra (o en la fecha del eje) abra el detalle con
    números coincidentes. `nav` trae los límites y los `end` de prev/next.
    """
    login_url = 'login'
    SIZE = 7

    def get(self, request, *args, **kwargs):
        max_end = _today_local()  # hoy 00:00 hora local
        min_date = _system_first_date_local()
        # Menor `end` posible: garantiza 7 barras salvo que la historia sea más corta.
        min_end = min(max_end, min_date + timedelta(days=self.SIZE - 1))

        end = _parse_date_local(request.GET.get('end')) or max_end
        end = max(min_end, min(end, max_end))  # clamp

        start = end - timedelta(days=self.SIZE - 1)
        if start < min_date:
            start = min_date

        base = _ticket_base(request)
        # Vista fiscal (perfil que oculta gratificación): solo lo facturado, se
        # excluyen los tickets sin comprobante.
        fiscal_only = user_hides_gratification(request.user)
        days, dates, revenue = [], [], []
        day_start = start
        while day_start <= end:
            day_end = day_start + timedelta(days=1)
            days.append(day_start.strftime('%d/%m'))
            dates.append(day_start.strftime('%Y-%m-%d'))
            revenue.append(float(_period_revenue(base, day_start, day_end, fiscal_only)))
            day_start = day_end

        can_prev = start > min_date
        can_next = end < max_end

        def _clamp(dt):
            return max(min_end, min(dt, max_end))

        prev_end = _clamp(end - timedelta(days=self.SIZE)) if can_prev else None
        next_end = _clamp(end + timedelta(days=self.SIZE)) if can_next else None

        return JsonResponse({
            'mode': 'window',
            'days': days,
            'dates': dates,
            'revenue': revenue,
            'range_label': _range_label(start.date(), end.date()),
            'export_month': end.strftime('%Y-%m'),
            'nav': {
                'end': end.strftime('%Y-%m-%d'),
                'min_date': min_date.strftime('%Y-%m-%d'),
                'max_date': max_end.strftime('%Y-%m-%d'),
                'can_prev': can_prev,
                'can_next': can_next,
                'prev_end': prev_end.strftime('%Y-%m-%d') if prev_end else None,
                'next_end': next_end.strftime('%Y-%m-%d') if next_end else None,
            },
        })


class DashboardRevenueDayDetailView(LoginRequiredMixin, View):
    """
    Detalle de un día del gráfico de ingresos: cantidad de tickets cerrados y
    desglose por método de pago. Recibe ?date=YYYY-MM-DD (fecha local de la barra)
    y usa el mismo bucket [00:00 local, +1 día) que DashboardRevenueChartView, así
    los números coinciden exactamente con la barra clickeada y con /billing/.
    """
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        date_str = request.GET.get('date')
        if not date_str:
            return JsonResponse({'error': 'Parámetro "date" requerido'}, status=400)
        try:
            d = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return JsonResponse({'error': 'Formato de fecha inválido (YYYY-MM-DD)'}, status=400)

        day_start = make_aware(datetime(d.year, d.month, d.day))
        breakdown = _revenue_breakdown(
            day_start, day_start + timedelta(days=1), _ticket_base(request),
            fiscal_only=user_hides_gratification(request.user),
        )

        return JsonResponse({
            'date': date_str,
            'closed_count': breakdown['closed_count'],
            'income_count': breakdown['income_count'],
            'total': breakdown['total'],
            'payment_methods': breakdown['payment_methods'],
            'vehicle_types': breakdown['vehicle_types'],
            'vehicle_income_reconciliation': breakdown['vehicle_income_reconciliation'],
            'facturas': breakdown['facturas'],
            'comprobante_matrix': breakdown['comprobante_matrix'],
            'billing_status': breakdown['billing_status'],
        })


class DashboardVehicleTypesView(LoginRequiredMixin, View):
    """
    Endpoint para distribución de tipos de vehículos
    """
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        today_start = _today_local()

        # Contar tickets por tipo de vehículo (del día)
        vehicle_stats = _ticket_base(request).filter(
            entry_time__gte=today_start
        ).values('vehicle_type__label').annotate(
            count=Count('id')
        ).order_by('-count')

        labels = [stat['vehicle_type__label'] for stat in vehicle_stats]
        values = [stat['count'] for stat in vehicle_stats]

        # Calcular porcentajes
        total = sum(values)
        percentages = [round((v / total * 100), 1) if total > 0 else 0 for v in values]

        if wants_xlsx(request):
            return build_xlsx_response(
                'tipos_vehiculo_hoy.xlsx', 'Tipos de vehículo',
                ['Tipo de vehículo', 'Cantidad', '%'],
                [[labels[i], values[i], percentages[i]] for i in range(len(labels))],
            )

        return JsonResponse({
            'labels': labels,
            'values': values,
            'percentages': percentages
        })


class DashboardClientTypesView(LoginRequiredMixin, View):
    """
    Endpoint para clientes frecuentes vs regulares
    """
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        today_start = _today_local()

        # Obtener todos los tickets del día
        tickets_today = _ticket_base(request).filter(entry_time__gte=today_start)
        total_tickets = tickets_today.count()

        if total_tickets == 0:
            if wants_xlsx(request):
                return build_xlsx_response(
                    'clientes_frecuentes_vs_regulares_hoy.xlsx', 'Clientes',
                    ['Tipo de cliente', 'Cantidad', '%'],
                    [['Frecuentes', 0, 0], ['Regulares', 0, 0]],
                )
            return JsonResponse({
                'frequent': 0,
                'regular': 0,
                'frequent_percentage': 0,
                'regular_percentage': 0
            })

        # Contar clientes frecuentes activos.
        # Normalizamos las patentes (sin espacios, mayúsculas) en ambos lados: el
        # OCR puede guardar "ABC123" y el cliente frecuente cargarse como "ABC 123"
        # o en minúsculas; un match exacto fallaría y daría 0% frecuentes.
        def _norm_plate(plate):
            return ''.join((plate or '').split()).upper()

        frequent_plates = FrequentClient.objects.filter(
            is_active=True
        ).values_list('license_plate', flat=True)
        frequent_set = {_norm_plate(p) for p in frequent_plates if p}

        today_plates = tickets_today.values_list('license_plate', flat=True)
        frequent_count = sum(1 for p in today_plates if _norm_plate(p) in frequent_set)
        regular_count = total_tickets - frequent_count

        frequent_percentage = round((frequent_count / total_tickets) * 100, 1)
        regular_percentage = round((regular_count / total_tickets) * 100, 1)

        if wants_xlsx(request):
            return build_xlsx_response(
                'clientes_frecuentes_vs_regulares_hoy.xlsx', 'Clientes',
                ['Tipo de cliente', 'Cantidad', '%'],
                [['Frecuentes', frequent_count, frequent_percentage],
                 ['Regulares', regular_count, regular_percentage]],
            )

        return JsonResponse({
            'frequent': frequent_count,
            'regular': regular_count,
            'frequent_percentage': frequent_percentage,
            'regular_percentage': regular_percentage
        })


# ============================================================================
# Reportes adicionales (operación + ingresos) — últimos 7 días.
# No dependen de OCR ni de eventos de hardware.
# ============================================================================

def _last_7_days_start():
    """Inicio del rango de 7 días (incluye hoy) a las 00:00."""
    return (localtime(now()) - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)


class DashboardPaymentMethodsView(LoginRequiredMixin, View):
    """Ingresos por método de pago (últimos 7 días). Mismo modelo que la barra:
    tickets + facturas sueltas, sin doble conteo y respetando la vista fiscal."""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        start = _last_7_days_start()
        end = _today_local() + timedelta(days=1)
        breakdown = _revenue_breakdown(
            start, end, _ticket_base(request),
            fiscal_only=user_hides_gratification(request.user),
        )

        labels, values = [], []
        for r in breakdown['payment_methods']:
            if r['total'] <= 0:
                continue
            labels.append(r['label'])
            values.append(r['total'])

        total = sum(values)
        percentages = [round(v / total * 100, 1) if total else 0 for v in values]

        if wants_xlsx(request):
            return build_xlsx_response(
                'ingresos_por_metodo_pago.xlsx', 'Método de pago',
                ['Método de pago', 'Ingresos', '%'],
                [[labels[i], values[i], percentages[i]] for i in range(len(labels))],
            )

        return JsonResponse({'labels': labels, 'values': values, 'percentages': percentages})


class DashboardRevenueByVehicleView(LoginRequiredMixin, View):
    """Ingresos por tipo de vehículo (últimos 7 días). Mismo modelo que la barra;
    las facturas sueltas caen en "Sin vehículo"."""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        start = _last_7_days_start()
        end = _today_local() + timedelta(days=1)
        breakdown = _revenue_breakdown(
            start, end, _ticket_base(request),
            fiscal_only=user_hides_gratification(request.user),
        )

        labels, values = [], []
        for r in breakdown['vehicle_types']:
            if r['total'] <= 0:
                continue
            labels.append(r['label'])
            values.append(r['total'])

        if wants_xlsx(request):
            return build_xlsx_response(
                'ingresos_por_tipo_vehiculo.xlsx', 'Ingresos por vehículo',
                ['Tipo de vehículo', 'Ingresos'],
                [[labels[i], values[i]] for i in range(len(labels))],
            )

        return JsonResponse({'labels': labels, 'values': values})


class DashboardOccupancyByHourView(LoginRequiredMixin, View):
    """Cantidad de ingresos por hora del día (últimos 7 días)."""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        start = _last_7_days_start()
        counts = [0] * 24
        entry_times = _ticket_base(request).filter(
            entry_time__gte=start
        ).values_list('entry_time', flat=True)
        for et in entry_times:
            if et:
                counts[localtime(et).hour] += 1

        labels = [f"{h:02d}h" for h in range(24)]

        if wants_xlsx(request):
            return build_xlsx_response(
                'ocupacion_por_hora.xlsx', 'Ocupación por hora',
                ['Hora', 'Ingresos'],
                [[labels[h], counts[h]] for h in range(24)],
            )

        return JsonResponse({'labels': labels, 'values': counts})


class DashboardStayDurationView(LoginRequiredMixin, View):
    """Distribución de la estadía de los tickets cerrados (últimos 7 días)."""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        start = _last_7_days_start()
        labels = ['< 1h', '1-3h', '3-6h', '6-24h', '> 24h']
        values = [0, 0, 0, 0, 0]
        total_hours = 0.0
        count = 0

        rows = (_ticket_base(request)
                .filter(status='CLOSED', exit_time__gte=start,
                        entry_time__isnull=False, exit_time__isnull=False)
                .values_list('entry_time', 'exit_time'))
        for entry, exit in rows:
            hours = (exit - entry).total_seconds() / 3600
            if hours < 0:
                continue
            total_hours += hours
            count += 1
            if hours < 1:
                values[0] += 1
            elif hours < 3:
                values[1] += 1
            elif hours < 6:
                values[2] += 1
            elif hours < 24:
                values[3] += 1
            else:
                values[4] += 1

        avg_hours = round(total_hours / count, 1) if count else 0

        if wants_xlsx(request):
            rows = [[labels[i], values[i]] for i in range(len(labels))]
            rows.append(['Estadía promedio (h)', avg_hours])
            return build_xlsx_response(
                'distribucion_estadia.xlsx', 'Estadía',
                ['Rango de estadía', 'Tickets'],
                rows,
            )

        return JsonResponse({'labels': labels, 'values': values, 'avg_hours': avg_hours})


class DashboardBillingSplitView(LoginRequiredMixin, View):
    """Facturado vs No facturado (últimos 7 días).

    Facturado = comprobantes emitidos, con las notas de crédito restando. No
    facturado = tickets cerrados sin factura asociada + abonos cobrados sin factura."""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        from apps.billing.models import Factura

        start = _last_7_days_start()
        facturado = _total_facturado(Factura.objects.filter(date__gte=start))
        # Vista fiscal: lo que no tiene comprobante no se muestra (queda en 0).
        fiscal_only = user_hides_gratification(request.user)
        if fiscal_only:
            tickets_sin_factura = Decimal('0.00')
        else:
            tickets_sin_factura = _ticket_base(request).filter(
                status='CLOSED', exit_time__gte=start, facturas__isnull=True
            ).aggregate(t=Sum('total_amount'))['t'] or Decimal('0.00')
        abonos = _renovaciones_sin_factura(start, now(), fiscal_only).aggregate(
            t=Sum('amount'))['t'] or Decimal('0.00')

        no_facturado = float(tickets_sin_factura) + float(abonos)
        labels = ['Facturado', 'No facturado']
        values = [float(facturado), no_facturado]
        total = sum(values)
        percentages = [round(v / total * 100, 1) if total else 0 for v in values]

        if wants_xlsx(request):
            return build_xlsx_response(
                'facturado_vs_no_facturado.xlsx', 'Facturación',
                ['Concepto', 'Monto', '%'],
                [[labels[i], values[i], percentages[i]] for i in range(len(labels))],
            )

        return JsonResponse({'labels': labels, 'values': values, 'percentages': percentages})


class DashboardBillingTypesView(LoginRequiredMixin, View):
    """Monto facturado por tipo de comprobante (Factura A vs B), últimos 7 días."""
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        from collections import defaultdict
        from apps.billing.models import Factura, CBTE_TIPO_LABELS, NC_CBTE_TIPOS, NC_BASE_TIPO

        start = _last_7_days_start()
        stats = (Factura.objects
                 .filter(date__gte=start)
                 .values('cbte_tipo')
                 .annotate(total=Sum('total')))

        # Netear cada NC contra su factura base (NC A→A, NC B→B).
        netted = defaultdict(float)
        for s in stats:
            base = NC_BASE_TIPO.get(s['cbte_tipo'], s['cbte_tipo'])
            sign = -1 if s['cbte_tipo'] in NC_CBTE_TIPOS else 1
            netted[base] += sign * float(s['total'] or 0)

        labels, values = [], []
        for cbte_tipo, amount in sorted(netted.items(), key=lambda kv: kv[1], reverse=True):
            if amount <= 0:
                continue
            labels.append(CBTE_TIPO_LABELS.get(cbte_tipo, str(cbte_tipo)))
            values.append(amount)

        total = sum(values)
        percentages = [round(v / total * 100, 1) if total else 0 for v in values]

        if wants_xlsx(request):
            return build_xlsx_response(
                'facturacion_por_tipo.xlsx', 'Facturación por tipo',
                ['Tipo de comprobante', 'Monto', '%'],
                [[labels[i], values[i], percentages[i]] for i in range(len(labels))],
            )

        return JsonResponse({'labels': labels, 'values': values, 'percentages': percentages})


def _con_total(filas):
    """Agrega una fila TOTAL que suma las columnas numéricas de cada tabla del Excel."""
    if not filas:
        return filas
    total = ['TOTAL']
    for columna in range(1, len(filas[0])):
        valores = [f[columna] for f in filas]
        numericos = all(isinstance(v, (int, float)) for v in valores)
        total.append(round(sum(valores), 2) if numericos else '')
    return filas + [total]


def _conciliacion_facturas(facturas, facturado):
    """Explica por qué el total de la hoja Facturas difiere del "Facturado" del Resumen.

    La hoja lista todos los comprobantes emitidos. El Resumen cuenta cobros: un ticket
    facturado dos veces se cobró una sola vez, y una corrección de IVA no mueve plata.
    Devuelve las filas, o [] si los dos totales coinciden.
    """
    from apps.billing.models import Factura, NC_CBTE_TIPOS

    hoja = duplicadas = correcciones = 0.0
    for f in facturas:
        monto = float(f.total or 0)
        if f.cbte_tipo in NC_CBTE_TIPOS:
            hoja -= monto
            if f.ticket_id and f.station_id == 'AUTOCOBRO' and f.shift_id is None:
                correcciones -= monto
        else:
            hoja += monto
            if f.ticket_id and Factura.objects.filter(ticket_id=f.ticket_id, date__lt=f.date).exclude(
                    cbte_tipo__in=NC_CBTE_TIPOS).exists():
                duplicadas += monto
    if abs(hoja - facturado) < 0.01:
        return []
    filas = [['Facturado (cobros con comprobante)', round(facturado, 2)]]
    if duplicadas:
        filas.append(['Segunda factura de un mismo ticket (se cobró una sola vez)', round(duplicadas, 2)])
    if correcciones:
        filas.append(['Notas de crédito por corrección de IVA del autocobro (no devuelven plata)', round(correcciones, 2)])
    resto = hoja - facturado - duplicadas - correcciones
    if abs(resto) >= 0.01:
        filas.append(['Comprobantes con fecha de otro mes que su ticket', round(resto, 2)])
    filas.append(['TOTAL de la hoja Facturas', round(hoja, 2)])
    return filas


class DashboardMonthExportView(LoginRequiredMixin, View):
    """Exporta TODO el mes seleccionado a un único Excel con varias hojas:

      - Resumen: ingresos por día, por método de pago, por tipo de vehículo, y
        facturado vs no facturado.
      - Tickets: cada ticket cerrado del mes.
      - Abonos: todas las renovaciones, con factura y sin factura (gratificación,
        cortesía y cobros sin comprobante).
      - Facturas: comprobantes A/B emitidos en el mes, con totales.

    Recibe ?start=YYYY-MM-DD&end=YYYY-MM-DD (rango o día), ?month=YYYY-MM, o
    nada (mes actual por default). El rango usa el mismo bucket de día local del
    gráfico, para que los números coincidan con lo que se ve en pantalla.
    """
    login_url = 'login'

    def get(self, request, *args, **kwargs):
        from apps.billing.conceptos import es_renovacion_de_abono
        from apps.billing.models import Factura, CBTE_TIPO_LABELS
        from apps.cashier.models import CashMovement

        start, end, label, stem = _resolve_export_range(request)

        base = _ticket_base(request)
        fiscal_only = user_hides_gratification(request.user)

        tickets = base.filter(status='CLOSED', exit_time__gte=start, exit_time__lt=end)
        if fiscal_only:  # vista fiscal: solo tickets con comprobante
            tickets = _tickets_with_factura(tickets)
        abonos = (CashMovement.objects
                  .filter(created_at__gte=start, created_at__lt=end,
                          description__startswith='Renovación suscripción')
                  .order_by('created_at'))
        if fiscal_only:  # vista fiscal: solo lo facturado
            abonos = abonos.none()
        facturas = Factura.objects.filter(date__gte=start, date__lt=end).select_related('ticket').order_by('date')
        abonos_facturados = [f for f in facturas if es_renovacion_de_abono(f)]

        breakdown = _revenue_breakdown(start, end, base, fiscal_only)

        sheets = [
            self._resumen_sheet(start, end, label, base, abonos, abonos_facturados, breakdown, fiscal_only, facturas),
            self._tickets_sheet(tickets, base, start, end, fiscal_only),
            self._abonos_sheet(abonos, abonos_facturados, CBTE_TIPO_LABELS),
            self._facturas_sheet(facturas, CBTE_TIPO_LABELS),
        ]

        return build_workbook_response(f'reporte_parking_{stem}.xlsx', sheets)

    # ------------------------------------------------------------------ hojas
    def _resumen_sheet(self, range_start, range_end, range_label, base, abonos, abonos_facturados,
                       breakdown, fiscal_only, facturas):
        from apps.billing.models import NC_CBTE_TIPOS

        # Ingresos por día (mismo criterio que la barra: tickets + facturas sueltas).
        day_rows = []
        day_start = range_start
        while day_start < range_end:
            day_end = day_start + timedelta(days=1)
            total = _period_revenue(base, day_start, day_end, fiscal_only)
            day_rows.append([day_start.strftime('%d/%m'), float(total)])
            day_start = day_end

        pm_rows = [[r['label'], r['count'], r['total']] for r in breakdown['payment_methods']]
        vt_rows = [[r['label'], r['count'], r['total']] for r in breakdown['vehicle_types']]
        # Las facturas sin ticket no son un vehículo: van como línea de
        # reconciliación para que "Por tipo de vehículo" cierre en el gran total.
        recon = breakdown['vehicle_income_reconciliation']
        if recon['count'] or recon['total']:
            vt_rows.append([recon['label'], recon['count'], recon['total']])
        cbte_rows = [[r['label'], r['count'], r['total']] for r in breakdown['facturas']]

        # "Facturado (A/B)" y "Sin factura" se DERIVAN del mismo desglose
        # (breakdown) para que siempre reconcilien con "Por tipo de comprobante" y
        # sumen exactamente el total del período. Antes "Facturado" re-sumaba
        # Factura.total en bruto: contaba las notas de crédito como facturación
        # positiva (una venta anulada quedaba sumada dos veces: la factura y su NC),
        # lo que generaba una diferencia contra la suma de Factura A + Factura B.
        # "Sin factura" = fila "Sin comprobante" del desglose (en vista
        # fiscal esa fila no existe, así que queda en 0, igual que antes).
        sin_comprobante = next(
            (r['total'] for r in breakdown['facturas'] if r['label'] == 'Sin comprobante'),
            0.0,
        )
        facturado = breakdown['total'] - sin_comprobante
        tickets_no_fact = sin_comprobante
        abonos_total = abonos.aggregate(t=Sum('amount'))['t'] or Decimal('0.00')
        # Las cortesías quedan en $0: no son un cobro, pero están en la hoja Abonos.
        abonos_pagados = abonos.filter(amount__gt=0).count()
        abonos_sin_cargo = abonos.count() - abonos_pagados
        abonos_facturados_total = sum(
            (-1 if f.cbte_tipo in NC_CBTE_TIPOS else 1) * float(f.total or 0) for f in abonos_facturados
        )

        conciliacion = _conciliacion_facturas(facturas, float(facturado))

        return {
            'title': 'Resumen',
            'sections': [
                {'heading': f"Ingresos por día — {range_label}",
                 'headers': ['Día', 'Ingresos'],
                 'rows': _con_total(day_rows) or [['Sin datos', 0]]},
                {'heading': 'Por método de pago',
                 'headers': ['Método de pago', 'Cantidad', 'Monto'],
                 'rows': _con_total(pm_rows) or [['Sin datos', 0, 0]]},
                {'heading': 'Por tipo de vehículo',
                 'headers': ['Tipo de vehículo', 'Cantidad', 'Monto'],
                 'rows': _con_total(vt_rows) or [['Sin datos', 0, 0]]},
                {'heading': 'Por tipo de comprobante',
                 'headers': ['Comprobante', 'Cantidad', 'Monto'],
                 'rows': _con_total(cbte_rows) or [['Sin datos', 0, 0]]},
                {'heading': 'Facturación',
                 'headers': ['Concepto', 'Monto'],
                 'rows': [
                     ['Facturado (comprobantes A/B)', float(facturado)],
                     ['Sin factura (tickets y abonos)', float(tickets_no_fact)],
                     ['TOTAL del período (tickets + abonos + facturas)', float(breakdown['total'])],
                 ]},
                {'heading': 'Abonos (ya incluidos en el total del período)',
                 'headers': ['Concepto', 'Cantidad', 'Monto'],
                 'rows': _con_total([
                     ['Abonos mensuales (sin factura)', abonos_pagados, float(abonos_total)],
                     *([['Abonos sin cargo (cortesía, $0)', abonos_sin_cargo, 0]] if abonos_sin_cargo else []),
                     ['Abonos mensuales (con factura)', len(abonos_facturados), abonos_facturados_total],
                 ])},
                *([{'heading': 'Facturado contra hoja Facturas',
                    'headers': ['Concepto', 'Monto'],
                    'rows': conciliacion}] if conciliacion else []),
            ],
        }

    def _tickets_sheet(self, tickets, base, start, end, fiscal_only):
        """Secuencia completa del mes (#9): todos los tickets en orden de número, con
        una columna Estado, más los números eliminados. Solo visualización: el Monto
        aparece en los tickets que ya suma el reporte (`tickets`, los cerrados del mes)
        y el TOTAL es la misma suma de siempre."""
        from apps.billing.models import Factura
        from apps.ticket.helpers.secuencia import secuencia_tickets

        labels_map = dict(Ticket.PAYMENT_METHOD_CHOICES)
        visibles = base
        if fiscal_only:  # vista fiscal: los cobrados sin comprobante no se muestran
            con_factura = Exists(Factura.objects.filter(ticket=OuterRef('pk')))
            visibles = base.filter(~Q(status='CLOSED') | con_factura)

        rows = []
        for fila in secuencia_tickets(start, end, base=visibles,
                                      contados=tickets.values_list('pk', flat=True)):
            t = fila.ticket
            if t is None:
                rows.append([fila.numero, '', '', '', '', fila.leyenda, ''])
                continue
            cobrado = t.status == 'CLOSED'
            rows.append([
                fila.numero,
                localtime(t.exit_time).strftime('%d/%m/%Y %H:%M') if cobrado and t.exit_time else '',
                t.license_plate or '',
                t.vehicle_type.label if t.vehicle_type_id else '',
                (labels_map.get(t.payment_method) or (t.payment_method or '')) if cobrado else '',
                fila.leyenda,
                float(fila.monto) if fila.monto is not None else '',
            ])

        # El TOTAL se calcula como antes (mismos tickets, mismo orden): no cambia.
        montos = [float(t.total_amount or 0) for t in tickets.order_by('exit_time')]
        if rows:
            rows.append(['TOTAL', '', '', '', '', '', round(sum(montos), 2) if montos else 0])

        return {
            'title': 'Tickets',
            'sections': [{
                'heading': 'Tickets del mes (secuencia completa)',
                'headers': ['Ticket', 'Salida', 'Patente', 'Vehículo', 'Método de pago', 'Estado', 'Monto'],
                'rows': rows or [['Sin datos', '', '', '', '', '', 0]],
            }],
        }

    def _abonos_sheet(self, abonos, abonos_facturados, cbte_labels):
        from apps.billing.models import NC_CBTE_TIPOS, PAYMENT_METHOD_CHOICES

        metodos_ticket = dict(Ticket.PAYMENT_METHOD_CHOICES)
        metodos_factura = dict(PAYMENT_METHOD_CHOICES)
        registros = []  # (fecha, fila). Cada renovación tiene factura o movimiento, nunca los dos.

        for m in abonos:
            cliente = m.description.split(' - ', 1)[1] if ' - ' in m.description else m.description
            notas = dict(
                parte.split(': ', 1) for parte in (m.notes or '').split(' | ') if ': ' in parte
            )
            concepto = notas.get('Mes') or (
                f"Hasta {notas['Vigencia hasta']}" if notas.get('Vigencia hasta') else ''
            )
            registros.append((m.created_at, [
                localtime(m.created_at).strftime('%d/%m/%Y %H:%M'),
                cliente,
                concepto,
                'Sin comprobante',
                metodos_ticket.get(m.payment_method, m.payment_method or ''),
                float(m.amount or 0),
            ]))

        for f in abonos_facturados:
            signo = -1 if f.cbte_tipo in NC_CBTE_TIPOS else 1
            comprobante = f"{cbte_labels.get(f.cbte_tipo, f.cbte_tipo)} {f.pv:05d}-{f.number:08d}"
            registros.append((f.date, [
                localtime(f.date).strftime('%d/%m/%Y %H:%M'),
                f.abono_de or f.customer_name or 'Consumidor final',
                ', '.join(str(i.get('description', '')) for i in f.items if isinstance(i, dict)),
                comprobante if f.cae else f'{comprobante} (sin CAE)',
                metodos_factura.get(f.payment_method, f.payment_method),
                signo * float(f.total or 0),
            ]))

        registros.sort(key=lambda r: r[0])
        rows = [fila for _, fila in registros]

        por_metodo = {}
        for fila in rows:
            cantidad, monto = por_metodo.get(fila[4], (0, 0.0))
            por_metodo[fila[4]] = (cantidad + 1, monto + fila[5])
        total = sum(fila[5] for fila in rows)
        filas_metodo = [[metodo, c, m] for metodo, (c, m) in sorted(por_metodo.items())]
        if filas_metodo:
            filas_metodo.append(['TOTAL', len(rows), total])

        return {
            'title': 'Abonos',
            'sections': [
                {'heading': 'Renovaciones de abono',
                 'headers': ['Fecha', 'Cliente', 'Concepto', 'Comprobante', 'Método de pago', 'Monto'],
                 'rows': rows or [['Sin datos', '', '', '', '', 0]]},
                {'heading': 'Totales por método de pago',
                 'headers': ['Método de pago', 'Cantidad', 'Monto'],
                 'rows': filas_metodo or [['Sin datos', 0, 0]]},
            ],
        }

    def _facturas_sheet(self, facturas, cbte_labels):
        from apps.billing.models import NC_CBTE_TIPOS

        # Las notas de crédito restan: se muestran e suman con signo negativo.
        def _sign(f):
            return -1 if f.cbte_tipo in NC_CBTE_TIPOS else 1

        rows = [[
            localtime(f.date).strftime('%d/%m/%Y %H:%M'),
            cbte_labels.get(f.cbte_tipo, str(f.cbte_tipo)),
            f"{f.pv:05d}-{f.number:08d}",
            f.customer_name or '',
            _sign(f) * float(f.imp_neto or 0),
            _sign(f) * float(f.imp_iva or 0),
            _sign(f) * float(f.total or 0),
        ] for f in facturas]

        # Total A = Factura A (1) neto de NC A (3); Total B = Factura B (6) neto de NC B (8).
        total_a = sum(_sign(f) * float(f.total or 0) for f in facturas if f.cbte_tipo in (1, 3))
        total_b = sum(_sign(f) * float(f.total or 0) for f in facturas if f.cbte_tipo in (6, 8))
        total_gral = sum(_sign(f) * float(f.total or 0) for f in facturas)

        return {
            'title': 'Facturas',
            'sections': [
                {'heading': 'Comprobantes emitidos en el mes',
                 'headers': ['Fecha', 'Tipo', 'Número', 'Cliente', 'Neto', 'IVA', 'Total'],
                 'rows': rows or [['Sin datos', '', '', '', 0, 0, 0]]},
                {'heading': 'Totales',
                 'headers': ['Concepto', 'Monto'],
                 'rows': [
                     ['Total Factura A', total_a],
                     ['Total Factura B', total_b],
                     ['Total general', total_gral],
                 ]},
            ],
        }

# =========================
# Tickets anulados (#5)
# =========================
def _fecha_param(valor):
    """'AAAA-MM-DD' -> date, o None si viene vacío o mal escrito."""
    try:
        return datetime.strptime((valor or '').strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _nombre_usuario(user):
    if user is None:
        return '—'
    return user.get_full_name() or user.get_username()


class TicketsAnuladosView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """Tickets anulados: quién los anuló, cuándo y por qué, y cuántos anuló cada
    usuario. Solo para administradores (is_staff). Filtros por GET: desde, hasta
    (fecha de anulación), usuario (id) y razon. Con ?format=xlsx descarga el listado."""
    template_name = 'dashboard/anulados.html'
    login_url = 'login'
    parent_breadcrumb = ReportsHubView
    crumbs = [("Tickets anulados", None)]
    DIAS_POR_DEFECTO = 30
    POR_PAGINA = 100

    def dispatch(self, request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and not (user.is_staff or user.is_superuser):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied("Solo los administradores pueden ver los tickets anulados.")
        return super().dispatch(request, *args, **kwargs)

    def _filtros(self):
        g = self.request.GET
        hoy = localtime(now()).date()
        desde = _fecha_param(g.get('desde'))
        hasta = _fecha_param(g.get('hasta'))
        # Sin filtros de fecha en la URL: los últimos 30 días. Fechas vacías a mano: todo.
        if 'desde' not in g and 'hasta' not in g:
            desde = hoy - timedelta(days=self.DIAS_POR_DEFECTO)
            hasta = hoy
        usuario = (g.get('usuario') or '').strip()
        usuario = int(usuario) if usuario.isdigit() else None
        razon = (g.get('razon') or '').strip()
        if razon not in dict(Ticket.VOID_REASON_CHOICES):
            razon = ''
        return {'desde': desde, 'hasta': hasta, 'usuario': usuario, 'razon': razon}

    def _queryset(self, f):
        qs = _ticket_base(self.request).filter(status='ANULADO')
        if f['desde']:
            qs = qs.filter(voided_at__date__gte=f['desde'])
        if f['hasta']:
            qs = qs.filter(voided_at__date__lte=f['hasta'])
        if f['usuario']:
            qs = qs.filter(voided_by_id=f['usuario'])
        if f['razon']:
            qs = qs.filter(void_reason=f['razon'])
        return qs.select_related('voided_by', 'vehicle_type').order_by('-voided_at', '-id')

    @staticmethod
    def _conteo_por_usuario(qs):
        from django.contrib.auth.models import User
        filas = (qs.order_by().values('voided_by').annotate(cantidad=Count('id')).order_by('-cantidad'))
        usuarios = User.objects.in_bulk([f['voided_by'] for f in filas if f['voided_by']])
        return [
            {'usuario_id': f['voided_by'], 'nombre': _nombre_usuario(usuarios.get(f['voided_by'])),
             'cantidad': f['cantidad']}
            for f in filas
        ]

    def get(self, request, *args, **kwargs):
        f = self._filtros()
        qs = self._queryset(f)
        if wants_xlsx(request):
            filas = [
                [
                    t.ticket_number or t.id,
                    t.license_plate or '',
                    localtime(t.entry_time).strftime('%d/%m/%Y %H:%M') if t.entry_time else '',
                    localtime(t.voided_at).strftime('%d/%m/%Y %H:%M') if t.voided_at else '',
                    _nombre_usuario(t.voided_by),
                    t.get_void_reason_display() if t.void_reason else '',
                    t.void_note or '',
                ]
                for t in qs
            ]
            return build_xlsx_response(
                'tickets_anulados.xlsx', 'Tickets anulados',
                ['Ticket', 'Patente', 'Ingreso', 'Anulado el', 'Anulado por', 'Razón', 'Nota'], filas,
            )
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        from django.contrib.auth.models import User
        from django.core.paginator import Paginator

        context = super().get_context_data(**kwargs)
        f = self._filtros()
        qs = self._queryset(f)
        pagina = Paginator(qs, self.POR_PAGINA).get_page(self.request.GET.get('page'))

        params = self.request.GET.copy()
        params.pop('page', None)
        params.pop('format', None)

        usuarios = User.objects.filter(voided_tickets__isnull=False).distinct().order_by('username')
        context.update({
            'filtros': f,
            'desde_str': f['desde'].isoformat() if f['desde'] else '',
            'hasta_str': f['hasta'].isoformat() if f['hasta'] else '',
            'tickets': pagina,
            'total': pagina.paginator.count,
            'conteo_por_usuario': self._conteo_por_usuario(qs),
            'usuarios': [(u.id, _nombre_usuario(u)) for u in usuarios],
            'razones': Ticket.VOID_REASON_CHOICES,
            'querystring': params.urlencode(),
        })
        return context
