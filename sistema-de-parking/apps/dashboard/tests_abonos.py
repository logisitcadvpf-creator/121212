"""El Excel del mes muestra todas las renovaciones de abono en la hoja Abonos."""
import io
from decimal import Decimal
from unittest.mock import patch

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase

from apps.billing.models import Factura
from apps.cashier.models import CashMovement, Shift, WorkDay
from apps.ticket.models import Ticket, VehicleType


class HojaAbonosTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser('admin', password='x')
        cls.shift = cls._turno()

    @classmethod
    def _turno(cls):
        from django.utils.timezone import localdate
        dia = WorkDay.objects.create(date=localdate(), opened_by=cls.user)
        return Shift.objects.create(cashier=cls.user, workday=dia, shift_type='FULL')

    def setUp(self):
        self.client.force_login(self.user)

    def factura(self, descripcion, total='50000.00', tipo=6, numero=1, ticket=None, nombre='JUAN PEREZ', cae='123'):
        total = Decimal(total)
        return Factura.objects.create(
            historico=True, cbte_tipo=tipo, pv=5, number=numero, total=total, imp_neto=total, customer_name=nombre,
            payment_method='TARJETA', items=[{'description': descripcion, 'amount': str(total)}],
            cashier=self.user, ticket=ticket, cae=cae,
        )

    def movimiento(self, metodo, monto, sufijo=''):
        return CashMovement.objects.create(
            shift=self.shift, movement_type='INCOME', payment_method=metodo, amount=Decimal(monto),
            description=f'Renovación suscripción{sufijo} - ANA GOMEZ (AA111BB)',
            notes='Vigencia hasta: 10/11/2026 | Método: x | Mes: Noviembre 2026', created_by=self.user,
        )

    def excel(self):
        r = self.client.get('/dashboard/api/export-month/')
        self.assertEqual(r.status_code, 200)
        return openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)

    def filas(self, wb, hoja):
        return [fila for fila in wb[hoja].iter_rows(values_only=True) if any(c not in (None, '') for c in fila)]

    def buscar(self, filas, texto):
        return [f for f in filas if any(isinstance(c, str) and texto in c for c in f)]

    def test_estan_las_facturadas_y_las_sin_factura(self):
        self.factura('Abono Noviembre', numero=1)
        self.factura('Abono (hasta 10/12/2026)', '60000.00', tipo=1, numero=2, nombre='EMPRESA SA')
        self.movimiento('GRATIFICATION', '40000', ' (Gratificación)')
        self.movimiento('CORTESIA', '0', ' (Cortesía)')
        self.movimiento('CASH', '30000')
        filas = self.filas(self.excel(), 'Abonos')

        juan = self.buscar(filas, 'JUAN PEREZ')[0]
        self.assertEqual(juan[2:6], ('Abono Noviembre', 'FACTURA B 00005-00000001', 'Tarjeta', 50000))
        self.assertEqual(self.buscar(filas, 'EMPRESA SA')[0][3], 'FACTURA A 00005-00000002')
        ana = self.buscar(filas, 'ANA GOMEZ')
        self.assertEqual(len(ana), 3)
        self.assertEqual(ana[0][1:4], ('ANA GOMEZ (AA111BB)', 'Noviembre 2026', 'Sin comprobante'))
        self.assertEqual({a[4] for a in ana}, {'Gratificación', 'Cortesía', 'Efectivo'})
        total = self.buscar(filas, 'TOTAL')[0]
        self.assertEqual(total, ('TOTAL', 5, 180000, None, None, None))

    def test_no_cuenta_facturas_que_no_son_de_abono(self):
        vt = VehicleType.objects.create(code='AUTO_X', label='Auto')
        ticket = Ticket.objects.create(license_plate='CC222DD', vehicle_type=vt)
        self.factura('Abono en un ticket, raro', numero=1, ticket=ticket, nombre='CON TICKET')
        self.factura('HORAS', numero=2, nombre='OTRA COSA')
        wb = self.excel()
        filas = self.filas(wb, 'Abonos')
        self.assertFalse(self.buscar(filas, 'CON TICKET'))
        self.assertFalse(self.buscar(filas, 'OTRA COSA'))
        self.assertTrue(self.buscar(filas, 'Sin datos'))
        # La hoja fiscal sigue completa.
        self.assertTrue(self.buscar(self.filas(wb, 'Facturas'), 'OTRA COSA'))

    def test_la_nota_de_credito_resta(self):
        self.factura('Abono Noviembre', numero=1)
        self.factura('Abono Noviembre', tipo=8, numero=1)
        filas = self.filas(self.excel(), 'Abonos')
        self.assertEqual(self.buscar(filas, 'NOTA DE CRÉDITO B')[0][5], -50000)
        self.assertEqual(self.buscar(filas, 'TOTAL')[0][2], 0)

    def test_factura_de_abono_sigue_en_facturas(self):
        self.factura('Abono Noviembre', numero=7)
        self.assertTrue(self.buscar(self.filas(self.excel(), 'Facturas'), '00005-00000007'))

    def test_sin_cae_se_avisa(self):
        self.factura('Abono Noviembre', numero=9, cae='')
        self.assertTrue(self.buscar(self.filas(self.excel(), 'Abonos'), '00005-00000009 (sin CAE)'))

    def test_resumen_no_suma_dos_veces(self):
        self.factura('Abono Noviembre', numero=1)
        self.movimiento('GRATIFICATION', '40000', ' (Gratificación)')
        filas = self.filas(self.excel(), 'Resumen')
        self.assertEqual(self.buscar(filas, 'Abonos mensuales (con factura)')[0][1:3], (1, 50000))
        self.assertEqual(self.buscar(filas, 'Abonos mensuales (sin factura)')[0][1:3], (1, 40000))
        # El total del período incluye cada renovación una sola vez, igual que el arqueo.
        self.assertEqual(self.buscar(filas, 'TOTAL del período')[0][1], 90000)
        self.assertEqual(self.buscar(filas, 'Sin factura (tickets y abonos)')[0][1], 40000)

    def test_perfil_fiscal_no_ve_gratificaciones(self):
        self.factura('Abono Noviembre', numero=1)
        self.movimiento('GRATIFICATION', '40000', ' (Gratificación)')
        with patch('apps.dashboard.views.user_hides_gratification', return_value=True):
            wb = self.excel()
        filas = self.filas(wb, 'Abonos')
        self.assertTrue(self.buscar(filas, 'JUAN PEREZ'))
        self.assertFalse(self.buscar(filas, 'Gratificación'))
        self.assertFalse(self.buscar(filas, 'ANA GOMEZ'))


class TotalesYConciliacionTest(HojaAbonosTest):
    def ticket(self, monto='1000'):
        from django.utils.timezone import now
        vt, _ = VehicleType.objects.get_or_create(code='AUTO_X', defaults={'label': 'Auto'})
        return Ticket.objects.create(license_plate='CC222DD', vehicle_type=vt, status='CLOSED', exit_time=now(),
                                     total_amount=Decimal(monto), payment_method='CASH', shift=self.shift)

    def test_resumen_con_total_en_cada_tabla(self):
        self.factura('Abono Noviembre', numero=1)
        self.movimiento('GRATIFICATION', '40000', ' (Gratificación)')
        self.movimiento('CORTESIA', '0', ' (Cortesía)')
        wb = self.excel()
        filas = self.filas(wb, 'Resumen')
        totales = [f for f in filas if f[0] == 'TOTAL']
        self.assertEqual(len(totales), 5)  # día, método, vehículo, comprobante, abonos
        self.assertEqual(totales[-1][1:3], (3, 90000))
        self.assertEqual(self.buscar(filas, 'Abonos sin cargo')[0][1:3], (1, 0))
        self.assertEqual(self.buscar(self.filas(wb, 'Abonos'), 'TOTAL')[0][1:3], (3, 90000))

    def test_si_coincide_no_agrega_conciliacion(self):
        self.factura('Abono Noviembre', numero=1)
        self.assertFalse(self.buscar(self.filas(self.excel(), 'Resumen'), 'hoja Facturas'))

    def test_ticket_facturado_dos_veces_se_explica(self):
        t = self.ticket()
        self.factura('HORAS', '1000', numero=1, ticket=t)
        self.factura('HORAS', '1000', numero=2, ticket=t)
        wb = self.excel()
        filas = self.filas(wb, 'Resumen')
        self.assertEqual(self.buscar(filas, 'Facturado (comprobantes')[0][1], 1000)
        self.assertEqual(self.buscar(filas, 'Segunda factura')[0][1], 1000)
        self.assertEqual(self.buscar(filas, 'TOTAL de la hoja Facturas')[0][1], 2000)
        self.assertEqual(self.buscar(self.filas(wb, 'Facturas'), 'Total general')[0][1], 2000)

    def test_correccion_de_iva_se_explica(self):
        t = self.ticket()
        Factura.objects.create(pv=5, number=1, cbte_tipo=6, total=Decimal('1000'), imp_neto=Decimal('1000'),
                               items=[], cashier=self.user, ticket=t, station_id='AUTOCOBRO', cae='1')
        Factura.objects.create(pv=5, number=2, cbte_tipo=8, total=Decimal('1000'), imp_neto=Decimal('1000'),
                               items=[], cashier=self.user, ticket=t, station_id='AUTOCOBRO', cae='2')
        filas = self.filas(self.excel(), 'Resumen')
        self.assertEqual(self.buscar(filas, 'TOTAL del período')[0][1], 1000)
        self.assertEqual(self.buscar(filas, 'corrección de IVA')[0][1], -1000)
        self.assertEqual(self.buscar(filas, 'TOTAL de la hoja Facturas')[0][1], 0)
