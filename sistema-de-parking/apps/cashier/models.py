from collections import OrderedDict

from django.db import models
from django.db.models import Sum, Q
from django.contrib.auth.models import User
from django.utils.timezone import now
from decimal import Decimal


# Mapa de método de pago de billing (Factura) → código de método de ticket, para
# unificar el desglose de recaudación entre tickets, renovaciones y facturas.
BILLING_TO_TICKET_METHOD = {
    'EFECTIVO': 'CASH',
    'TARJETA': 'CREDIT_CARD',
    'DEBITO': 'DEBIT_CARD',
    'MERCADOPAGO': 'MERCADOPAGO',
    'OTRO': 'OTHER',
}


class WorkDay(models.Model):
    """Jornada laboral del parking"""

    STATUS_CHOICES = [
        ('OPEN', 'Abierta'),
        ('CLOSED', 'Cerrada'),
    ]

    date = models.DateField(unique=True, verbose_name="Fecha")
    opened_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='workdays_opened',
        verbose_name="Abierta por"
    )
    opened_at = models.DateTimeField(auto_now_add=True, verbose_name="Hora de apertura")
    closed_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='workdays_closed',
        null=True,
        blank=True,
        verbose_name="Cerrada por"
    )
    closed_at = models.DateTimeField(null=True, blank=True, verbose_name="Hora de cierre")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='OPEN',
        verbose_name="Estado"
    )
    initial_cash = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Efectivo inicial"
    )
    notes = models.TextField(blank=True, verbose_name="Notas")

    class Meta:
        verbose_name = "Jornada"
        verbose_name_plural = "Jornadas"
        ordering = ['-date']

    def __str__(self):
        return f"Jornada {self.date} - {self.get_status_display()}"

    def get_total_collected(self, hide_gratification=False):
        """Total recaudado en la jornada = Σ de lo recaudado por cada turno
        (tickets + renovaciones + facturas sin ticket − NC). Se define como suma
        de los turnos para que la jornada SIEMPRE cuadre con la suma de los
        arqueos de cierre (cada peso reconciliado por un cajero, una sola vez)."""
        return sum(
            (s.get_total_collected(hide_gratification=hide_gratification) for s in self.shifts.all()),
            Decimal('0.00'),
        )

    def get_total_cash_collected(self):
        """Efectivo recaudado en tickets en la jornada = Σ del efectivo de tickets
        de cada turno (misma definición que a nivel turno)."""
        return sum(
            (s.get_total_cash_collected() for s in self.shifts.all()),
            Decimal('0.00'),
        )

    def get_revenue_by_method(self, hide_gratification=False):
        """Desglose por método de pago de toda la jornada, uniendo el desglose de
        cada turno (tickets + renovaciones + facturas sin ticket − NC). Cuadra por
        construcción con la suma de los cierres de turno."""
        merged = OrderedDict()
        for s in self.shifts.all():
            for label, amount in s.get_revenue_by_method(
                hide_gratification=hide_gratification
            ).items():
                merged[label] = merged.get(label, Decimal('0.00')) + amount
        return merged

    def get_total_by_payment_method(self, payment_method):
        """Calcula el total recaudado por un método de pago específico"""
        from apps.ticket.models import Ticket
        tickets = Ticket.objects.filter(
            status='CLOSED',
            exit_time__date=self.date,
            payment_method=payment_method
        )
        return sum(t.total_amount or Decimal('0.00') for t in tickets)

    def get_total_tickets(self):
        """Cuenta los tickets cerrados en la jornada"""
        from apps.ticket.models import Ticket
        return Ticket.objects.filter(
            status='CLOSED',
            exit_time__date=self.date
        ).count()


class Shift(models.Model):
    """Turno de trabajo de un cajero"""

    STATUS_CHOICES = [
        ('OPEN', 'Abierto'),
        ('CLOSED', 'Cerrado'),
    ]

    SHIFT_TYPE_CHOICES = [
        ('MORNING', 'Mañana'),
        ('AFTERNOON', 'Tarde'),
        ('NIGHT', 'Noche'),
        ('FULL', 'Completo'),
    ]

    workday = models.ForeignKey(
        WorkDay,
        on_delete=models.CASCADE,
        related_name='shifts',
        verbose_name="Jornada"
    )
    cashier = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='shifts',
        verbose_name="Cajero"
    )
    shift_type = models.CharField(
        max_length=20,
        choices=SHIFT_TYPE_CHOICES,
        verbose_name="Tipo de turno"
    )
    opened_at = models.DateTimeField(auto_now_add=True, verbose_name="Hora de apertura")
    closed_at = models.DateTimeField(null=True, blank=True, verbose_name="Hora de cierre")
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='OPEN',
        verbose_name="Estado"
    )
    initial_cash = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Efectivo inicial"
    )
    notes = models.TextField(blank=True, verbose_name="Notas")

    class Meta:
        verbose_name = "Turno"
        verbose_name_plural = "Turnos"
        ordering = ['-opened_at']

    def __str__(self):
        return f"Turno {self.get_shift_type_display()} - {self.cashier.get_full_name()} - {self.workday.date}"

    def get_total_collected(self, hide_gratification=False):
        """Total recaudado en el turno, TODOS los métodos y TODOS los conceptos
        (tickets + renovaciones de abonado + facturas sin ticket − notas de crédito).
        Con hide_gratification, lo que ve un usuario que tiene oculta la gratificación."""
        return sum(self.get_revenue_by_method(hide_gratification=hide_gratification).values(), Decimal('0.00'))

    def get_total_cash_collected(self):
        """Calcula el total recaudado en efectivo en el turno"""
        tickets = self.tickets.filter(
            status='CLOSED',
            payment_method='CASH'
        )
        return sum(t.total_amount or Decimal('0.00') for t in tickets)

    def get_total_by_payment_method(self, payment_method):
        """Calcula el total recaudado por un método de pago específico en el turno"""
        tickets = self.tickets.filter(
            status='CLOSED',
            payment_method=payment_method
        )
        return sum(t.total_amount or Decimal('0.00') for t in tickets)

    def get_total_tickets(self, hide_gratification=False):
        """Cuenta los tickets cerrados en el turno"""
        tickets = self.tickets.filter(status='CLOSED')
        if hide_gratification:
            tickets = tickets.exclude(payment_method='GRATIFICATION')
        return tickets.count()

    def get_revenue_by_method(self, hide_gratification=False):
        """Recaudación del turno agrupada por método de pago, contemplando TODO
        lo que puede cobrar un cajero:
          + tickets de estacionamiento cerrados
          + renovaciones de abonado (CashMovement con payment_method cargado)
          + facturas sin ticket (ventas/abonos facturados)
          − notas de crédito, ligadas a un ticket o sueltas (devoluciones)

        Devuelve un OrderedDict {etiqueta_método: monto} solo con montos != 0.
        No incluye movimientos manuales de caja (ingresos/egresos/retiros/
        depósitos de cambio), que no son recaudación.
        """
        from apps.ticket.models import Ticket
        from apps.billing.models import Factura, NC_CBTE_TIPOS

        labels = OrderedDict(Ticket.PAYMENT_METHOD_CHOICES)
        totals = OrderedDict((code, Decimal('0.00')) for code in labels)

        def add(code, amount):
            code = code or 'OTHER'
            totals[code] = totals.get(code, Decimal('0.00')) + amount

        # 1) Tickets de estacionamiento cerrados
        for t in self.tickets.filter(status='CLOSED'):
            add(t.payment_method, t.total_amount or Decimal('0.00'))

        # 2) Renovaciones de abonado: son los únicos CashMovement con método de
        #    pago cargado (los movimientos manuales no llevan payment_method).
        renovaciones = self.cash_movements.filter(
            payment_method__isnull=False
        ).exclude(payment_method='')
        for mv in renovaciones:
            add(mv.payment_method, mv.amount)

        # 3) Facturas / notas de crédito sin ticket, atribuidas a este turno.
        #    Las facturas con ticket ya están contadas en el ticket (evita doble
        #    conteo). Las NC restan (devolución).
        facturas = Factura.objects.filter(shift=self, ticket__isnull=True)
        for f in facturas:
            code = BILLING_TO_TICKET_METHOD.get(f.payment_method, 'OTHER')
            if f.cbte_tipo in NC_CBTE_TIPOS:
                add(code, -f.total)
            else:
                add(code, f.total)

        # 4) Notas de crédito LIGADAS a un ticket: anulan/reducen esa venta. El
        #    ticket ya sumó su monto completo en el paso 1, así que acá la NC lo
        #    resta por su método de pago (la factura de venta ligada nunca se suma
        #    aparte: su plata ya está en el ticket). Se atribuye al turno donde se
        #    EMITIÓ la NC (cuando se hizo la devolución), que puede no coincidir con
        #    el turno en que se cerró el ticket.
        nc_ligadas = Factura.objects.filter(
            shift=self, ticket__isnull=False, cbte_tipo__in=NC_CBTE_TIPOS
        )
        for f in nc_ligadas:
            code = BILLING_TO_TICKET_METHOD.get(f.payment_method, 'OTHER')
            add(code, -f.total)

        result = OrderedDict()
        for code, amount in totals.items():
            if hide_gratification and code == 'GRATIFICATION':
                continue
            if amount != 0:
                result[labels.get(code, code)] = amount
        return result

    def get_expected_cash(self):
        """Efectivo físico esperado en el cajón al cierre. Solo cuenta lo que
        realmente entra o sale en EFECTIVO o como gratificación, que también entra
        al cajón: los cobros con tarjeta/MercadoPago no lo tocan y no se suman.

        Es el mismo para todos los usuarios, aunque tengan oculta la gratificación:
        la plata está en el cajón y el arqueo tiene que dar contra lo que se cuenta."""
        expected = self.initial_cash

        # Tickets cobrados en efectivo o con gratificación
        expected += sum(
            (t.total_amount or Decimal('0.00')
             for t in self.tickets.filter(status='CLOSED', payment_method__in=['CASH', 'GRATIFICATION'])),
            Decimal('0.00'),
        )

        # Movimientos de caja en efectivo. Los movimientos manuales no llevan
        # payment_method (son efectivo: ingresos, egresos, retiros, cambio); las
        # renovaciones con tarjeta/MP llevan otro payment_method y NO tocan el
        # cajón, así que quedan fuera.
        is_cash = Q(payment_method__isnull=True) | Q(payment_method__in=['', 'CASH', 'GRATIFICATION'])
        inflow = self.cash_movements.filter(
            is_cash, movement_type__in=['INCOME', 'DEPOSIT']
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        outflow = self.cash_movements.filter(
            is_cash, movement_type__in=['EXPENSE', 'WITHDRAWAL']
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
        expected += inflow - outflow

        # Facturas / notas de crédito cobradas en EFECTIVO: entran o salen del
        # cajón. Una factura B suelta en efectivo agrega dinero; una NC en efectivo
        # (ligada a un ticket o no) saca dinero del cajón (devolución). Las facturas
        # de VENTA ligadas a un ticket no se suman: su efectivo ya está contado en
        # get_total_cash_collected(); solo las NC ligadas restan.
        from apps.billing.models import Factura, NC_CBTE_TIPOS
        facturas_efvo = Factura.objects.filter(shift=self, payment_method='EFECTIVO')
        for f in facturas_efvo:
            if f.cbte_tipo in NC_CBTE_TIPOS:
                expected -= f.total          # devolución de efectivo (ligada o suelta)
            elif f.ticket_id is None:
                expected += f.total          # factura suelta suma; la ligada ya está en el ticket

        return expected


class CashCount(models.Model):
    """Arqueo de caja (conteo de dinero)"""

    COUNT_TYPE_CHOICES = [
        ('OPENING', 'Apertura'),
        ('CLOSING', 'Cierre'),
        ('INTERMEDIATE', 'Intermedio'),
    ]

    shift = models.ForeignKey(
        Shift,
        on_delete=models.CASCADE,
        related_name='cash_counts',
        verbose_name="Turno"
    )
    count_type = models.CharField(
        max_length=20,
        choices=COUNT_TYPE_CHOICES,
        verbose_name="Tipo de arqueo"
    )
    counted_at = models.DateTimeField(auto_now_add=True, verbose_name="Contado el")
    counted_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        verbose_name="Contado por"
    )

    # Detalle de billetes y monedas
    bills_1000 = models.IntegerField(default=0, verbose_name="Billetes $1000")
    bills_500 = models.IntegerField(default=0, verbose_name="Billetes $500")
    bills_200 = models.IntegerField(default=0, verbose_name="Billetes $200")
    bills_100 = models.IntegerField(default=0, verbose_name="Billetes $100")
    bills_50 = models.IntegerField(default=0, verbose_name="Billetes $50")
    bills_20 = models.IntegerField(default=0, verbose_name="Billetes $20")
    bills_10 = models.IntegerField(default=0, verbose_name="Billetes $10")
    coins = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Monedas"
    )

    # Total
    total_counted = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name="Total contado"
    )
    expected_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name="Monto esperado"
    )
    difference = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
        verbose_name="Diferencia"
    )

    notes = models.TextField(blank=True, verbose_name="Notas/Observaciones")

    class Meta:
        verbose_name = "Arqueo"
        verbose_name_plural = "Arqueos"
        ordering = ['-counted_at']

    def __str__(self):
        return f"Arqueo {self.get_count_type_display()} - {self.shift} - ${self.total_counted}"

    def calculate_total(self):
        """Calcula el total basado en billetes y monedas"""
        total = Decimal('0.00')
        total += self.bills_1000 * 1000
        total += self.bills_500 * 500
        total += self.bills_200 * 200
        total += self.bills_100 * 100
        total += self.bills_50 * 50
        total += self.bills_20 * 20
        total += self.bills_10 * 10
        total += self.coins
        return total

    def save(self, *args, **kwargs):
        # Auto-calcular el total
        self.total_counted = self.calculate_total()

        # Calcular diferencia si hay monto esperado
        if self.expected_amount is not None:
            self.difference = self.total_counted - self.expected_amount

        super().save(*args, **kwargs)


class CashMovement(models.Model):
    """Movimiento de caja (ingreso o egreso)"""

    MOVEMENT_TYPE_CHOICES = [
        ('INCOME', 'Ingreso'),
        ('EXPENSE', 'Egreso'),
        ('WITHDRAWAL', 'Retiro'),
        ('DEPOSIT', 'Depósito'),
        # Ajuste automático por diferencia de arqueo (faltante/sobrante). Es un
        # registro informativo: NO se incluye en get_expected_cash() para no
        # duplicar el conteo, ya que la diferencia se calcula justamente contra
        # ese efectivo esperado. El monto se guarda con signo (+ sobrante, - faltante).
        ('ADJUSTMENT', 'Ajuste de arqueo'),
    ]

    shift = models.ForeignKey(
        Shift,
        on_delete=models.CASCADE,
        related_name='cash_movements',
        verbose_name="Turno"
    )
    movement_type = models.CharField(
        max_length=20,
        choices=MOVEMENT_TYPE_CHOICES,
        verbose_name="Tipo de movimiento"
    )
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        verbose_name="Monto"
    )
    # Método de pago del cobro (código de Ticket.PAYMENT_METHOD_CHOICES). Solo se
    # carga para cobros a clientes (renovaciones de abonado); vacío/NULL indica un
    # movimiento manual de efectivo (ingreso, egreso, retiro o cambio). Se usa para
    # el desglose por método y para saber si el movimiento toca el cajón físico.
    payment_method = models.CharField(
        max_length=20,
        null=True,
        blank=True,
        default=None,
        verbose_name="Método de pago"
    )
    description = models.CharField(max_length=255, verbose_name="Descripción")
    created_at = models.DateTimeField(auto_now_add=True, verbose_name="Fecha y hora")
    created_by = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        verbose_name="Registrado por"
    )
    notes = models.TextField(blank=True, verbose_name="Notas adicionales")

    # Relación opcional con ticket (si el movimiento es un pago)
    ticket = models.ForeignKey(
        'ticket.Ticket',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cash_movements',
        verbose_name="Ticket relacionado"
    )

    class Meta:
        verbose_name = "Movimiento de Caja"
        verbose_name_plural = "Movimientos de Caja"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_movement_type_display()} - ${self.amount} - {self.description}"
