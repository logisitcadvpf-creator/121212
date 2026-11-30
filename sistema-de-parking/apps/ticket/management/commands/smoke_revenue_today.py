"""
Smoke enfocado en el ingreso de HOY para ejercitar el modelo de dinero nuevo del
dashboard (barra + modal del gráfico de ingresos), sin doble conteo.

Cubre, todo para el día de hoy:
  - Tickets cerrados facturados; la ÚNICA excepción es la gratificación, que no
    se factura y queda como "Sin comprobante" (regla: todo lo que no es
    gratificación va facturado).
  - Distintos tipos de vehículo (Auto, Moto, SUV, Pick-up, Bicicleta).
  - Distintos métodos de pago (efectivo, crédito, débito, MercadoPago), tanto en
    tickets como en facturas.
  - Distintos tipos de comprobante: Factura A (IVA discriminado), Factura B
    (consumidor final) y variantes con IVA EXENTO (imp_op_ex).
  - Facturas SIN ticket (ingreso adicional que la barra debe sumar aparte).

Es idempotente: al correr, primero borra su propio set del día y lo recrea, así
no se acumulan duplicados. No pisa datos reales — todo queda marcado:
  - Tickets ...... patente con prefijo `SMKREV`.
  - Facturas ..... station_id = `SMKREV`.

Uso:
    python manage.py smoke_revenue_today          # crea/recrea el set de hoy
    python manage.py smoke_revenue_today --clear  # borra solo este set
"""
from decimal import Decimal, ROUND_HALF_UP
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from django.db import transaction
from django.utils.timezone import now, localtime

from apps.ticket.models import Ticket, VehicleType, FrequentClient
from apps.billing.models import Factura

PLATE_PREFIX = "SMKREV"
STATION = "SMKREV"
CASHIER_USER = "smoke_cashier"
FACTURA_BASE = 950000  # números de factura de este smoke (altos, para no chocar)

# Abonado (cliente mensualizado) para demostrar la factura de "cobro mensual":
# una factura SIN ticket cuyo CUIT matchea un cliente frecuente se muestra como
# "Sin ticket asociado" en /billing/ (no se marca como renovación).
ABONADO_PLATE = "SMKREVAB"
ABONADO_CUIT = "20111111119"
ABONADO_NAME = "Abonado Mensual S.A."

# (vehículo, método de pago del ticket, total, factura|None)
#   factura = dict(cbte=1|6, exento=bool, pm=<método factura>)
TICKETS = [
    ("Auto",      "CASH",        Decimal("2000"), {"cbte": 6, "exento": False, "pm": "EFECTIVO"}),
    ("Moto",      "CREDIT_CARD", Decimal("1500"), {"cbte": 1, "exento": False, "pm": "TARJETA"}),
    ("SUV",       "DEBIT_CARD",  Decimal("3000"), {"cbte": 1, "exento": True,  "pm": "DEBITO"}),
    ("Pick-up",   "MERCADOPAGO", Decimal("2500"), {"cbte": 6, "exento": True,  "pm": "MERCADOPAGO"}),
    # Regla: todo lo que NO es gratificación va facturado (incluido efectivo).
    ("Auto",      "CASH",          Decimal("1800"), {"cbte": 6, "exento": False, "pm": "EFECTIVO"}),
    ("Moto",      "CASH",          Decimal("1200"), {"cbte": 6, "exento": False, "pm": "EFECTIVO"}),
    ("Bicicleta", "CASH",          Decimal("800"),  {"cbte": 6, "exento": False, "pm": "EFECTIVO"}),
    ("SUV",       "CREDIT_CARD",   Decimal("3500"), {"cbte": 6, "exento": False, "pm": "EFECTIVO"}),
    # Única excepción: la gratificación NO se factura → queda "Sin comprobante".
    # (Solo se suma si el perfil NO oculta la gratificación.)
    ("Moto",      "GRATIFICATION", Decimal("1000"), None),
]

# Facturas SIN ticket (ingreso adicional): (etiqueta, cbte, exento, pm, total, abonado)
#   abonado=True → factura al CUIT del abonado (se ve como "Sin ticket asociado").
FACTURAS_SUELTAS = [
    ("Cobro mensual abonado", 1, False, "TARJETA",     Decimal("5000"), True),
    ("B suelta (efectivo)",   6, False, "EFECTIVO",    Decimal("1000"), False),
    ("A exenta (MercadoPago)", 1, True, "MERCADOPAGO", Decimal("4000"), False),
]


class Command(BaseCommand):
    help = "Siembra el ingreso de HOY (tickets con/sin factura + facturas sueltas) para el dashboard."

    def add_arguments(self, parser):
        parser.add_argument("--clear", action="store_true",
                            help="Elimina solo el set de este smoke (sin crear).")

    def handle(self, *args, **options):
        if options["clear"]:
            n_f, n_t = self._clear()
            self.stdout.write(self.style.SUCCESS(
                f"[OK] Eliminado: {n_f} facturas, {n_t} tickets (smoke_revenue_today)."))
            return

        vt = {v.label: v for v in VehicleType.objects.all()}
        faltan = {t[0] for t in TICKETS} - set(vt)
        if faltan:
            self.stdout.write(self.style.ERROR(
                f"Faltan tipos de vehículo {sorted(faltan)}. Corré `python manage.py seed` primero."))
            return

        with transaction.atomic():
            self._clear()  # idempotente: recrea desde cero
            cashier = self._ensure_cashier()
            self._ensure_abonado(vt["Auto"])
            number = self._next_number()
            base_time = now()

            tickets_creados = facturas_creadas = 0

            for i, (veh, pm, total, fac) in enumerate(TICKETS):
                # Tiempos de hoy: salida escalonada hacia atrás desde ahora.
                exit_time = base_time - timedelta(minutes=5 + i * 4)
                entry_time = exit_time - timedelta(hours=1 + (i % 3))
                ticket = Ticket(
                    license_plate=f"{PLATE_PREFIX}{i + 1:03d}",
                    vehicle_type=vt[veh],
                    entry_time=entry_time,
                    exit_time=exit_time,
                    status="CLOSED",
                    total_amount=total,
                    payment_method=pm,
                )
                ticket.save()
                tickets_creados += 1

                if fac:
                    self._make_factura(
                        number, fac["cbte"], fac["exento"], fac["pm"], total,
                        cashier, exit_time, ticket=ticket,
                        customer="Cliente Smoke S.A." if fac["cbte"] == 1 else "Consumidor Final",
                    )
                    number += 1
                    facturas_creadas += 1

            # Facturas SIN ticket → ingreso adicional del día.
            for j, (_lbl, cbte, exento, pm, total, abonado) in enumerate(FACTURAS_SUELTAS):
                when = base_time - timedelta(minutes=2 + j)
                if abonado:  # cobro mensual a un abonado → se ve como "Sin ticket asociado"
                    self._make_factura(number, cbte, exento, pm, total, cashier, when,
                                       ticket=None, customer=ABONADO_NAME, doc_nro=ABONADO_CUIT)
                else:
                    self._make_factura(number, cbte, exento, pm, total, cashier, when,
                                       ticket=None,
                                       customer="Cliente Suelto S.A." if cbte == 1 else "Consumidor Final")
                number += 1
                facturas_creadas += 1

        self.stdout.write(self.style.SUCCESS(
            f"\n[OK] Smoke de hoy: {tickets_creados} tickets, {facturas_creadas} facturas."))
        self._print_expected()
        self.stdout.write("     Limpiar: python manage.py smoke_revenue_today --clear")

    # ------------------------------------------------------------------ helpers
    def _ensure_cashier(self):
        user, created = User.objects.get_or_create(
            username=CASHIER_USER,
            defaults={"first_name": "Smoke", "last_name": "Cajero", "is_staff": False},
        )
        if created:
            user.set_unusable_password()
            user.save()
        return user

    def _ensure_abonado(self, vehicle_type):
        """Cliente frecuente (abonado) con CUIT, para que la factura de cobro
        mensual tenga un receptor real en /billing/."""
        fc, _ = FrequentClient.objects.get_or_create(
            license_plate=ABONADO_PLATE,
            defaults={
                "full_name": ABONADO_NAME,
                "razon_social": ABONADO_NAME,
                "cuit": ABONADO_CUIT,
                "vehicle_type": vehicle_type,
                "is_active": True,
                "monthly_amount": Decimal("5000.00"),
            },
        )
        if fc.cuit != ABONADO_CUIT or fc.razon_social != ABONADO_NAME:
            fc.cuit = ABONADO_CUIT
            fc.razon_social = ABONADO_NAME
            fc.save()
        return fc

    def _next_number(self):
        last = (Factura.objects.filter(station_id=STATION)
                .order_by("-number").values_list("number", flat=True).first())
        return max(FACTURA_BASE, (last or 0) + 1)

    def _make_factura(self, number, cbte, exento, pm, total, cashier, when, ticket, customer,
                      doc_nro=None):
        """Crea una Factura A/B, con o sin IVA exento. `date` es auto_now_add, se
        backdatea con update(). Si se pasa `doc_nro` (p. ej. CUIT de un abonado),
        se usa ese receptor con doc_tipo CUIT."""
        if exento:
            neto = Decimal("0.00")
            iva = Decimal("0.00")
            op_ex = total
        elif cbte == 1:  # Factura A: neto + IVA 21% discriminado
            neto = (total / Decimal("1.21")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            iva = total - neto
            op_ex = Decimal("0.00")
        else:            # Factura B: consumidor final, IVA no discriminado
            neto = total
            iva = Decimal("0.00")
            op_ex = Decimal("0.00")

        if doc_nro is not None:
            doc_tipo = 80  # CUIT
        else:
            doc_tipo = 80 if cbte == 1 else 99
            doc_nro = "30712345678" if cbte == 1 else "0"

        fac = Factura.objects.create(
            ticket=ticket,
            cbte_tipo=cbte,
            pv=1,
            number=number,
            doc_tipo=doc_tipo,
            doc_nro=doc_nro,
            customer_name=customer,
            total=total,
            imp_neto=neto,
            imp_iva=iva,
            imp_op_ex=op_ex,
            payment_method=pm,
            items=[{"description": "ESTADIA", "amount": str(total)}],
            cae="SMOKE" + str(number),
            cashier=cashier,
            station_id=STATION,
        )
        Factura.objects.filter(pk=fac.pk).update(date=when)
        return fac

    def _clear(self):
        # Facturas primero (Ticket.facturas es SET_NULL: si no, quedarían huérfanas).
        n_f = Factura.objects.filter(station_id=STATION).delete()[0]
        n_t = Ticket.objects.filter(license_plate__startswith=PLATE_PREFIX).delete()[0]
        FrequentClient.objects.filter(license_plate=ABONADO_PLATE).delete()
        return n_f, n_t

    def _print_expected(self):
        """Imprime el desglose real de hoy (usando el mismo código del dashboard)
        para verificar que la barra y el modal coincidan."""
        from apps.dashboard.views import _revenue_breakdown
        from django.utils.timezone import make_aware
        from datetime import datetime, timedelta

        d = localtime(now()).date()
        day_start = make_aware(datetime(d.year, d.month, d.day))
        b = _revenue_breakdown(day_start, day_start + timedelta(days=1))

        self.stdout.write(self.style.HTTP_INFO(
            f"\n  Desglose de hoy ({d}) - ingreso del dia: $ {b['total']:.2f} "
            f"({b['closed_count']} tickets, {b['income_count']} eventos)"))
        for titulo, key in (("Metodo de pago", "payment_methods"),
                            ("Tipo de vehiculo", "vehicle_types"),
                            ("Tipo de comprobante", "facturas")):
            filas = list(b[key])
            # "Por tipo de vehiculo" no incluye facturas sin ticket: se agregan como
            # linea de reconciliacion para que la suma cierre en el total.
            if key == "vehicle_types":
                recon = b["vehicle_income_reconciliation"]
                if recon["count"] or recon["total"]:
                    filas = filas + [recon]
            suma = sum(r["total"] for r in filas)
            self.stdout.write(f"  - {titulo} (suma={suma:.2f}):")
            for r in filas:
                label = r["label"].encode("ascii", "replace").decode("ascii")
                self.stdout.write(f"      {label:<18} x{r['count']:<3} $ {r['total']:.2f}")
