from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin, UserPassesTestMixin
from django.contrib.auth.decorators import login_required
from django.views.generic import TemplateView
from django.views import View
from django.http import JsonResponse
from django.utils.timezone import now
from django.db.models import Sum
from decimal import Decimal, InvalidOperation
from datetime import date

from .models import WorkDay, Shift, CashCount, CashMovement
from apps.ticket.models import Ticket
from view_breadcrumbs import BaseBreadcrumbMixin
from apps.home.views import IndexView
from apps.settings.models import user_hides_gratification


# =====================================
# Dashboard Principal del Cajero
# =====================================
class CashierDashboardView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Dashboard principal para cajeros"""
    template_name = 'cashier/dashboard.html'
    login_url = 'login'
    permission_required = 'cashier.view_shift'
    parent_breadcrumb = IndexView
    crumbs = [("Dashboard de Caja", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Obtener el turno activo del cajero
        current_shift = Shift.objects.filter(
            cashier=self.request.user,
            status='OPEN'
        ).first()

        context['current_shift'] = current_shift

        if current_shift:
            # Verificar arqueos del turno actual
            has_opening_count = CashCount.objects.filter(
                shift=current_shift,
                count_type='OPENING'
            ).exists()

            has_closing_count = CashCount.objects.filter(
                shift=current_shift,
                count_type='CLOSING'
            ).exists()

            # Información del turno actual
            context['shift_info'] = {
                'id': current_shift.id,
                'shift_type': current_shift.get_shift_type_display(),
                'opened_at': current_shift.opened_at,
                'initial_cash': current_shift.initial_cash,
                'total_collected': current_shift.get_total_collected(hide_gratification=user_hides_gratification(self.request.user)),
                'total_tickets': current_shift.get_total_tickets(hide_gratification=user_hides_gratification(self.request.user)),
                'expected_cash': current_shift.get_expected_cash(),
            }

            context['has_opening_count'] = has_opening_count
            context['has_closing_count'] = has_closing_count

        # Jornada actual
        today = date.today()
        workday = WorkDay.objects.filter(date=today).first()
        context['workday'] = workday

        return context


# =====================================
# Gestión de Turnos
# =====================================
class OpenShiftView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista para abrir un nuevo turno"""
    template_name = 'cashier/shift/open.html'
    login_url = 'login'
    permission_required = 'cashier.add_shift'
    parent_breadcrumb = CashierDashboardView
    crumbs = [("Dashboard de Caja", 'cashier:dashboard'), ("Abrir Turno", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Verificar si ya tiene un turno abierto
        has_open_shift = Shift.objects.filter(
            cashier=self.request.user,
            status='OPEN'
        ).exists()

        context['has_open_shift'] = has_open_shift

        # Obtener o crear jornada del día
        today = date.today()
        workday, created = WorkDay.objects.get_or_create(
            date=today,
            defaults={
                'opened_by': self.request.user,
                'status': 'OPEN'
            }
        )
        context['workday'] = workday

        return context


class CloseShiftView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista para cerrar el turno actual"""
    template_name = 'cashier/shift/close.html'
    login_url = 'login'
    permission_required = 'cashier.change_shift'
    parent_breadcrumb = CashierDashboardView
    crumbs = [("Dashboard de Caja", 'cashier:dashboard'), ("Cerrar Turno", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # Obtener turno activo
        current_shift = Shift.objects.filter(
            cashier=self.request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            context['error'] = 'No tienes un turno abierto'
            return context

        context['current_shift'] = current_shift
        context['shift_info'] = {
            'id': current_shift.id,
            'shift_type': current_shift.get_shift_type_display(),
            'opened_at': current_shift.opened_at,
            'initial_cash': current_shift.initial_cash,
            'total_collected': current_shift.get_total_collected(hide_gratification=user_hides_gratification(self.request.user)),
            'total_tickets': current_shift.get_total_tickets(hide_gratification=user_hides_gratification(self.request.user)),
            'expected_cash': current_shift.get_expected_cash(),
        }

        return context


class CurrentShiftView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista del turno actual"""
    template_name = 'cashier/shift/current.html'
    login_url = 'login'
    permission_required = 'cashier.view_shift'
    parent_breadcrumb = CashierDashboardView
    crumbs = [("Dashboard de Caja", 'cashier:dashboard'), ("Turno Actual", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        current_shift = Shift.objects.filter(
            cashier=self.request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            context['error'] = 'No tienes un turno abierto'
            return context

        context['current_shift'] = current_shift

        # Quien tiene oculta la gratificación no la ve en totales, movimientos ni tickets.
        oculta = user_hides_gratification(self.request.user)
        context['total_collected'] = current_shift.get_total_collected(hide_gratification=oculta)
        context['total_tickets'] = current_shift.get_total_tickets(hide_gratification=oculta)
        tickets_turno = current_shift.tickets.all()
        movements = CashMovement.objects.filter(shift=current_shift).order_by('-created_at')
        if oculta:
            tickets_turno = tickets_turno.exclude(payment_method='GRATIFICATION')
            movements = movements.exclude(payment_method='GRATIFICATION')

        # Movimientos de caja del turno
        context['movements'] = movements

        # Tickets cerrados en el turno (usando la relación directa)
        tickets_created = tickets_turno.order_by('-exit_time')
        context['tickets_created'] = tickets_created
        context['tickets_created_count'] = tickets_created.count()

        # Tickets cerrados en el turno
        tickets_closed = tickets_turno.filter(status='CLOSED').order_by('-exit_time')
        context['tickets_closed'] = tickets_closed
        context['tickets_closed_count'] = tickets_closed.count()

        # Tickets abiertos en el turno
        tickets_open = tickets_turno.filter(status='OPEN').order_by('-entry_time')
        context['tickets_open'] = tickets_open
        context['tickets_open_count'] = tickets_open.count()

        return context


# =====================================
# Historial / Resumen de Turnos (solo staff)
# =====================================
class ShiftHistoryView(BaseBreadcrumbMixin, LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Lista de turnos con sus totales, para que un admin abra el resumen de
    cierre de cualquier turno (no solo el propio/actual)."""
    template_name = 'cashier/shift/history.html'
    login_url = 'login'
    parent_breadcrumb = CashierDashboardView
    crumbs = [("Dashboard de Caja", 'cashier:dashboard'), ("Turnos / Cierres", None)]

    def test_func(self):
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        shifts = Shift.objects.select_related('workday', 'cashier')

        # Filtros opcionales por fecha de jornada (?from=YYYY-MM-DD&to=YYYY-MM-DD)
        date_from = self.request.GET.get('from') or ''
        date_to = self.request.GET.get('to') or ''
        if date_from:
            shifts = shifts.filter(workday__date__gte=date_from)
        if date_to:
            shifts = shifts.filter(workday__date__lte=date_to)

        shifts = shifts.order_by('-opened_at')

        # Paginado: además de la UI, acota el N+1 de los totales a los turnos de
        # la página visible (get_total_collected/expected/tickets consultan por turno).
        from django.core.paginator import Paginator
        paginator = Paginator(shifts, 20)
        page_obj = paginator.get_page(self.request.GET.get('page'))

        # Fila por turno con los totales ya resueltos por el modelo (mismos
        # métodos que usa el admin, así los números cuadran).
        oculta = user_hides_gratification(self.request.user)
        context['rows'] = [
            {
                'shift': s,
                'total_collected': s.get_total_collected(hide_gratification=oculta),
                'expected_cash': s.get_expected_cash(),
                'total_tickets': s.get_total_tickets(hide_gratification=oculta),
            }
            for s in page_obj
        ]
        context['page_obj'] = page_obj
        context['date_from'] = date_from
        context['date_to'] = date_to
        return context


def _secuencia_turno(shift, contados, oculta_gratificacion):
    """Secuencia completa de tickets del turno (#9): de la apertura al cierre (o a
    ahora). `contados` es el mismo queryset de tickets que ya suman en los totales del
    turno: solo esas filas llevan monto. Con la gratificación oculta, esos tickets no
    existen para el usuario."""
    from apps.ticket.helpers.secuencia import secuencia_tickets
    from apps.ticket.models import Ticket

    base = Ticket.objects.all()
    if oculta_gratificacion:
        base = base.exclude(payment_method='GRATIFICATION')
    return secuencia_tickets(
        shift.opened_at, shift.closed_at or now(), base=base,
        contados=contados.values_list('pk', flat=True),
    )


class ShiftSummaryView(BaseBreadcrumbMixin, LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """Resumen (cierre) de un turno puntual — la misma info que muestra el admin
    en ShiftAdmin.resumen_cierre, pero como vista del front."""
    template_name = 'cashier/shift/summary.html'
    login_url = 'login'
    parent_breadcrumb = ShiftHistoryView
    crumbs = [
        ("Dashboard de Caja", 'cashier:dashboard'),
        ("Turnos / Cierres", 'cashier:shift_history'),
        ("Resumen de Turno", None),
    ]

    def test_func(self):
        return self.request.user.is_staff

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        shift = get_object_or_404(
            Shift.objects.select_related('workday', 'cashier'),
            pk=kwargs.get('shift_id'),
        )

        oculta = user_hides_gratification(self.request.user)
        movimientos = shift.cash_movements.all()
        tickets = shift.tickets.filter(status='CLOSED')
        if oculta:
            movimientos = movimientos.exclude(payment_method='GRATIFICATION')
            tickets = tickets.exclude(payment_method='GRATIFICATION')

        context['shift'] = shift
        context['revenue_by_method'] = shift.get_revenue_by_method(hide_gratification=oculta)
        context['total_collected'] = shift.get_total_collected(hide_gratification=oculta)
        context['expected_cash'] = shift.get_expected_cash()
        context['total_tickets'] = shift.get_total_tickets(hide_gratification=oculta)
        context['movements'] = movimientos.order_by('-created_at')
        context['tickets'] = tickets.order_by('-exit_time')
        context['secuencia'] = _secuencia_turno(shift, tickets, oculta)
        return context


# =====================================
# Arqueos
# =====================================
class OpeningCountView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista para realizar arqueo de apertura"""
    template_name = 'cashier/count/opening.html'
    login_url = 'login'
    permission_required = 'cashier.add_cashcount'
    parent_breadcrumb = CashierDashboardView
    crumbs = [("Dashboard de Caja", 'cashier:dashboard'), ("Arqueo de Apertura", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        current_shift = Shift.objects.filter(
            cashier=self.request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            context['error'] = 'No tienes un turno abierto'
            return context

        context['current_shift'] = current_shift

        return context


class ClosingCountView(BaseBreadcrumbMixin, LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """Vista para realizar arqueo de cierre"""
    template_name = 'cashier/count/closing.html'
    login_url = 'login'
    permission_required = 'cashier.add_cashcount'
    parent_breadcrumb = CashierDashboardView
    crumbs = [("Dashboard de Caja", 'cashier:dashboard'), ("Arqueo de Cierre", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        current_shift = Shift.objects.filter(
            cashier=self.request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            context['error'] = 'No tienes un turno abierto'
            return context

        # Verificar que existe un arqueo de apertura
        has_opening_count = CashCount.objects.filter(
            shift=current_shift,
            count_type='OPENING'
        ).exists()

        if not has_opening_count:
            context['error'] = 'Debes realizar el arqueo de apertura antes de hacer el arqueo de cierre'
            return context

        # Para usuarios que ocultan gratificación, esos tickets no existen: se
        # excluyen de la lista y del desglose por método de pago del cierre.
        from apps.settings.models import user_hides_gratification
        hide_grat = user_hides_gratification(self.request.user)

        # Obtener tickets cerrados en este turno (asociados al cerrar)
        tickets = current_shift.tickets.filter(status='CLOSED')
        if hide_grat:
            tickets = tickets.exclude(payment_method='GRATIFICATION')
        tickets = tickets.order_by('-exit_time')
        movements = current_shift.cash_movements.all()
        if hide_grat:
            movements = movements.exclude(payment_method='GRATIFICATION')

        # Desglose por método de pago de TODO lo recaudado en el turno: tickets +
        # renovaciones de abonado + facturas sin ticket − notas de crédito.
        payment_methods_totals = current_shift.get_revenue_by_method(
            hide_gratification=hide_grat
        )
        payment_methods_total = sum(
            payment_methods_totals.values(), Decimal('0.00')
        )

        # Facturas / notas de crédito sin ticket emitidas en este turno (detalle
        # para el cierre; las facturas ligadas a un ticket ya se ven en la lista
        # de tickets).
        from apps.billing.models import Factura
        billing_docs = Factura.objects.filter(
            shift=current_shift, ticket__isnull=True
        ).order_by('-date')

        context['current_shift'] = current_shift
        context['expected_cash'] = current_shift.get_expected_cash()
        context['tickets'] = tickets
        context['total_tickets'] = tickets.count()
        context['secuencia'] = _secuencia_turno(current_shift, tickets, hide_grat)
        context['movements'] = movements
        context['payment_methods_totals'] = payment_methods_totals
        context['payment_methods_total'] = payment_methods_total
        context['billing_docs'] = billing_docs

        return context


# =====================================
# APIs
# =====================================
class ShiftStatusAPIView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para obtener el estado del turno actual"""
    login_url = 'login'
    permission_required = 'cashier.view_shift'

    def get(self, request, *args, **kwargs):
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return JsonResponse({
                'has_shift': False,
                'message': 'No tienes un turno abierto'
            })

        return JsonResponse({
            'has_shift': True,
            'shift': {
                'id': current_shift.id,
                'shift_type': current_shift.shift_type,
                'shift_type_display': current_shift.get_shift_type_display(),
                'opened_at': current_shift.opened_at.isoformat(),
                'initial_cash': float(current_shift.initial_cash),
                'total_collected': float(current_shift.get_total_collected(hide_gratification=user_hides_gratification(request.user))),
                'total_tickets': current_shift.get_total_tickets(hide_gratification=user_hides_gratification(request.user)),
                'expected_cash': float(current_shift.get_expected_cash()),
            }
        })


class OpenShiftAPIView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para abrir un nuevo turno"""
    login_url = 'login'
    permission_required = 'cashier.add_shift'

    def post(self, request, *args, **kwargs):
        # Verificar si ya tiene un turno abierto
        has_open_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).exists()

        if has_open_shift:
            return JsonResponse({
                'success': False,
                'message': 'Ya tienes un turno abierto'
            }, status=400)

        # Obtener datos del formulario
        shift_type = request.POST.get('shift_type')
        initial_cash = Decimal(request.POST.get('initial_cash', '0.00'))

        # Obtener o crear jornada del día
        today = date.today()
        workday, created = WorkDay.objects.get_or_create(
            date=today,
            defaults={
                'opened_by': request.user,
                'status': 'OPEN'
            }
        )

        # Validar que la jornada esté abierta
        if workday.status == 'CLOSED':
            return JsonResponse({
                'success': False,
                'message': f'La jornada del {workday.date.strftime("%d/%m/%Y")} está cerrada. No se pueden abrir nuevos turnos.'
            }, status=400)

        # Crear el turno
        shift = Shift.objects.create(
            workday=workday,
            cashier=request.user,
            shift_type=shift_type,
            initial_cash=initial_cash,
            status='OPEN'
        )

        return JsonResponse({
            'success': True,
            'message': 'Turno abierto correctamente',
            'shift_id': shift.id
        })


class CloseShiftAPIView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para cerrar el turno actual"""
    login_url = 'login'
    permission_required = 'cashier.change_shift'

    def post(self, request, *args, **kwargs):
        # Obtener turno activo
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return JsonResponse({
                'success': False,
                'message': 'No tienes un turno abierto'
            }, status=400)

        # Cerrar el turno
        current_shift.status = 'CLOSED'
        current_shift.closed_at = now()
        current_shift.save()

        # La jornada NO se cierra automáticamente: queda abierta hasta que un
        # supervisor la cierre manualmente. Así un cajero puede abrir un nuevo
        # turno el mismo día aunque haya cerrado el anterior.

        response_data = {
            'success': True,
            'message': 'Turno cerrado correctamente',
            'total_collected': float(current_shift.get_total_collected(hide_gratification=user_hides_gratification(request.user))),
            'total_tickets': current_shift.get_total_tickets(hide_gratification=user_hides_gratification(request.user))
        }

        return JsonResponse(response_data)


class SaveCashCountAPIView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para guardar un arqueo de caja"""
    login_url = 'login'
    permission_required = 'cashier.add_cashcount'

    def post(self, request, *args, **kwargs):
        # Obtener turno activo
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return JsonResponse({
                'success': False,
                'message': 'No tienes un turno abierto'
            }, status=400)

        # Obtener datos del formulario
        count_type = request.POST.get('count_type')

        if count_type not in ['OPENING', 'CLOSING', 'INTERMEDIATE']:
            return JsonResponse({
                'success': False,
                'message': 'Tipo de arqueo inválido'
            }, status=400)

        # Validar que no exista un arqueo del mismo tipo (excepto INTERMEDIATE)
        if count_type in ['OPENING', 'CLOSING']:
            existing_count = CashCount.objects.filter(
                shift=current_shift,
                count_type=count_type
            ).exists()

            if existing_count:
                return JsonResponse({
                    'success': False,
                    'message': f'Ya existe un arqueo de {count_type.lower()} para este turno'
                }, status=400)

        # Obtener datos de billetes y monedas
        try:
            bills_1000 = int(request.POST.get('bills_1000', 0))
            bills_500 = int(request.POST.get('bills_500', 0))
            bills_200 = int(request.POST.get('bills_200', 0))
            bills_100 = int(request.POST.get('bills_100', 0))
            bills_50 = int(request.POST.get('bills_50', 0))
            bills_20 = int(request.POST.get('bills_20', 0))
            bills_10 = int(request.POST.get('bills_10', 0))
            coins = Decimal(request.POST.get('coins', '0.00'))
            expected_amount = request.POST.get('expected_amount')
            notes = request.POST.get('notes', '')
        except (ValueError, TypeError) as e:
            return JsonResponse({
                'success': False,
                'message': 'Datos inválidos en el formulario'
            }, status=400)

        # Crear el arqueo
        cash_count = CashCount.objects.create(
            shift=current_shift,
            count_type=count_type,
            counted_by=request.user,
            bills_1000=bills_1000,
            bills_500=bills_500,
            bills_200=bills_200,
            bills_100=bills_100,
            bills_50=bills_50,
            bills_20=bills_20,
            bills_10=bills_10,
            coins=coins,
            expected_amount=Decimal(expected_amount) if expected_amount else None,
            notes=notes
        )

        # Registrar la diferencia del arqueo de cierre como movimiento de caja
        # (faltante/sobrante). Es un movimiento tipo ADJUSTMENT, EXCLUIDO de
        # get_expected_cash() para no duplicar el conteo. Solo para el cierre y
        # cuando hubo monto esperado y la diferencia no es cero.
        if (count_type == 'CLOSING'
                and cash_count.expected_amount is not None
                and cash_count.difference != 0):
            is_surplus = cash_count.difference > 0
            label = 'Sobrante' if is_surplus else 'Faltante'
            CashMovement.objects.create(
                shift=current_shift,
                movement_type='ADJUSTMENT',
                amount=cash_count.difference,  # con signo: + sobrante, - faltante
                description=f'Ajuste de arqueo — {label}',
                notes=(
                    f'Arqueo de cierre: contado ${cash_count.total_counted} '
                    f'vs esperado ${cash_count.expected_amount}'
                ),
                created_by=request.user,
            )

        return JsonResponse({
            'success': True,
            'message': 'Arqueo guardado correctamente',
            'cash_count_id': cash_count.id,
            'total_counted': float(cash_count.total_counted),
            'difference': float(cash_count.difference)
        })


# =====================================
# Gestión de Jornadas (Solo Supervisores)
# =====================================
class CloseWorkDayAPIView(LoginRequiredMixin, View):
    """API para cerrar una jornada manualmente (solo supervisores)"""
    login_url = 'login'

    def post(self, request, *args, **kwargs):
        # Verificar que el usuario es staff/supervisor
        if not request.user.is_staff:
            return JsonResponse({
                'success': False,
                'message': 'No tienes permisos para cerrar jornadas'
            }, status=403)

        today = date.today()
        workday = WorkDay.objects.filter(date=today).first()

        if not workday:
            return JsonResponse({
                'success': False,
                'message': 'No hay una jornada activa hoy'
            }, status=400)

        if workday.status == 'CLOSED':
            return JsonResponse({
                'success': False,
                'message': 'La jornada ya está cerrada'
            }, status=400)

        # Verificar si hay turnos abiertos
        open_shifts = Shift.objects.filter(
            workday=workday,
            status='OPEN'
        ).count()

        if open_shifts > 0:
            return JsonResponse({
                'success': False,
                'message': f'No se puede cerrar la jornada. Hay {open_shifts} turno(s) abierto(s).'
            }, status=400)

        # Cerrar la jornada
        workday.status = 'CLOSED'
        workday.closed_by = request.user
        workday.closed_at = now()
        workday.save()

        # Calcular totales del día
        total_collected = workday.get_total_collected(hide_gratification=user_hides_gratification(request.user))
        total_tickets = workday.get_total_tickets()

        return JsonResponse({
            'success': True,
            'message': 'Jornada cerrada correctamente',
            'total_collected': float(total_collected),
            'total_tickets': total_tickets,
            'workday_date': workday.date.strftime('%d/%m/%Y')
        })


class ReopenWorkDayAPIView(LoginRequiredMixin, View):
    """API para reabrir una jornada cerrada (solo supervisores)"""
    login_url = 'login'

    def post(self, request, *args, **kwargs):
        # Verificar que el usuario es staff/supervisor
        if not request.user.is_staff:
            return JsonResponse({
                'success': False,
                'message': 'No tienes permisos para reabrir jornadas'
            }, status=403)

        today = date.today()
        workday = WorkDay.objects.filter(date=today).first()

        if not workday:
            return JsonResponse({
                'success': False,
                'message': 'No hay una jornada para hoy'
            }, status=400)

        if workday.status == 'OPEN':
            return JsonResponse({
                'success': False,
                'message': 'La jornada ya está abierta'
            }, status=400)

        # Reabrir la jornada
        workday.status = 'OPEN'
        workday.closed_by = None
        workday.closed_at = None
        workday.save()

        return JsonResponse({
            'success': True,
            'message': 'Jornada reabierta correctamente',
            'workday_date': workday.date.strftime('%d/%m/%Y')
        })


class SaveCashMovementAPIView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """API para guardar un movimiento de caja"""
    login_url = 'login'
    permission_required = 'cashier.add_cashmovement'

    def post(self, request, *args, **kwargs):
        import json

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({
                'success': False,
                'message': 'Datos inválidos'
            }, status=400)

        # Obtener turno actual del usuario
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return JsonResponse({
                'success': False,
                'message': 'No tienes un turno abierto'
            }, status=400)

        # Validar campos requeridos
        movement_type = data.get('movement_type')
        amount = data.get('amount')
        description = data.get('description')
        notes = data.get('notes', '')

        if not movement_type or not amount or not description:
            return JsonResponse({
                'success': False,
                'message': 'Tipo, monto y descripción son obligatorios'
            }, status=400)

        # Validar tipo de movimiento. ADJUSTMENT queda excluido: solo se genera
        # automáticamente por diferencia de arqueo, no se carga a mano.
        valid_types = [
            choice[0] for choice in CashMovement.MOVEMENT_TYPE_CHOICES
            if choice[0] != 'ADJUSTMENT'
        ]
        if movement_type not in valid_types:
            return JsonResponse({
                'success': False,
                'message': 'Tipo de movimiento inválido'
            }, status=400)

        # Validar monto
        try:
            amount = Decimal(str(amount))
            if amount <= 0:
                raise ValueError()
        except (ValueError, InvalidOperation):
            return JsonResponse({
                'success': False,
                'message': 'El monto debe ser mayor a 0'
            }, status=400)

        # Crear el movimiento
        movement = CashMovement.objects.create(
            shift=current_shift,
            movement_type=movement_type,
            amount=amount,
            description=description,
            notes=notes,
            created_by=request.user
        )

        return JsonResponse({
            'success': True,
            'message': 'Movimiento registrado correctamente',
            'movement': {
                'id': movement.id,
                'type': movement.get_movement_type_display(),
                'amount': float(movement.amount),
                'description': movement.description,
                'created_at': movement.created_at.strftime('%d/%m/%Y %H:%M')
            }
        })


# =====================================
# Documentación
# =====================================
class CashierDocumentationView(TemplateView):
    """Vista de documentación del sistema de caja para usuarios"""
    template_name = "cashier/documentation.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Podemos agregar contexto adicional si es necesario
        return context
