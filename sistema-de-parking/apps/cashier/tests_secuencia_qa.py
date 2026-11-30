"""QA #9: bordes de la secuencia completa (turno que cruza medianoche, primer/último número
borrado), cantidad de queries fija, tabla del arqueo compatible con el DataTable y volumen."""
import io
import re
import time as reloj
from datetime import datetime, time, timedelta
from decimal import Decimal

import openpyxl
from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.timezone import localdate

from apps.billing.models import Factura
from apps.cashier.models import CashCount, Shift, WorkDay
from apps.dashboard.views import _tickets_with_factura
from apps.settings.models import UserProfile
from apps.ticket.helpers.secuencia import (
    ABIERTO, COBRADO, INEXISTENTE, secuencia_tickets,
)
from apps.ticket.models import Ticket, TicketDailyCounter, VehicleType

DIA = localdate() - timedelta(days=5)


def hora(h, m=0, dia=DIA):
    return timezone.make_aware(datetime.combine(dia, time(h, m)))


class Datos(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser('qa9s', password='x')
        cls.vt = VehicleType.objects.create(code='AUTO_QA9S', label='Auto')

    @classmethod
    def crear(cls, entrada, **kw):
        return Ticket.objects.create(license_plate='QA', vehicle_type=cls.vt, entry_time=entrada, **kw)


class TurnoQueCruzaMedianocheTest(Datos):
    """Turno de 22:00 a 06:00: entran los dos días, en orden, con los borrados de cada uno."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        manana = DIA + timedelta(days=1)
        cls.d1_antes = cls.crear(hora(20))                       # D1 0001, antes del turno
        b = cls.crear(hora(21))                                   # D1 0002 borrado antes del turno
        cls.b_antes = b.ticket_number
        b.delete()
        cls.d1_antes2 = cls.crear(hora(21, 30))                   # cierra la ventana del borrado antes del turno
        cls.d1_turno = cls.crear(hora(22, 30))                    # D1 0004
        b = cls.crear(hora(23, 50))                               # D1 0004 último del día, borrado
        cls.b_ultimo_d1 = b.ticket_number
        b.delete()
        b = cls.crear(hora(0, 10, dia=manana))                    # D2 0001 primero del día, borrado
        cls.b_primero_d2 = b.ticket_number
        b.delete()
        cls.d2_turno = cls.crear(hora(1, dia=manana), status='CLOSED', exit_time=hora(2, dia=manana),
                                 payment_method='CASH', total_amount=Decimal('100'))  # D2 0002
        cls.d2_despues = cls.crear(hora(7, dia=manana))           # D2 0003, después del turno
        cls.desde, cls.hasta = hora(22), hora(6, dia=manana)

    def test_orden_y_borrados_de_los_dos_dias(self):
        filas = secuencia_tickets(self.desde, self.hasta, contados=[self.d2_turno.pk])
        resumen = [(f.numero, f.estado) for f in filas]
        self.assertEqual(resumen, [
            (self.d1_turno.ticket_number, ABIERTO),
            (self.b_ultimo_d1, INEXISTENTE),
            (self.b_primero_d2, INEXISTENTE),
            (self.d2_turno.ticket_number, COBRADO),
        ])
        # El borrado entre dos tickets anteriores al turno no aparece (su ventana de creación no toca el rango).
        self.assertNotIn(self.b_antes, [f.numero for f in filas])
        self.assertEqual([f.monto for f in filas], [None, None, None, Decimal('100')])

    def test_dia_completo_primer_numero_borrado(self):
        manana = DIA + timedelta(days=1)
        filas = secuencia_tickets(hora(0, dia=manana), hora(0, dia=manana + timedelta(days=1)))
        self.assertEqual([f.numero for f in filas],
                         [self.b_primero_d2, self.d2_turno.ticket_number, self.d2_despues.ticket_number])


class QueriesFijasYVolumenTest(Datos):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        wd = WorkDay.objects.create(date=DIA, opened_by=cls.user)
        cls.turno = Shift.objects.create(cashier=cls.user, workday=wd, shift_type='FULL', initial_cash=Decimal('0'))
        Shift.objects.filter(pk=cls.turno.pk).update(opened_at=hora(0), status='OPEN')
        cls.turno.refresh_from_db()
        CashCount.objects.create(shift=cls.turno, count_type='OPENING', counted_by=cls.user,
                                 total_counted=Decimal('0'), expected_amount=Decimal('0'))

    @classmethod
    def masivo(cls, n, dia=DIA, desde_seq=1):
        """n tickets con bulk_create (numeración y contador cargados a mano), uno de cada 7 borrado,
        mitad cobrados en el turno."""
        objs = []
        for i in range(desde_seq, desde_seq + n):
            if i % 7 == 0:
                continue
            entrada = hora(0, dia=dia) + timedelta(seconds=i * 20)
            cobrado = i % 2 == 0
            objs.append(Ticket(
                license_plate=f'M{i}', vehicle_type=cls.vt, entry_time=entrada, ticket_number=f'T{dia:%y%m%d}{i:04d}',
                status='CLOSED' if cobrado else 'OPEN', exit_time=entrada + timedelta(minutes=5) if cobrado else None,
                payment_method='CASH' if cobrado else None, total_amount=Decimal('10') if cobrado else None,
                shift=cls.turno if cobrado else None,
            ))
        Ticket.objects.bulk_create(objs)
        TicketDailyCounter.objects.update_or_create(day=dia, defaults={'value': desde_seq + n - 1})

    def contar(self):
        contados = list(self.turno.tickets.filter(status='CLOSED').values_list('pk', flat=True))
        with CaptureQueriesContext(connection) as q:
            filas = secuencia_tickets(self.turno.opened_at, hora(23, 59), contados=contados)
            [(f.leyenda, f.ticket and f.ticket.vehicle_type.label) for f in filas]
        return len(q.captured_queries), filas

    def test_queries_no_crecen_con_los_tickets(self):
        self.masivo(10)
        pocas, filas_pocas = self.contar()
        self.masivo(300, desde_seq=11)
        muchas, filas = self.contar()
        self.assertEqual(pocas, muchas)
        self.assertEqual(len(filas), 310)  # incluye los borrados
        self.assertEqual(sum(1 for f in filas if f.estado == INEXISTENTE), 310 // 7)

    def test_arqueo_y_resumen_con_mucho_volumen(self):
        self.masivo(3000)
        self.client.force_login(self.user)
        inicio = reloj.monotonic()
        r = self.client.get(reverse('cashier:closing_count'))
        self.assertEqual(r.status_code, 200)
        filas = r.context['secuencia']
        self.assertEqual(len(filas), 3000)
        self.assertEqual(sum(f.monto for f in filas if f.monto is not None),
                         sum(t.total_amount for t in self.turno.tickets.filter(status='CLOSED')))
        self.assertLess(reloj.monotonic() - inicio, 30)

    def test_excel_con_mucho_volumen(self):
        self.masivo(3000)
        self.client.force_login(self.user)
        inicio = reloj.monotonic()
        r = self.client.get('/dashboard/api/export-month/', {'start': f'{DIA:%Y-%m-%d}', 'end': f'{DIA:%Y-%m-%d}'})
        self.assertEqual(r.status_code, 200)
        self.assertLess(reloj.monotonic() - inicio, 30)
        filas = list(openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)['Tickets'].iter_rows(values_only=True))
        total = next(f for f in filas if f[0] == 'TOTAL')
        cobrados = Ticket.objects.filter(status='CLOSED').count()
        self.assertEqual(total[6], cobrados * 10)


class TablaDelArqueoTest(Datos):
    """closing.js arma un DataTable con `columnDefs targets: 7` (Monto): todas las filas tienen que
    tener 8 celdas y la columna 8 tiene que ser Monto, también en las filas de números borrados."""

    def test_ocho_columnas_en_todas_las_filas(self):
        wd = WorkDay.objects.create(date=localdate(), opened_by=self.user)
        turno = Shift.objects.create(cashier=self.user, workday=wd, shift_type='FULL', initial_cash=Decimal('0'))
        Shift.objects.filter(pk=turno.pk).update(opened_at=timezone.now() - timedelta(hours=2))
        CashCount.objects.create(shift=turno, count_type='OPENING', counted_by=self.user,
                                 total_counted=Decimal('0'), expected_amount=Decimal('0'))
        ahora = timezone.now() - timedelta(minutes=30)
        self.crear(ahora, status='CLOSED', shift=turno, exit_time=ahora + timedelta(minutes=5),
                   payment_method='CASH', total_amount=Decimal('50'))
        self.crear(ahora + timedelta(minutes=1)).delete()
        self.crear(ahora + timedelta(minutes=2))
        self.client.force_login(self.user)
        html = self.client.get(reverse('cashier:closing_count')).content.decode()
        tabla = re.search(r'<table id="ticketsTable".*?</table>', html, re.S).group(0)
        cabecera = re.findall(r'<th[^>]*>(.*?)</th>', tabla, re.S)
        self.assertEqual(len(cabecera), 8)
        self.assertEqual(cabecera[7].strip(), 'Monto')
        filas = re.findall(r'<tr[^>]*>(.*?)</tr>', tabla.split('<tbody>')[1], re.S)
        self.assertEqual(len(filas), 3)
        for fila in filas:
            self.assertEqual(len(re.findall(r'<td', fila)), 8, fila)
        self.assertNotIn('<td colspan', tabla)


class VistaFiscalIgualQueAntesTest(Datos):
    """En la vista fiscal, los cobrados que se ven son exactamente los que mostraba la hoja vieja
    (cerrados del rango, sin gratificación, con algún comprobante; aunque no tenga CAE)."""

    def test_cobrados_visibles(self):
        con_cae = self.crear(hora(9), status='CLOSED', exit_time=hora(10), payment_method='CASH',
                             total_amount=Decimal('100'))
        sin_cae = self.crear(hora(9, 5), status='CLOSED', exit_time=hora(10), payment_method='CASH',
                             total_amount=Decimal('200'))
        self.crear(hora(9, 10), status='CLOSED', exit_time=hora(10), payment_method='CASH',
                   total_amount=Decimal('300'))  # sin comprobante
        self.crear(hora(9, 15), status='CLOSED', exit_time=hora(10), payment_method='GRATIFICATION',
                   total_amount=Decimal('400'))
        fac = dict(cbte_tipo=6, pv=5, customer_name='X', payment_method='EFECTIVO',
                   items=[{'description': 'Estacionamiento', 'amount': '1'}], cashier=self.user)
        Factura.objects.create(number=91, total=Decimal('100'), imp_neto=Decimal('100'), ticket=con_cae, cae='1', **fac)
        Factura.objects.create(number=92, total=Decimal('200'), imp_neto=Decimal('200'), ticket=sin_cae, cae='', **fac)
        UserProfile.objects.update_or_create(user=self.user, defaults={'hide_gratification': True, 'role': 'ADMIN'})
        self.client.force_login(self.user)
        r = self.client.get('/dashboard/api/export-month/', {'start': f'{DIA:%Y-%m-%d}', 'end': f'{DIA:%Y-%m-%d}'})
        filas = list(openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)['Tickets'].iter_rows(values_only=True))
        con_monto = {f[0] for f in filas if f[0] and f[0] not in ('TOTAL', 'Ticket') and f[6] not in (None, '')}
        viejo = _tickets_with_factura(Ticket.objects.exclude(payment_method='GRATIFICATION').filter(
            status='CLOSED', exit_time__gte=hora(0), exit_time__lt=hora(0) + timedelta(days=1)))
        self.assertEqual(con_monto, set(viejo.values_list('ticket_number', flat=True)))
        self.assertEqual(con_monto, {con_cae.ticket_number, sin_cae.ticket_number})
        self.assertEqual(next(f for f in filas if f[0] == 'TOTAL')[6], 300)
