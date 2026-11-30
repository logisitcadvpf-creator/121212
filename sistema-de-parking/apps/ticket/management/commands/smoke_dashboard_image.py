"""
Smoke que reproduce para HOY el desglose de la foto de referencia del dashboard
(el reporte con "Por método de pago / Por tipo de vehículo / Por tipo de
comprobante / Facturación"), para ver cómo queda con el modelo de dinero nuevo
—en particular que las FACTURAS SIN TICKET ya no aparecen como un "vehículo"
sino como línea de reconciliación ("Facturación sin ticket").

Qué reproduce EXACTO respecto de la foto:
  - "Por tipo de vehículo": conteos y montos por tipo (Auto/SUV/Pick-up/Moto/Bici).
  - Facturas sin ticket (reconciliación): 112 comprobantes por $13.015.960,00.
  - Gran total del día: $100.951.476,07 (tickets $87.935.516,07 + sueltas).
  - Conteos por tipo de comprobante: Sin comprobante 4547 · FACTURA B 905 · A 25.

Aproximado (el reparto interno por método de pago / comprobante no se fuerza a
cada peso de la foto, pero los TOTALES por dimensión cierran en el gran total):
  - Reparto por método de pago (Gratificación es el bucket más grande, como la foto).

Es idempotente y NO pisa datos reales: todo queda marcado y se recrea al correr.
  - Tickets ...... patente con prefijo `SMKIMG`.
  - Facturas ..... station_id = `SMKIMG`.

Uso:
    python manage.py smoke_dashboard_image          # crea/recrea el set de hoy
    python manage.py smoke_dashboard_image --clear   # borra solo este set
"""
import random
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime, timedelta

from django.core.management.base import BaseCommand
from django.contrib.auth.models import User
from django.db import transaction
from django.utils.timezone import now, localtime, make_aware

from apps.ticket.models import Ticket, VehicleType
from apps.billing.models import Factura

PLATE_PREFIX = "SMKIMG"
STATION = "SMKIMG"
CASHIER_USER = "smoke_cashier"
FACTURA_BASE = 970000
SEED = 20260801  # reparto reproducible (no usar Math/random sin semilla en tests)

# (tipo de vehículo, cantidad de tickets, monto total del grupo) — de la foto.
VEHICLES = [
    ("Auto",      3483, Decimal("50323383.00")),
    ("SUV",       1523, Decimal("26659312.16")),
    ("Pick-up",    308, Decimal("10596795.91")),
    ("Moto",        29, Decimal("306400.00")),
    ("Bicicleta",   22, Decimal("49625.00")),
]
# Suma tickets = 87.935.516,07

# Facturas SIN ticket (la ex "Sin vehículo" → ahora reconciliación).
FACTURAS_SUELTAS_COUNT = 112
FACTURAS_SUELTAS_TOTAL = Decimal("13015960.00")

# Comprobantes vinculados a tickets (de la foto): B 905 y A 25 en total, de los
# cuales 112 B son sueltas → linked = 793 B + 25 A = 818 tickets facturados.
LINKED_A = 25
LINKED_B = 793
FACTURADOS = LINKED_A + LINKED_B  # 818

# Reparto de método de pago para los tickets NO gratificación (2982 = 5365-2383).
# Gratificación va aparte (queda "Sin comprobante"), como en la foto.
GRATIFICATION_COUNT = 2383
NON_GRAT_PM = [
    ("MERCADOPAGO", 1640),
    ("DEBIT_CARD",  1215),
    ("CASH",         105),
    ("CREDIT_CARD",    8),
    ("OTHER",          7),
    (None,             7),  # → "Cortesía" (cierre sin cargo, ≤5 min)
]  # suma 2982

# Método de pago de las facturas sueltas (se reparte cíclicamente).
SUELTAS_PM = ["MERCADOPAGO", "DEBITO", "TARJETA", "EFECTIVO", "OTRO"]


def _split_amount(total, n):
    """Reparte `total` (Decimal) en `n` montos de 2 decimales que suman EXACTO."""
    cents = int((total * 100).to_integral_value(rounding=ROUND_HALF_UP))
    base, rem = divmod(cents, n)
    return [Decimal(base + (1 if i < rem else 0)) / 100 for i in range(n)]


class Command(BaseCommand):
    help = "Siembra el desglose de HOY reproduciendo la foto de referencia del dashboard."

    def add_arguments(self, parser):
        parser.add_argument("--clear", action="store_true",
                            help="Elimina solo el set de este smoke (sin crear).")

    def handle(self, *args, **options):
        if options["clear"]:
            n_f, n_t = self._clear()
            self.stdout.write(self.style.SUCCESS(
                f"[OK] Eliminado: {n_f} facturas, {n_t} tickets (smoke_dashboard_image)."))
            return

        vt = {v.label: v for v in VehicleType.objects.all()}
        faltan = {v[0] for v in VEHICLES} - set(vt)
        if faltan:
            self.stdout.write(self.style.ERROR(
                f"Faltan tipos de vehículo {sorted(faltan)}. Corré `python manage.py seed` primero."))
            return

        rnd = random.Random(SEED)
        base_time = now()

        with transaction.atomic():
            self._clear()
            cashier = self._ensure_cashier()

            # 1) Armar la lista de tickets (vehículo + monto exacto por grupo).
            specs = []  # (vehicle_type_obj, amount)
            for label, count, total in VEHICLES:
                for amount in _split_amount(total, count):
                    specs.append((vt[label], amount))

            # 2) Roles: método de pago + comprobante vinculado (o None), barajados
            #    para que se repartan entre vehículos de forma natural.
            roles = []
            roles += [("GRATIFICATION", None)] * GRATIFICATION_COUNT  # sin comprobante
            non_grat_pms = []
            for code, n in NON_GRAT_PM:
                non_grat_pms += [code] * n
            # De los NO gratificación, los primeros FACTURADOS llevan comprobante.
            cbtes = [1] * LINKED_A + [6] * LINKED_B + [None] * (len(non_grat_pms) - FACTURADOS)
            rnd.shuffle(non_grat_pms)
            rnd.shuffle(cbtes)
            roles += list(zip(non_grat_pms, cbtes))
            rnd.shuffle(roles)

            assert len(roles) == len(specs), (len(roles), len(specs))

            # 3) Crear tickets (bulk) y sus facturas vinculadas.
            tickets = []
            for i, ((veh, amount), (pm, _cbte)) in enumerate(zip(specs, roles)):
                exit_time = base_time - timedelta(seconds=i)
                tickets.append(Ticket(
                    license_plate=f"{PLATE_PREFIX}{i + 1:05d}",
                    vehicle_type=veh,
                    entry_time=exit_time - timedelta(hours=1),
                    exit_time=exit_time,
                    status="CLOSED",
                    total_amount=amount,
                    payment_method=pm,
                ))
            Ticket.objects.bulk_create(tickets, batch_size=1000)

            # Re-fetch para tener PKs de forma portable entre backends.
            saved = list(Ticket.objects.filter(license_plate__startswith=PLATE_PREFIX)
                         .order_by("id"))
            by_plate = {t.license_plate: t for t in saved}

            number = self._next_number()
            facturas = []
            for i, (pm, cbte) in enumerate(roles):
                if cbte is None:
                    continue
                t = by_plate[f"{PLATE_PREFIX}{i + 1:05d}"]
                facturas.append(self._build_factura(
                    number, cbte, t.total_amount, t.payment_method, cashier, ticket=t))
                number += 1

            # 4) Facturas SIN ticket → línea de reconciliación (112 · $13.015.960).
            for k, amount in enumerate(_split_amount(FACTURAS_SUELTAS_TOTAL, FACTURAS_SUELTAS_COUNT)):
                pm = SUELTAS_PM[k % len(SUELTAS_PM)]
                facturas.append(self._build_factura(
                    number, 6, amount, pm, cashier, ticket=None))
                number += 1

            Factura.objects.bulk_create(facturas, batch_size=1000)

        self.stdout.write(self.style.SUCCESS(
            f"\n[OK] Smoke imagen: {len(tickets)} tickets, {len(facturas)} facturas."))
        self._print_expected()
        self.stdout.write("     Limpiar: python manage.py smoke_dashboard_image --clear")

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

    def _next_number(self):
        last = (Factura.objects.filter(station_id=STATION)
                .order_by("-number").values_list("number", flat=True).first())
        return max(FACTURA_BASE, (last or 0) + 1)

    def _build_factura(self, number, cbte, total, pm, cashier, ticket):
        """Arma (sin guardar) una Factura A/B básica. `date` es auto_now_add: en
        bulk_create queda con la fecha de hoy, que es justo lo que necesitamos."""
        if cbte == 1:  # Factura A: neto + IVA 21% discriminado
            neto = (total / Decimal("1.21")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            iva = total - neto
        else:          # Factura B: consumidor final
            neto, iva = total, Decimal("0.00")
        # Método de pago de factura: si viene de un ticket, mapear a los códigos
        # de facturación; si el ticket no tenía método, cae en EFECTIVO.
        fac_pm = pm if pm in dict(Factura._meta.get_field("payment_method").choices) else {
            "CASH": "EFECTIVO", "CREDIT_CARD": "TARJETA", "DEBIT_CARD": "DEBITO",
            "MERCADOPAGO": "MERCADOPAGO", "OTHER": "OTRO",
        }.get(pm, "EFECTIVO")
        return Factura(
            ticket=ticket,
            cbte_tipo=cbte,
            pv=1,
            number=number,
            doc_tipo=80 if cbte == 1 else 99,
            doc_nro="30712345678" if cbte == 1 else "0",
            customer_name="Cliente Smoke S.A." if cbte == 1 else "Consumidor Final",
            total=total,
            imp_neto=neto,
            imp_iva=iva,
            imp_op_ex=Decimal("0.00"),
            payment_method=fac_pm,
            items=[{"description": "ESTADIA", "amount": str(total)}],
            cae="SMOKE" + str(number),
            cashier=cashier,
            station_id=STATION,
        )

    def _clear(self):
        n_f = Factura.objects.filter(station_id=STATION).delete()[0]
        n_t = Ticket.objects.filter(license_plate__startswith=PLATE_PREFIX).delete()[0]
        return n_f, n_t

    def _print_expected(self):
        """Imprime el desglose real de hoy (mismo código del dashboard)."""
        from apps.dashboard.views import _revenue_breakdown

        d = localtime(now()).date()
        day_start = make_aware(datetime(d.year, d.month, d.day))
        b = _revenue_breakdown(day_start, day_start + timedelta(days=1))

        self.stdout.write(self.style.HTTP_INFO(
            f"\n  Desglose de hoy ({d}) - ingreso del dia: $ {b['total']:,.2f} "
            f"({b['closed_count']} tickets, {b['income_count']} eventos)"))
        for titulo, key in (("Metodo de pago", "payment_methods"),
                            ("Tipo de vehiculo", "vehicle_types"),
                            ("Tipo de comprobante", "facturas")):
            filas = list(b[key])
            if key == "vehicle_types":
                recon = b["vehicle_income_reconciliation"]
                if recon["count"] or recon["total"]:
                    filas = filas + [recon]
            suma = sum(r["total"] for r in filas)
            self.stdout.write(f"  - {titulo} (suma={suma:,.2f}):")
            for r in filas:
                label = r["label"].encode("ascii", "replace").decode("ascii")
                self.stdout.write(f"      {label:<20} x{r['count']:<5} $ {r['total']:>16,.2f}")
