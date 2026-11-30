"""#9: secuencia completa de tickets en Resumen de turno, Arqueo de cierre y Excel mensual.

Es solo visualización: los totales tienen que dar exactamente lo mismo que antes.
"""
import io
from datetime import datetime, time, timedelta
from decimal import Decimal

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localdate, localtime

from apps.billing.models import Factura
from apps.cashier.models import CashCount, Shift, WorkDay
from apps.dashboard.views import _revenue_breakdown, _tickets_with_factura
from apps.settings.models import UserProfile
from apps.ticket.helpers.secuencia import (
    ABIERTO, ANULADO, ANULADO_CONTROL, COBRADO, COBRADO_OTRO, INEXISTENTE, LEYENDA_INEXISTENTE, secuencia_tickets,
)
from apps.ticket.models import ControlGeneral, Ticket, VehicleType

DIA = localdate() - timedelta(days=3)


def hora(h, m=0, dia=DIA):
    return timezone.make_aware(datetime.combine(dia, time(h, m)))


def fmt(dt):
    return localtime(dt).strftime('%d/%m %H:%M')


def tickets_sheet_original(tickets):
    """Copia de `_tickets_sheet` de origin/la rama de desarrollo (antes de #9), para comparar."""
    labels_map = dict(Ticket.PAYMENT_METHOD_CHOICES)
    rows = [[
        t.ticket_number or '',
        localtime(t.exit_time).strftime('%d/%m/%Y %H:%M') if t.exit_time else '',
        t.license_plate or '',
        t.vehicle_type.label if t.vehicle_type_id else '',
        labels_map.get(t.payment_method) or (t.payment_method or ''),
        float(t.total_amount or 0),
    ] for t in tickets.select_related('vehicle_type').order_by('exit_time')]
    total = round(sum(r[5] for r in rows), 2) if rows else None
    return rows, total


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser('admin9', password='x', first_name='Ana', last_name='Caja')
        cls.otro = User.objects.create_user('cajero9', password='x', first_name='Beto', last_name='Turno')
        cls.vt = VehicleType.objects.create(code='AUTO_S9', label='Auto')

        wd = WorkDay.objects.create(date=DIA, opened_by=cls.user)
        cls.turno = Shift.objects.create(cashier=cls.user, workday=wd, shift_type='FULL', initial_cash=Decimal('1000'))
        Shift.objects.filter(pk=cls.turno.pk).update(opened_at=hora(8), closed_at=hora(16), status='CLOSED')
        cls.turno.refresh_from_db()
        wd2 = WorkDay.objects.create(date=DIA + timedelta(days=1), opened_by=cls.otro)
        cls.otro_turno = Shift.objects.create(cashier=cls.otro, workday=wd2, shift_type='FULL',
                                              initial_cash=Decimal('0'))

        def crear(entrada, **kw):
            return Ticket.objects.create(license_plate=kw.pop('patente', 'AA000AA'), vehicle_type=cls.vt,
                                         entry_time=entrada, **kw)

        # Se crean en orden de entrada: la secuencia diaria sale 0001, 0002, ...
        cls.t_antes = crear(hora(7), patente='AB001', status='CLOSED', shift=cls.turno, exit_time=hora(8, 30),
                            payment_method='CASH', total_amount=Decimal('700'))
        cls.t_cobrado = crear(hora(8, 10), patente='AB002', status='CLOSED', shift=cls.turno, exit_time=hora(9),
                              payment_method='CASH', total_amount=Decimal('1000'))
        borrado = crear(hora(8, 20), patente='AB003')
        cls.numero_borrado = borrado.ticket_number
        borrado.delete()
        cls.t_abierto = crear(hora(8, 30), patente='AB004')
        cls.t_anulado = crear(hora(9), patente='AB005', status='ANULADO', voided_at=hora(10), exit_time=hora(10),
                              voided_by=cls.user, void_reason='DUPLICADO', void_note='salió dos veces',
                              total_amount=Decimal('0'), payment_method=None, shift=cls.turno)
        control = ControlGeneral.objects.create(created_by=cls.otro, total_abiertos=1, anulados=1)
        cls.t_control = crear(hora(9, 30), patente='AB006', status='ANULADO', voided_at=hora(15), exit_time=hora(15),
                              voided_by=cls.otro, void_reason='CONTROL_GENERAL', void_control=control,
                              total_amount=Decimal('0'), payment_method=None)
        cls.t_otro_turno = crear(hora(10), patente='AB007', status='CLOSED', shift=cls.otro_turno,
                                 exit_time=hora(9, dia=DIA + timedelta(days=1)), payment_method='DEBIT_CARD',
                                 total_amount=Decimal('2000'))
        cls.t_grat = crear(hora(11), patente='AB008', status='CLOSED', shift=cls.turno, exit_time=hora(11, 30),
                           payment_method='GRATIFICATION', total_amount=Decimal('500'))
        # Después del cierre del turno: no van en el turno (tampoco el número borrado de las 18).
        cls.t_despues = crear(hora(17), patente='AB009')
        borrado2 = crear(hora(18), patente='AB010')
        cls.numero_borrado_despues = borrado2.ticket_number
        borrado2.delete()

    def setUp(self):
        self.client.force_login(self.user)

    def ocultar_gratificacion(self, user=None):
        UserProfile.objects.update_or_create(user=user or self.user,
                                             defaults={'hide_gratification': True, 'role': 'ADMIN'})

    def esperado_turno(self, oculta=False):
        filas = [
            (self.t_antes.ticket_number, COBRADO, 'Cobrado', Decimal('700')),
            (self.t_cobrado.ticket_number, COBRADO, 'Cobrado', Decimal('1000')),
            (self.numero_borrado, INEXISTENTE, LEYENDA_INEXISTENTE, None),
            (self.t_abierto.ticket_number, ABIERTO, 'Abierto', None),
            (self.t_anulado.ticket_number, ANULADO,
             f'Anulado el {fmt(hora(10))} por Ana Caja — Ticket duplicado: salió dos veces', None),
            (self.t_control.ticket_number, ANULADO_CONTROL,
             f'Anulado por control general el {fmt(hora(15))} por Beto Turno', None),
            (self.t_otro_turno.ticket_number, COBRADO_OTRO,
             f'Cobrado el {fmt(self.t_otro_turno.exit_time)}', None),
            (self.t_grat.ticket_number, COBRADO, 'Cobrado', Decimal('500')),
        ]
        if oculta:
            filas = [f for f in filas if f[0] != self.t_grat.ticket_number]
        return filas

    @staticmethod
    def resumir(secuencia):
        return [(f.numero, f.estado, f.leyenda, f.monto) for f in secuencia]


class HelperTest(Base):
    def test_numeros_correlativos(self):
        dia = f'T{DIA:%y%m%d}'
        self.assertEqual(self.t_antes.ticket_number, f'{dia}0001')
        self.assertEqual(self.numero_borrado, f'{dia}0003')
        self.assertEqual(self.t_grat.ticket_number, f'{dia}0008')

    def test_rango_del_turno_en_orden_y_con_leyendas(self):
        contados = self.turno.tickets.filter(status='CLOSED').values_list('pk', flat=True)
        filas = secuencia_tickets(self.turno.opened_at, self.turno.closed_at, contados=contados)
        self.assertEqual(self.resumir(filas), self.esperado_turno())

    def test_dia_completo_incluye_lo_de_despues_del_turno(self):
        filas = secuencia_tickets(hora(0), hora(0) + timedelta(days=1))
        numeros = [f.numero for f in filas]
        self.assertEqual(numeros, sorted(numeros))
        self.assertEqual(len(numeros), 10)
        self.assertIn(self.numero_borrado_despues, numeros)
        # Sin `contados`, nada lleva monto.
        self.assertTrue(all(f.monto is None for f in filas))

    def test_sin_n_mas_1(self):
        contados = list(self.turno.tickets.filter(status='CLOSED').values_list('pk', flat=True))
        with self.assertNumQueries(3):  # tickets, contadores diarios y números existentes
            filas = secuencia_tickets(self.turno.opened_at, self.turno.closed_at, contados=contados)
            [(f.leyenda, f.ticket and f.ticket.vehicle_type.label) for f in filas]


class ResumenDeTurnoTest(Base):
    def url(self):
        return reverse('cashier:shift_summary', kwargs={'shift_id': self.turno.pk})

    def test_tabla_completa_y_totales_sin_cambios(self):
        r = self.client.get(self.url())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.resumir(r.context['secuencia']), self.esperado_turno())
        # Los totales salen de las funciones de siempre.
        self.assertEqual(r.context['total_collected'], Decimal('2200'))
        self.assertEqual(r.context['expected_cash'], Decimal('3200'))
        self.assertEqual(r.context['total_tickets'], 3)
        self.assertEqual(r.context['total_collected'], self.turno.get_total_collected())
        # Lo que suma la columna Monto es lo mismo que sumaba la tabla vieja.
        vieja = sum(t.total_amount for t in self.turno.tickets.filter(status='CLOSED'))
        self.assertEqual(sum(f.monto for f in r.context['secuencia'] if f.monto is not None), vieja)
        self.assertContains(r, LEYENDA_INEXISTENTE)
        self.assertContains(r, 'Anulado por control general')
        self.assertNotContains(r, self.t_despues.ticket_number)

    def test_respeta_hide_gratification(self):
        self.ocultar_gratificacion()
        r = self.client.get(self.url())
        self.assertEqual(self.resumir(r.context['secuencia']), self.esperado_turno(oculta=True))
        self.assertEqual(r.context['total_collected'], Decimal('1700'))
        self.assertEqual(r.context['total_tickets'], 2)
        self.assertNotContains(r, self.t_grat.ticket_number)


class ArqueoDeCierreTest(Base):
    def setUp(self):
        super().setUp()
        Shift.objects.filter(pk=self.turno.pk).update(status='OPEN', closed_at=None)
        self.turno.refresh_from_db()
        CashCount.objects.create(shift=self.turno, count_type='OPENING', counted_by=self.user,
                                 total_counted=Decimal('1000'), expected_amount=Decimal('1000'))

    def test_tabla_completa_hasta_ahora_y_totales_sin_cambios(self):
        r = self.client.get(reverse('cashier:closing_count'))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('error', r.context)
        filas = self.resumir(r.context['secuencia'])
        # Turno abierto: el rango llega hasta ahora, así que entran también los de la tarde.
        self.assertEqual(filas[:8], self.esperado_turno())
        self.assertEqual(filas[8], (self.t_despues.ticket_number, ABIERTO, 'Abierto', None))
        self.assertEqual(filas[9], (self.numero_borrado_despues, INEXISTENTE, LEYENDA_INEXISTENTE, None))
        self.assertEqual(r.context['expected_cash'], Decimal('3200'))
        self.assertEqual(r.context['payment_methods_total'], Decimal('2200'))
        self.assertEqual(r.context['total_tickets'], 3)
        self.assertEqual(sum(f.monto for f in r.context['secuencia'] if f.monto is not None), Decimal('2200'))
        self.assertContains(r, 'id="ticketsTable"')

    def test_respeta_hide_gratification(self):
        self.ocultar_gratificacion()
        r = self.client.get(reverse('cashier:closing_count'))
        numeros = [f.numero for f in r.context['secuencia']]
        self.assertNotIn(self.t_grat.ticket_number, numeros)
        self.assertEqual(r.context['payment_methods_total'], Decimal('1700'))
        # El efectivo esperado es el mismo para todos (la gratificación está en el cajón).
        self.assertEqual(r.context['expected_cash'], Decimal('3200'))
        self.assertEqual(sum(f.monto for f in r.context['secuencia'] if f.monto is not None), Decimal('1700'))


class ExcelMensualTest(Base):
    def libro(self):
        r = self.client.get('/dashboard/api/export-month/', {'start': f'{DIA:%Y-%m-%d}', 'end': f'{DIA:%Y-%m-%d}'})
        self.assertEqual(r.status_code, 200)
        return openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)

    def filas_tickets(self, libro):
        filas = list(libro['Tickets'].iter_rows(values_only=True))
        i = next(n for n, f in enumerate(filas) if f[0] == 'Ticket')
        self.assertEqual(filas[i], ('Ticket', 'Salida', 'Patente', 'Vehículo', 'Método de pago', 'Estado', 'Monto'))
        return [f for f in filas[i + 1:] if f[0]]

    def contados(self, fiscal=False):
        inicio, fin = hora(0), hora(0) + timedelta(days=1)
        qs = Ticket.objects.all()
        if fiscal:
            qs = qs.exclude(payment_method='GRATIFICATION')
        qs = qs.filter(status='CLOSED', exit_time__gte=inicio, exit_time__lt=fin)
        if fiscal:
            qs = _tickets_with_factura(qs)
        return qs

    def test_secuencia_del_mes_con_estado_y_total_igual(self):
        filas = self.filas_tickets(self.libro())
        datos, total = filas[:-1], filas[-1]
        numeros = [f[0] for f in datos]
        self.assertEqual(numeros, sorted(numeros))
        self.assertEqual(len(datos), 10)  # el día completo, con los dos números borrados
        por_numero = {f[0]: f for f in datos}
        self.assertEqual(por_numero[self.numero_borrado][5], LEYENDA_INEXISTENTE)
        self.assertEqual(por_numero[self.t_abierto.ticket_number][5], 'Abierto')
        self.assertTrue(por_numero[self.t_anulado.ticket_number][5].startswith('Anulado el '))
        self.assertTrue(por_numero[self.t_control.ticket_number][5].startswith('Anulado por control general'))
        self.assertEqual(por_numero[self.t_otro_turno.ticket_number][5],
                         f'Cobrado el {fmt(self.t_otro_turno.exit_time)}')
        self.assertIn(por_numero[self.t_otro_turno.ticket_number][6], (None, ''))
        self.assertEqual(por_numero[self.t_cobrado.ticket_number][4:7], ('Efectivo', 'Cobrado', 1000))

        # Mismas filas con monto y mismo TOTAL que la hoja original.
        originales, total_original = tickets_sheet_original(self.contados())
        self.assertEqual(total[0], 'TOTAL')
        self.assertEqual(total[6], total_original)
        self.assertEqual(total_original, 2200)
        con_monto = {f[0]: f[6] for f in datos if f[6] not in (None, '')}
        self.assertEqual(con_monto, {r[0]: r[5] for r in originales})

    def test_el_resumen_no_cambia(self):
        libro = self.libro()
        filas = list(libro['Resumen'].iter_rows(values_only=True))
        total = next(f for f in filas if f[0] == 'TOTAL del período (tickets + abonos + facturas)')
        esperado = _revenue_breakdown(hora(0), hora(0) + timedelta(days=1), Ticket.objects.all(), False)['total']
        self.assertEqual(total[1], float(esperado))

    def test_vista_fiscal_respeta_hide_gratification(self):
        Factura.objects.create(
            historico=True, cbte_tipo=6, pv=5, number=1, total=Decimal('700'), imp_neto=Decimal('700'),
            customer_name='X', payment_method='EFECTIVO', items=[{'description': 'Estacionamiento', 'amount': '700'}],
            cashier=self.user, ticket=self.t_antes, cae='123',
        )
        self.ocultar_gratificacion()
        filas = self.filas_tickets(self.libro())
        datos, total = filas[:-1], filas[-1]
        numeros = [f[0] for f in datos]
        self.assertNotIn(self.t_grat.ticket_number, numeros)
        # En la vista fiscal los cobrados sin comprobante tampoco se muestran.
        self.assertNotIn(self.t_cobrado.ticket_number, numeros)
        self.assertIn(self.t_abierto.ticket_number, numeros)
        self.assertNotIn('Gratificación', [c for f in datos for c in f])
        # Un ticket oculto no aparece como "eliminado": existe.
        inexistentes = {f[0] for f in datos if f[5] == LEYENDA_INEXISTENTE}
        self.assertEqual(inexistentes, {self.numero_borrado, self.numero_borrado_despues})
        _, total_original = tickets_sheet_original(self.contados(fiscal=True))
        self.assertEqual(total[6], total_original)
        self.assertEqual(total_original, 700)
