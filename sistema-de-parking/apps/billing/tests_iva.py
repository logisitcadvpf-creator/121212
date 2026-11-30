"""
IVA de las facturas: autocobro y caja tienen que declarar lo mismo ante ARCA.

Regresión: el autocobro mandaba todo el importe como neto, con IVA $0 y alícuota 0%.
ARCA lo aceptaba y daba CAE, así que el error no se veía. Estas pruebas miran el XML
real que sale hacia ARCA; lo único simulado es la respuesta del servicio.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.timezone import now
from lxml import etree

from apps.billing.afip_service import AFIPRequestError, AFIPService
from apps.billing.iva import desglosar_iva_21
from apps.billing.escpos_invoice import generate_invoice_escpos
from apps.billing.models import Factura
from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.models import Tariff, Ticket, VehicleType

NS = '{http://ar.gov.afip.dif.FEV1/}'
ALICUOTAS = {'3': Decimal('0'), '5': Decimal('0.21')}

# Importes reales que salieron mal en el autocobro (octubre y noviembre de 2026).
IMPORTES_REALES = [
    '1', '8500', '9208.33', '10624.99', '11333.32', '12749.98', '13458.31', '14166.64',
    '14874.97', '15583.30', '16999.96', '19124.95', '20541.61', '22666.60', '24791.59',
    '28000', '38000',
]


def leer_detalle(xml):
    root = etree.fromstring(xml)
    det = root.find(f'.//{NS}FECAEDetRequest')
    datos = {e.tag.replace(NS, ''): e.text for e in det if e.text and e.text.strip()}
    alicuotas = [
        {e.tag.replace(NS, ''): e.text for e in alic}
        for alic in det.findall(f'{NS}Iva/{NS}AlicIva')
    ]
    return datos, alicuotas


def reglas_arca(xml):
    """Controles de importes que hace ARCA sobre el comprobante."""
    datos, alicuotas = leer_detalle(xml)
    d = lambda campo: Decimal(datos.get(campo, '0'))
    assert d('ImpTotal') == d('ImpTotConc') + d('ImpNeto') + d('ImpOpEx') + d('ImpTrib') + d('ImpIVA'), datos
    assert sum((Decimal(a['BaseImp']) for a in alicuotas), Decimal('0')) == d('ImpNeto'), datos
    assert sum((Decimal(a['Importe']) for a in alicuotas), Decimal('0')) == d('ImpIVA'), datos
    for a in alicuotas:
        esperado = Decimal(a['BaseImp']) * ALICUOTAS[a['Id']]
        assert abs(esperado - Decimal(a['Importe'])) <= Decimal('0.01'), a


@override_settings(AFIP_MOCK=False, AFIP_CUIT='20000000001', AUTO_PRINT_TICKETS=False, MP_ACCESS_TOKEN=None)
class IvaBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_IVA', label='Auto')
        Tariff.objects.create(vehicle_type=cls.vt, first_hour_rate=Decimal('8500'),
                              fraction_5min_rate=Decimal('708.33'), daily_rate=Decimal('38000'))
        cls.user = User.objects.create_superuser('admin_iva', password='x')

    def setUp(self):
        self.enviados = []
        self.ultimo = 100

        def wsfe(servicio, xml, action=''):
            self.enviados.append(xml)
            reglas_arca(xml)
            self.ultimo += 1
            return etree.fromstring(
                f'<r xmlns="http://ar.gov.afip.dif.FEV1/"><Resultado>A</Resultado>'
                f'<CAE>86440000000{self.ultimo}</CAE><CAEFchVto>20261113</CAEFchVto></r>'
            )

        for p in (
            patch.object(AFIPService, '_call_wsfe', wsfe),
            patch.object(AFIPService, '_get_token_sign', return_value=('t', 's')),
            patch.object(AFIPService, 'get_last_cbte', side_effect=lambda *a: self.ultimo),
        ):
            p.start()
            self.addCleanup(p.stop)

    def ticket(self, total='8500'):
        return Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt, status='CLOSED',
                                     entry_time=now() - timedelta(hours=1), exit_time=now(),
                                     total_amount=Decimal(total))

    def caja(self, total='8500', **extra):
        """Lo mismo que manda la pantalla de caja (finish.js): neto = total e IVA 0."""
        self.client.force_login(self.user)
        body = {
            'cbte_tipo': 6, 'doc_tipo': 99, 'doc_nro': '0',
            'items': [{'description': 'HORAS', 'amount': total}],
            'total': total, 'imp_neto': total, 'imp_iva': '0.00',
            'payment_method': 'EFECTIVO', 'skip_print': True,
        }
        body.update(extra)
        r = self.client.post(reverse('billing.list_create'), body, content_type='application/json')
        self.assertLess(r.status_code, 300, r.content)
        return Factura.objects.order_by('-id').first()


class DesgloseTest(TestCase):
    def test_suma_siempre_el_total(self):
        for centavos in range(1, 6000000, 37):
            total = Decimal(centavos) / 100
            neto, iva = desglosar_iva_21(total)
            self.assertEqual(neto + iva, total)
            self.assertLessEqual(abs(neto * Decimal('0.21') - iva), Decimal('0.01'))

    def test_casos_conocidos(self):
        self.assertEqual(desglosar_iva_21('8500'), (Decimal('7024.79'), Decimal('1475.21')))
        self.assertEqual(desglosar_iva_21('1'), (Decimal('0.83'), Decimal('0.17')))


class AutocobroTest(IvaBase):
    def test_declara_iva_21_ante_arca(self):
        f = payments.emit_invoice(self.ticket('8500'), None)
        self.assertEqual((f.total, f.imp_neto, f.imp_iva, f.imp_op_ex),
                         (Decimal('8500'), Decimal('7024.79'), Decimal('1475.21'), Decimal('0')))
        datos, alicuotas = leer_detalle(self.enviados[-1])
        self.assertEqual(datos['ImpTotal'], '8500.00')
        self.assertEqual(datos['ImpNeto'], '7024.79')
        self.assertEqual(datos['ImpIVA'], '1475.21')
        self.assertEqual(alicuotas, [{'Id': '5', 'BaseImp': '7024.79', 'Importe': '1475.21'}])
        self.assertEqual(f.station_id, 'AUTOCOBRO')
        self.assertTrue(f.cae)

    def test_todos_los_importes_que_salieron_mal(self):
        for total in IMPORTES_REALES:
            with self.subTest(total=total):
                f = payments.emit_invoice(self.ticket(total), None)
                self.assertTrue(f.cae, f.afip_error)  # reglas_arca() corre en cada envío
                self.assertGreater(f.imp_iva, 0)
                self.assertEqual(f.imp_neto + f.imp_iva, Decimal(total))

    def test_sale_igual_que_caja_para_el_mismo_importe(self):
        for total in IMPORTES_REALES:
            with self.subTest(total=total):
                payments.emit_invoice(self.ticket(total), None)
                autocobro, alic_autocobro = leer_detalle(self.enviados[-1])
                self.caja(total)
                caja, alic_caja = leer_detalle(self.enviados[-1])
                for campo in ('CbteDesde', 'CbteHasta'):
                    autocobro.pop(campo)
                    caja.pop(campo)
                self.assertEqual(autocobro, caja)
                self.assertEqual(alic_autocobro, alic_caja)

    def test_pago_completo_factura_con_iva(self):
        t = Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt,
                                  entry_time=now() - timedelta(minutes=30))
        with patch.object(payments, '_match_qr', return_value=(None, False)), \
                patch.object(payments, 'forget_ticket'), \
                patch.object(payments, '_current_shift', return_value=None):
            result = payments.finalize_payment(t.id, {'id': '1', 'transaction_amount': 8500})
        self.assertTrue(result['ok'], result)
        f = result['factura']
        self.assertEqual(f.imp_neto + f.imp_iva, f.total)
        self.assertGreater(f.imp_iva, 0)

    def test_si_arca_falla_queda_pendiente_con_el_iva_bien(self):
        t = self.ticket('8500')
        with patch.object(AFIPService, '_call_wsfe', side_effect=AFIPRequestError('caído')):
            f = payments.emit_invoice(t, None)
        self.assertEqual(f.cae, '')
        self.assertEqual(f.number, 0)
        self.assertEqual((f.imp_neto, f.imp_iva), (Decimal('7024.79'), Decimal('1475.21')))

    def test_sin_importe_no_factura(self):
        self.assertIsNone(payments.emit_invoice(self.ticket('0'), None))
        self.assertEqual(self.enviados, [])

    def test_se_puede_imprimir_y_el_total_no_cambia(self):
        f = payments.emit_invoice(self.ticket('12749.98'), None)
        impreso = generate_invoice_escpos(f)
        self.assertIn(b'12.749,98', impreso)
        self.assertEqual(f.total, Decimal('12749.98'))

    def test_nota_de_credito_copia_el_iva(self):
        f = payments.emit_invoice(self.ticket('8500'), None)
        self.client.force_login(self.user)
        r = self.client.post(reverse('billing.nota_credito', args=[f.pk]), {}, content_type='application/json')
        self.assertLess(r.status_code, 300, r.content)
        nc = f.notas_credito.get()
        self.assertEqual((nc.imp_neto, nc.imp_iva), (f.imp_neto, f.imp_iva))
        datos, _ = leer_detalle(self.enviados[-1])
        self.assertEqual(datos['ImpIVA'], '1475.21')


class FacturasViejasTest(IvaBase):
    def test_nota_de_credito_de_una_factura_vieja_la_cancela_tal_cual(self):
        """Las ya emitidas al 0%: si el contador las anula, la NC tiene que coincidir."""
        vieja = Factura.objects.create(
            cbte_tipo=6, pv=5, number=10812, doc_tipo=99, doc_nro='0', items=[],
            total=Decimal('8500'), imp_neto=Decimal('8500'), imp_iva=Decimal('0'),
            cae='86440310135290', cashier=self.user, station_id='AUTOCOBRO',
        )
        self.client.force_login(self.user)
        r = self.client.post(reverse('billing.nota_credito', args=[vieja.pk]), {}, content_type='application/json')
        self.assertLess(r.status_code, 300, r.content)
        datos, alicuotas = leer_detalle(self.enviados[-1])
        self.assertEqual(datos['ImpNeto'], '8500.00')
        self.assertEqual(datos['ImpIVA'], '0.00')
        self.assertEqual(alicuotas[0]['Id'], '3')


class CajaSigueIgualTest(IvaBase):
    def test_factura_b(self):
        f = self.caja('8500')
        self.assertEqual((f.imp_neto, f.imp_iva), (Decimal('7024.79'), Decimal('1475.21')))

    def test_factura_b_exenta(self):
        f = self.caja('10000', iva_exento=True)
        self.assertEqual((f.imp_neto, f.imp_iva, f.imp_op_ex), (Decimal('0'), Decimal('0'), Decimal('10000')))
        datos, alicuotas = leer_detalle(self.enviados[-1])
        self.assertEqual(datos['ImpOpEx'], '10000.00')
        self.assertEqual(alicuotas, [])

    def test_factura_a(self):
        f = self.caja('8500', cbte_tipo=1, doc_tipo=80, doc_nro='30712345678')
        self.assertEqual((f.imp_neto, f.imp_iva), (Decimal('7024.79'), Decimal('1475.21')))
