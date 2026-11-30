"""Impresión del autocobro: ticket + factura al terminar el pago, en versión compacta."""
import base64
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils.timezone import now

from apps.ticket.escpos_printer import ESCPOSTicketGenerator
from apps.ticket.models import Ticket, VehicleType

URL = '/ticket/api/ticket/{}/self-checkout/paid-print/'


@override_settings(MP_ACCESS_TOKEN=None, PEDESTAL_ALLOWED_IPS=['*'])
class ImpresionDespuesDelPagoTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_P', label='Auto')

    def crear(self, status='CLOSED', minutos=1):
        t = Ticket.objects.create(license_plate='ZZ371ZZ', vehicle_type=self.vt, status=status)
        if status == 'CLOSED':
            Ticket.objects.filter(pk=t.pk).update(exit_time=now() - timedelta(minutes=minutos))
        return t

    def pedir(self, ticket, mp_id='123'):
        with patch('apps.ticket.helpers.self_checkout_payments.get_mp_payment_id', return_value=mp_id):
            return self.client.get(URL.format(ticket.id))

    def test_pagado_imprime_ticket_aunque_falte_la_factura(self):
        r = self.pedir(self.crear())
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(base64.b64decode(d['ticket_escpos_b64']))
        self.assertIn(b'PAGADO', base64.b64decode(d['ticket_escpos_b64']))
        self.assertIsNone(d['invoice_escpos_b64'])
        self.assertIn('caja', d['invoice_error'])

    def test_ticket_abierto_no(self):
        self.assertEqual(self.pedir(self.crear(status='OPEN')).status_code, 404)

    def test_cobrado_en_caja_no(self):
        self.assertEqual(self.pedir(self.crear(), mp_id=None).status_code, 403)

    def test_fuera_de_la_ventana_no(self):
        self.assertEqual(self.pedir(self.crear(minutos=20)).status_code, 403)


class TicketCompactoTest(TestCase):
    DATA = {
        'ticket_number': 'T2610260042', 'license_plate': 'AB123CD',
        'entry_time': now(), 'vehicle_type': 'Auto', 'qr_url': 'T2610260042',
    }

    def test_compacto_es_mas_corto(self):
        normal = ESCPOSTicketGenerator.generate_ticket_escpos(self.DATA, qr_pixel_size=320)
        compacto = ESCPOSTicketGenerator.generate_ticket_escpos(self.DATA, qr_pixel_size=320, compact=True)
        self.assertLess(len(compacto), len(normal) // 2)
        self.assertLess(compacto.count(b'\n'), normal.count(b'\n'))

    def test_pedestal_sin_cambios(self):
        # Sin compact la salida no lleva lo del autocobro (interlineado justo ni línea de pagado)
        normal = ESCPOSTicketGenerator.generate_ticket_escpos(dict(self.DATA, paid_text=''), qr_pixel_size=320)
        self.assertNotIn(ESCPOSTicketGenerator.LINE_SPACING_TIGHT, normal)
        self.assertIn(ESCPOSTicketGenerator.LINE_SPACING_COMFORTABLE, normal)


class CorteParcialTest(TestCase):
    def test_corte_total_pasa_a_parcial(self):
        from apps.ticket.self_checkout_views import _corte_parcial, PARTIAL_CUT
        G = ESCPOSTicketGenerator
        compacto = G.generate_ticket_escpos(TicketCompactoTest.DATA, qr_pixel_size=320, compact=True)
        parcial = _corte_parcial(compacto)
        self.assertTrue(parcial.endswith(PARTIAL_CUT))
        self.assertEqual(parcial[:-len(PARTIAL_CUT)], compacto[:-len(G.CUT)])
