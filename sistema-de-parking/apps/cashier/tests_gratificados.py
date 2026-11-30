"""Gratificaciones y abonos sin factura: cajón, arqueo, dashboard y perfil que las oculta."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils.timezone import localdate, now

from apps.billing.models import Factura
from apps.cashier.models import CashCount, CashMovement, Shift, WorkDay
from apps.dashboard.views import _revenue_breakdown
from apps.ticket.models import Ticket, VehicleType

OCULTA = 'apps.cashier.views.user_hides_gratification'


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser('admin', password='x')
        dia = WorkDay.objects.create(date=localdate(), opened_by=cls.user)
        cls.turno = Shift.objects.create(cashier=cls.user, workday=dia, shift_type='FULL', initial_cash=Decimal('1000'))
        cls.vt = VehicleType.objects.create(code='AUTO_G', label='Auto')

    def setUp(self):
        self.client.force_login(self.user)

    def abono(self, metodo, monto, sufijo=''):
        return CashMovement.objects.create(
            shift=self.turno, movement_type='INCOME', payment_method=metodo, amount=Decimal(monto),
            description=f'Renovación suscripción{sufijo} - X (AA111AA)', created_by=self.user,
        )

    def ticket(self, metodo, monto):
        return Ticket.objects.create(license_plate='TT111TT', vehicle_type=self.vt, status='CLOSED', shift=self.turno,
                                     total_amount=Decimal(monto), payment_method=metodo, exit_time=now())

    def desglose(self, fiscal=False):
        return _revenue_breakdown(now() - timedelta(hours=1), now() + timedelta(hours=1), Ticket.objects.all(), fiscal)


class EfectivoEsperadoTest(Base):
    def test_lo_gratificado_entra_al_cajon(self):
        self.abono('GRATIFICATION', '50000', ' (Gratificación)')
        self.ticket('GRATIFICATION', '8000')
        self.assertEqual(self.turno.get_expected_cash(), Decimal('59000'))

    def test_efectivo_suma_y_lo_demas_no(self):
        self.abono('CASH', '20000')
        self.abono('CORTESIA', '0', ' (Cortesía)')
        self.abono('CREDIT_CARD', '30000')
        self.abono('MERCADOPAGO', '30000')
        self.ticket('CASH', '5000')
        self.ticket('DEBIT_CARD', '7000')
        self.assertEqual(self.turno.get_expected_cash(), Decimal('26000'))

    def test_el_ajuste_del_arqueo_no_cambia_lo_esperado(self):
        CashMovement.objects.create(shift=self.turno, movement_type='ADJUSTMENT', amount=Decimal('500'),
                                    description='Ajuste de arqueo — Sobrante', created_by=self.user)
        self.assertEqual(self.turno.get_expected_cash(), Decimal('1000'))

    def test_el_cierre_cuadra_contando_la_gratificacion(self):
        self.abono('GRATIFICATION', '50000', ' (Gratificación)')
        arqueo = CashCount.objects.create(shift=self.turno, count_type='CLOSING', counted_by=self.user,
                                          total_counted=Decimal('51000'),
                                          expected_amount=self.turno.get_expected_cash())
        self.assertEqual(arqueo.expected_amount, Decimal('51000'))


class DashboardTest(Base):
    def test_coincide_con_el_arqueo(self):
        self.abono('GRATIFICATION', '50000', ' (Gratificación)')
        self.abono('CASH', '20000')
        self.abono('CORTESIA', '0', ' (Cortesía)')
        self.ticket('GRATIFICATION', '8000')
        d = self.desglose()
        self.assertEqual(d['total'], 78000)
        self.assertEqual(Decimal(str(d['total'])), self.turno.get_total_collected())
        metodos = {r['label']: r['total'] for r in d['payment_methods']}
        self.assertEqual(metodos, {'Gratificación': 58000, 'Efectivo': 20000})
        self.assertEqual(d['income_count'], 3)

    def test_por_vehiculo_cierra_con_la_linea_sin_ticket(self):
        self.abono('CASH', '20000')
        self.ticket('CASH', '8000')
        d = self.desglose()
        vehiculos = sum(r['total'] for r in d['vehicle_types'])
        self.assertEqual(vehiculos + d['vehicle_income_reconciliation']['total'], d['total'])

    def test_abono_facturado_no_se_duplica(self):
        Factura.objects.create(pv=5, number=1, total=Decimal('50000'), imp_neto=Decimal('50000'), cashier=self.user,
                               items=[{'description': 'Abono', 'amount': '50000'}], shift=self.turno)
        self.assertEqual(self.desglose()['total'], 50000)

    def test_vista_fiscal_no_ve_abonos_sin_factura(self):
        self.abono('GRATIFICATION', '50000', ' (Gratificación)')
        self.abono('CASH', '20000')
        self.assertEqual(self.desglose(fiscal=True)['total'], 0)

    def grafico(self):
        return self.client.get('/dashboard/api/billing-split/').json()

    def test_facturado_resta_las_notas_de_credito(self):
        for tipo, numero in ((6, 1), (8, 2)):
            Factura.objects.create(cbte_tipo=tipo, pv=5, number=numero, total=Decimal('1000'),
                                   imp_neto=Decimal('1000'), cashier=self.user, items=[])
        Factura.objects.create(cbte_tipo=6, pv=5, number=3, total=Decimal('700'), imp_neto=Decimal('700'),
                               cashier=self.user, items=[])
        self.assertEqual(self.grafico()['values'][0], 700)

    def test_grafico_oculta_abonos_a_quien_no_ve_gratificacion(self):
        self.abono('GRATIFICATION', '50000', ' (Gratificación)')
        self.assertEqual(self.grafico()['values'][1], 50000)
        with patch('apps.dashboard.views.user_hides_gratification', return_value=True):
            self.assertEqual(self.grafico()['values'][1], 0)


class PerfilOcultoTest(Base):
    def setUp(self):
        super().setUp()
        self.abono('GRATIFICATION', '50000', ' (Gratificación)')
        self.abono('CASH', '20000')
        self.ticket('GRATIFICATION', '8000')
        self.ticket('CASH', '5000')

    def test_modelo_oculta_del_total_y_de_la_cuenta(self):
        self.assertEqual(self.turno.get_total_collected(), Decimal('83000'))
        self.assertEqual(self.turno.get_total_collected(hide_gratification=True), Decimal('25000'))
        self.assertEqual(self.turno.get_total_tickets(), 2)
        self.assertEqual(self.turno.get_total_tickets(hide_gratification=True), 1)

    def test_el_efectivo_esperado_es_igual_para_todos(self):
        self.assertEqual(self.turno.get_expected_cash(), Decimal('84000'))

    def test_pantallas(self):
        CashCount.objects.create(shift=self.turno, count_type='OPENING', counted_by=self.user,
                                 total_counted=Decimal('1000'))
        for nombre, args in (('cashier:current_shift', {}), ('cashier:closing_count', {}),
                             ('cashier:shift_summary', {'shift_id': self.turno.id})):
            url = reverse(nombre, kwargs=args)
            with self.subTest(pantalla=nombre):
                self.assertIn('(Gratificación)', self.client.get(url).content.decode())
                with patch(OCULTA, return_value=True), \
                        patch('apps.settings.models.user_hides_gratification', return_value=True):
                    html = self.client.get(url).content.decode()
                self.assertNotIn('(Gratificación)', html)

    def test_estado_del_turno(self):
        with patch(OCULTA, return_value=True):
            r = self.client.get(reverse('cashier:shift_status_api')).json()
        self.assertEqual(r['shift']['total_collected'], 25000)
        self.assertEqual(r['shift']['total_tickets'], 1)


class AbonosPorCadaMetodoTest(Base):
    """Cobros reales de abono por los endpoints: tienen que verse en el arqueo y en el reporte."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from apps.billing.models import FiscalConfig
        from apps.ticket.models import FrequentClient
        cfg = FiscalConfig.load()
        cfg.mock_mode = True
        cfg.punto_venta = 5
        cfg.cuit = '20000000001'
        cfg.save()
        cls.abonado = FrequentClient.objects.create(
            full_name='JUAN PEREZ', license_plate='AA111AA', vehicle_type=cls.vt,
            monthly_amount=Decimal('100000'), is_active=True,
        )

    def renovar_con_factura(self, metodo_factura, metodo_abono, monto):
        cuerpo = {
            'cbte_tipo': 6, 'doc_tipo': 99, 'doc_nro': '0', 'customer_name': 'JUAN PEREZ',
            'items': [{'description': 'Abono Noviembre', 'amount': monto}], 'total': monto, 'imp_neto': monto,
            'imp_iva': '0.00', 'payment_method': metodo_factura, 'skip_print': True,
            'frequent_client_id': self.abonado.id,
        }
        r = self.client.post('/api/billing/', json.dumps(cuerpo), content_type='application/json')
        self.assertEqual(r.status_code, 201, r.content)
        return self.renovar(metodo_abono, emitir=True)

    def renovar(self, metodo, emitir=False):
        r = self.client.post(f'/ticket/client/{self.abonado.id}/quick-renew/', json.dumps({
            'month': 11, 'year': 2026, 'payment_method': metodo, 'emitir_comprobante': emitir,
        }), content_type='application/json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_cada_metodo_aparece_en_arqueo_y_reporte(self):
        self.renovar_con_factura('MERCADOPAGO', 'MERCADOPAGO', '100000.00')
        self.renovar_con_factura('EFECTIVO', 'CASH', '110000.00')
        self.renovar_con_factura('TARJETA', 'CREDIT_CARD', '120000.00')
        self.renovar_con_factura('DEBITO', 'DEBIT_CARD', '130000.00')
        self.renovar('GRATIFICATION')  # sin factura, por el mensual: 100000
        self.renovar('CORTESIA')       # $0

        self.assertEqual(dict(self.turno.get_revenue_by_method()), {
            'Efectivo': Decimal('110000'), 'Tarjeta de Crédito': Decimal('120000'),
            'Tarjeta de Débito': Decimal('130000'), 'Mercadopago': Decimal('100000'),
            'Gratificación': Decimal('100000'),
        })
        # Al cajón van el inicial, el efectivo y la gratificación. Mercado Pago y tarjetas no.
        self.assertEqual(self.turno.get_expected_cash(), Decimal('1000') + Decimal('110000') + Decimal('100000'))
        self.assertEqual(self.desglose()['total'], 560000)
        self.assertEqual(Decimal(str(self.desglose()['total'])), self.turno.get_total_collected())
        # Una sola vez cada uno: las facturadas no generan además un movimiento.
        self.assertEqual(self.turno.cash_movements.count(), 2)


class NotasDeCreditoTest(Base):
    def venta_y_nc(self, **nc):
        t = self.ticket('MERCADOPAGO', '10000')
        Factura.objects.create(pv=5, number=1, total=Decimal('10000'), imp_neto=Decimal('10000'), cashier=self.user,
                               items=[], ticket=t, station_id='AUTOCOBRO', cbte_tipo=6)
        Factura.objects.create(pv=5, number=2, total=Decimal('10000'), imp_neto=Decimal('10000'), cashier=self.user,
                               items=[], ticket=t, cbte_tipo=8, **nc)

    def test_correccion_del_autocobro_no_baja_el_ingreso(self):
        self.venta_y_nc(station_id='AUTOCOBRO', shift=None)
        self.assertEqual(self.desglose()['total'], 10000)
        self.assertEqual(self.turno.get_total_collected(), Decimal('10000'))

    def test_devolucion_real_de_caja_si_lo_baja(self):
        self.venta_y_nc(station_id='CAJA_01', shift=self.turno)
        self.assertEqual(self.desglose()['total'], 0)
        self.assertEqual(self.turno.get_total_collected(), Decimal('0'))
