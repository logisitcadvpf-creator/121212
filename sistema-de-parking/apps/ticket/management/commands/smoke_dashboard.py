"""
Siembra datos "smoke" ricos para que TODOS los gráficos y reportes del dashboard
(http://127.0.0.1:8000/dashboard/) tengan datos que mostrar, con historia de
varios meses, cobros mensuales (abonos) y facturas.

No borra ni pisa datos reales: todo lo que crea queda marcado para poder
limpiarlo con `--clear`:
  - Tickets ................ patente con prefijo `SMK`.
  - Cliente frecuente ..... patente `SMKFREQ01`.
  - Jornadas / turnos ..... notes = `SMOKE`.
  - Movimientos de caja ... cuelgan de turnos SMOKE (created_by = smoke_cashier).
  - Facturas .............. station_id = `SMOKE`, number ≥ 900000.
  - Usuario cajero ........ username = `smoke_cashier`.

Cobertura por gráfico/reporte:
  - KPIs .................. abiertos hoy, cerrados hoy, ingresos de hoy, +24h.
  - Ingresos por mes ..... tickets cerrados repartidos en cada día de N meses.
  - Tipos de vehículo hoy  tickets de hoy con distintos tipos de vehículo.
  - Frecuentes vs regular  un ticket de hoy con la patente del cliente frecuente.
  - Métodos de pago ...... cerrados con distintos métodos de pago.
  - Ocupación x hora ..... entradas repartidas en distintas horas del día.
  - Distribución estadía . cerrados con duraciones en cada rango (<1h … >24h).
  - Excel consolidado .... abonos (CashMovement) y facturas A/B por mes, dejando
                           parte de los tickets sin factura ("no facturado").

Uso:
    python manage.py smoke_dashboard                 # ~4 meses de historia
    python manage.py smoke_dashboard --months 6
    python manage.py smoke_dashboard --clear         # borra solo lo SMOKE
"""
from decimal import Decimal
from datetime import timedelta, date as date_cls

from django.core.management.base import BaseCommand
from django.db import transaction
from django.contrib.auth.models import User
from django.utils.timezone import now, localtime

from apps.ticket.models import Ticket, VehicleType, FrequentClient
from apps.cashier.models import WorkDay, Shift, CashMovement
from apps.billing.models import Factura

SMK_PREFIX = "SMK"
FREQ_PLATE = "SMKFREQ01"
SMOKE_MARK = "SMOKE"
SMOKE_USER = "smoke_cashier"
SMOKE_STATION = "SMOKE"
SMOKE_FACTURA_BASE = 900000  # los números de factura smoke arrancan acá

# Duraciones (en horas) para caer en cada rango del gráfico de estadía.
STAY_HOURS = [0.5, 2, 4, 10, 26]
PAYMENT_METHODS = ["CASH", "CREDIT_CARD", "DEBIT_CARD", "MERCADOPAGO"]
# Horas de entrada variadas para poblar el gráfico de ocupación por hora.
ENTRY_HOURS = [8, 11, 14, 17, 20]


def _add_month(year, month, delta):
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1


class Command(BaseCommand):
    help = "Crea datos de prueba (tickets, abonos, facturas) para poblar el dashboard."

    def add_arguments(self, parser):
        parser.add_argument(
            "--months", type=int, default=4,
            help="Cantidad de meses de historia hacia atrás (incluye el actual). Default: 4.",
        )
        parser.add_argument(
            "--clear", action="store_true",
            help="Elimina todos los datos smoke (sin crear nuevos).",
        )

    def handle(self, *args, **options):
        if options["clear"]:
            self._clear()
            return

        months = max(1, options["months"])
        vehicle_types = list(VehicleType.objects.filter(tariff__isnull=False))
        if not vehicle_types:
            self.stdout.write(self.style.ERROR(
                "No hay tipos de vehículo con tarifa. Corré primero `python manage.py seed`."
            ))
            return

        with transaction.atomic():
            cashier = self._ensure_cashier()
            frequent = self._ensure_frequent_client(vehicle_types[0])
            created = self._create_history(months, vehicle_types, frequent, cashier)

        self.stdout.write(self.style.SUCCESS(
            f"\n[OK] Datos smoke creados: {created['tickets']} tickets, "
            f"{created['abonos']} abonos, {created['facturas']} facturas en "
            f"{months} mes(es). Abrí http://127.0.0.1:8000/dashboard/"
        ))
        self.stdout.write("     Para limpiar: python manage.py smoke_dashboard --clear")

    # ------------------------------------------------------------------ setup
    def _ensure_cashier(self):
        user, created = User.objects.get_or_create(
            username=SMOKE_USER,
            defaults={"first_name": "Smoke", "last_name": "Cajero", "is_staff": False},
        )
        if created:
            user.set_unusable_password()
            user.save()
        return user

    def _ensure_frequent_client(self, vehicle_type):
        client, _ = FrequentClient.objects.get_or_create(
            license_plate=FREQ_PLATE,
            defaults={
                "full_name": "Cliente Smoke Frecuente",
                "vehicle_type": vehicle_type,
                "is_active": True,
                "monthly_amount": Decimal("30000.00"),
            },
        )
        return client

    # --------------------------------------------------------------- creación
    def _make_closed(self, plate, vehicle_type, shift, entry_time, exit_time, payment_method):
        ticket = Ticket(
            license_plate=plate,
            vehicle_type=vehicle_type,
            shift=shift,
            entry_time=entry_time,
            exit_time=exit_time,
            status="CLOSED",
            payment_method=payment_method,
        )
        try:
            total = ticket.calculate_total(checkout_time=exit_time)
        except ValueError:
            total = Decimal("0.00")
        ticket.total_amount = total if total and total > 0 else Decimal("1500.00")
        ticket.save()
        return ticket

    def _make_open(self, plate, vehicle_type, entry_time):
        return Ticket.objects.create(
            license_plate=plate, vehicle_type=vehicle_type,
            entry_time=entry_time, status="OPEN",
        )

    def _make_abono(self, shift, client, amount, when):
        """Cobro mensual = renovación de suscripción → CashMovement (como en la
        vista real). created_at es auto_now_add, se backdatea con update()."""
        mov = CashMovement.objects.create(
            shift=shift,
            movement_type="INCOME",
            amount=amount,
            description=f"Renovación suscripción - {client.full_name} ({client.license_plate})",
            notes="Método: Efectivo",
            created_by=shift.cashier,
        )
        CashMovement.objects.filter(pk=mov.pk).update(created_at=when)
        return mov

    def _make_factura(self, ticket, number, cbte_tipo, cashier, when):
        """Factura A (1) o B (6) asociada a un ticket. date es auto_now_add,
        se backdatea con update(). IVA 21% discriminado sobre el total."""
        total = ticket.total_amount or Decimal("0.00")
        if cbte_tipo == 1:  # Factura A: neto + IVA 21%
            neto = (total / Decimal("1.21")).quantize(Decimal("0.01"))
            iva = total - neto
        else:  # Factura B: consumidor final, IVA incluido no discriminado
            neto = total
            iva = Decimal("0.00")
        fac = Factura.objects.create(
            ticket=ticket,
            cbte_tipo=cbte_tipo,
            pv=1,
            number=number,
            total=total,
            imp_neto=neto,
            imp_iva=iva,
            payment_method="EFECTIVO",
            customer_name="Consumidor Final" if cbte_tipo == 6 else "Cliente Smoke S.A.",
            cashier=cashier,
            station_id=SMOKE_STATION,
        )
        Factura.objects.filter(pk=fac.pk).update(date=when)
        return fac

    def _create_history(self, months, vehicle_types, frequent, cashier):
        current = now()
        counters = {"tickets": 0, "abonos": 0, "facturas": 0}
        plate_seq = 0
        factura_number = SMOKE_FACTURA_BASE

        def next_plate():
            nonlocal plate_seq
            plate_seq += 1
            return f"{SMK_PREFIX}{plate_seq:04d}"

        for k in range(months - 1, -1, -1):
            year, month = _add_month(current.year, current.month, -k)
            is_current = (year == current.year and month == current.month)

            # Jornada + turno smoke del mes (sobre un día libre, sin pisar reales).
            workday = self._smoke_workday(year, month, cashier)
            if workday is None:
                continue
            shift = Shift.objects.create(
                workday=workday, cashier=cashier, shift_type="FULL",
                status="CLOSED", notes=SMOKE_MARK,
            )

            # Días del mes a poblar (mes actual: hasta hoy).
            last_day = current.day if is_current else self._days_in_month(year, month)
            month_tickets = []

            for i, day in enumerate(range(1, last_day + 1)):
                # ~2 de cada 3 días tienen ticket, para variar el gráfico.
                if day % 3 == 0:
                    continue
                entry = current.replace(
                    year=year, month=month, day=day,
                    hour=ENTRY_HOURS[i % len(ENTRY_HOURS)],
                    minute=0, second=0, microsecond=0,
                )
                exit_time = entry + timedelta(hours=STAY_HOURS[i % len(STAY_HOURS)])
                if is_current and exit_time > current:
                    exit_time = current - timedelta(minutes=5)
                    if exit_time <= entry:
                        entry = exit_time - timedelta(hours=1)

                ticket = self._make_closed(
                    next_plate(), vehicle_types[i % len(vehicle_types)], shift,
                    entry, exit_time, PAYMENT_METHODS[i % len(PAYMENT_METHODS)],
                )
                month_tickets.append(ticket)
                counters["tickets"] += 1

            # Facturas: ~la mitad de los tickets, alternando A/B; el resto queda
            # sin factura → alimenta "no facturado".
            for idx, ticket in enumerate(month_tickets):
                if idx % 2 != 0:
                    continue
                cbte = 1 if idx % 4 == 0 else 6
                self._make_factura(ticket, factura_number, cbte, cashier, ticket.exit_time)
                factura_number += 1
                counters["facturas"] += 1

            # Abonos: 2 renovaciones por mes (backdateadas al mes).
            for n in range(2):
                when = current.replace(
                    year=year, month=month, day=min(5 + n * 10, last_day),
                    hour=10, minute=0, second=0, microsecond=0,
                )
                if is_current and when > current:
                    when = current - timedelta(minutes=1)
                self._make_abono(shift, frequent, frequent.monthly_amount or Decimal("30000"), when)
                counters["abonos"] += 1

        # --- Extras de HOY para los KPIs y gráficos "hoy" ------------------
        # Abiertos de hoy.
        for j in range(2):
            self._make_open(next_plate(), vehicle_types[j % len(vehicle_types)],
                            current - timedelta(hours=1 + j))
        # Abierto de +24h → estadía larga.
        self._make_open(next_plate(), vehicle_types[0], current - timedelta(hours=30))
        # Ticket de hoy del cliente frecuente → frecuentes vs regulares.
        today_shift = Shift.objects.filter(notes=SMOKE_MARK).order_by('-id').first()
        self._make_closed(
            FREQ_PLATE, frequent.vehicle_type, today_shift,
            current - timedelta(hours=2), current - timedelta(minutes=15), "CASH",
        )
        counters["tickets"] += 4  # 2 abiertos + 1 de +24h + 1 frecuente

        return counters

    def _smoke_workday(self, year, month, cashier):
        """Crea/obtiene una jornada SMOKE en un día libre del mes (no pisa una
        jornada real: WorkDay.date es unique). Devuelve None si el mes está lleno
        de jornadas reales (improbable)."""
        last_day = self._days_in_month(year, month)
        # Preferimos días altos del mes para reducir choque con jornadas reales.
        for day in range(last_day, 0, -1):
            d = date_cls(year, month, day)
            existing = WorkDay.objects.filter(date=d).first()
            if existing is None:
                return WorkDay.objects.create(
                    date=d, opened_by=cashier, status="CLOSED",
                    initial_cash=Decimal("0.00"), notes=SMOKE_MARK,
                )
            if existing.notes == SMOKE_MARK:
                return existing
        return None

    @staticmethod
    def _days_in_month(year, month):
        ny, nm = _add_month(year, month, 1)
        first_next = date_cls(ny, nm, 1)
        return (first_next - timedelta(days=1)).day

    # ------------------------------------------------------------------ clear
    def _clear(self):
        # Orden por FKs: facturas → movimientos → tickets (antes que shifts por
        # el PROTECT de Ticket.shift) → turnos → jornadas → frecuente → usuario.
        n_fact = Factura.objects.filter(station_id=SMOKE_STATION).delete()[0]
        n_mov = CashMovement.objects.filter(shift__notes=SMOKE_MARK).delete()[0]
        n_tk = Ticket.objects.filter(license_plate__startswith=SMK_PREFIX).delete()[0]
        n_sh = Shift.objects.filter(notes=SMOKE_MARK).delete()[0]
        n_wd = WorkDay.objects.filter(notes=SMOKE_MARK).delete()[0]
        FrequentClient.objects.filter(license_plate=FREQ_PLATE).delete()

        # Usuario cajero: solo si ya no lo referencia nada (PROTECT).
        try:
            User.objects.filter(username=SMOKE_USER).delete()
            user_msg = "usuario smoke_cashier eliminado"
        except Exception:
            user_msg = "usuario smoke_cashier conservado (aún referenciado)"

        self.stdout.write(self.style.SUCCESS(
            f"[OK] Eliminado smoke: {n_fact} facturas, {n_mov} movimientos, "
            f"{n_tk} tickets, {n_sh} turnos, {n_wd} jornadas. {user_msg}."
        ))
