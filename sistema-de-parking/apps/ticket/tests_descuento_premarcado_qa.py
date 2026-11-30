"""Casos extra de QA para el descuento pre-marcado (#10): Redis caído de verdad,
tolerancia de ±0,50, dos QR, descuento desactivado con QR en curso, redondeos y
la caja (XSS en el json_script, descuento inactivo)."""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import patch

from django.utils.timezone import now

from apps.billing.models import Factura
from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.helpers.premarcado import premarcar_descuento
from apps.ticket.helpers.pricing import aplicar_ajuste, precio_con_descuento
from apps.ticket.models import Discount, Ticket
from apps.ticket.tests_descuento_premarcado import Base, total_viejo


class _RedisCaido:
    def __getattr__(self, name):
        def falla(*a, **kw):
            raise ConnectionError('Redis caído (test)')
        return falla


class RedondeoTest(Base):
    def test_redondeos_mitad_hacia_arriba_igual_que_antes(self):
        t = self.abierto(95)
        momento = now()
        casos = [Decimal(x) for x in ('1', '3', '5', '85', '1085', '1170', '999.50', '1000.49', '12345.67')]
        porcentajes = [Decimal(x) for x in ('0', '10', '12.5', '33.33', '50', '99.99', '100')]
        for base in casos:
            for pct in porcentajes:
                adj = Discount(label='X', kind=Discount.KIND_PERCENT, percent=pct)
                with self.subTest(base=base, pct=pct):
                    nuevo = aplicar_ajuste(t, base, adj.kind, adj.percent, adj.amount, momento)
                    self.assertEqual(nuevo, total_viejo(t, base, adj, momento))

    def test_fijo_sin_tarifa_mas_de_24h_cobra_solo_el_fijo(self):
        from apps.ticket.models import VehicleType
        vt = VehicleType.objects.create(code='SIN_TARIFA', label='Sin tarifa')
        t = Ticket.objects.create(license_plate='ST001AA', vehicle_type=vt, entry_time=now() - timedelta(minutes=2000))
        momento = now()
        self.assertEqual(aplicar_ajuste(t, Decimal('0'), self.fijo.kind, None, self.fijo.amount, momento),
                         total_viejo(t, Decimal('0'), self.fijo, momento))

    def test_amount_override_con_preset_porcentual(self):
        # La base redondeada por el cajero sigue siendo la base del descuento.
        t = self.abierto(95)
        momento = now()
        override = t.calculate_total(checkout_time=momento) + Decimal('15')
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero, checkout_time=momento,
                                          amount_override=override, adjustment_id=self.pct.id)
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, (override * (100 - self.pct.percent) / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))


class AutocobroQATest(Base):
    def cobrar(self, t, monto, mp_id):
        return payments.finalize_payment(t.id, {'id': mp_id, 'transaction_amount': float(monto)})

    def test_tolerancia_50_centavos_con_qr(self):
        t = self.premarcado(self.pct)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        self.assertFalse(self.cobrar(t, monto - Decimal('0.51'), 'MP-T1')['ok'])
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        res = self.cobrar(t, monto - Decimal('0.50'), 'MP-T2')
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto - Decimal('0.50'))
        self.assertEqual(Factura.objects.get(ticket=t).total, t.total_amount)
        self.assertEqual(t.discount, self.pct)

    def test_redis_caido_de_verdad(self):
        # register_qr y get_qrs fallan: la preferencia igual sale con descuento y
        # el pago se valida contra el monto actual con descuento (±0,50).
        t = self.premarcado(self.pct)
        with patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=_RedisCaido()):
            r = self.preferencia(t)
            self.assertEqual(r.status_code, 200)
            monto = Decimal(str(r.json()['amount']))
            self.assertEqual(monto, precio_con_descuento(t, self.pct))
            self.assertFalse(self.cobrar(t, monto - Decimal('0.51'), 'MP-R1')['ok'])
            self.assertFalse(self.cobrar(t, monto + Decimal('50'), 'MP-R2')['ok'])  # ni con ni sin descuento
            res = self.cobrar(t, monto - Decimal('0.50'), 'MP-R3')
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.total_amount, monto - Decimal('0.50'))
        self.assertEqual(t.discount, self.pct)
        self.assertEqual(Factura.objects.get(ticket=t).total, t.total_amount)

    def test_redis_caido_sin_premarcado_igual_que_antes(self):
        t = self.abierto()
        with patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=_RedisCaido()):
            full = t.calculate_total()
            self.assertFalse(self.cobrar(t, full - Decimal('1'), 'MP-R4')['ok'])
            res = self.cobrar(t, full, 'MP-R5')
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, full)
        self.assertIsNone(t.discount)

    def test_dos_qr_paga_el_completo(self):
        # QR sin descuento y después otro con descuento: si paga el completo, cierra
        # por el completo y sin descuento.
        t = self.abierto()
        full = Decimal(str(self.preferencia(t).json()['amount']))
        premarcar_descuento(t, self.pct, self.admin)
        desc = Decimal(str(self.preferencia(t).json()['amount']))
        self.assertLess(desc, full)
        res = self.cobrar(t, full, 'MP-D1')
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, full)
        self.assertIsNone(t.discount)
        self.assertIsNone(t.discount_percent)
        self.assertEqual(Factura.objects.get(ticket=t).total, full)

    def test_pago_entre_dos_qr_cierra_por_el_menor_cubierto(self):
        t = self.abierto()
        full = Decimal(str(self.preferencia(t).json()['amount']))
        premarcar_descuento(t, self.pct, self.admin)
        desc = Decimal(str(self.preferencia(t).json()['amount']))
        pagado = desc + Decimal('100')
        self.assertLess(pagado, full)
        res = self.cobrar(t, pagado, 'MP-D2')
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        # Se cierra con el descuento del QR que cubre, por lo pagado (= factura).
        self.assertEqual(t.discount, self.pct)
        self.assertEqual(t.total_amount, pagado)
        self.assertEqual(Factura.objects.get(ticket=t).total, pagado)

    def test_descuento_desactivado_con_qr_en_curso(self):
        t = self.premarcado(self.pct10)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        Discount.objects.filter(pk=self.pct10.pk).update(is_active=False)
        # La pantalla ya no lo ofrece...
        self.assertIsNone(self.buscar(t.ticket_number)['ticket']['discount'])
        # ...pero el QR ya emitido se cierra con el descuento con que se calculó.
        res = self.cobrar(t, monto, 'MP-X1')
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(t.discount_id, self.pct10.id)
        self.assertEqual(t.discount_percent, Decimal('10'))
        self.assertEqual(Factura.objects.get(ticket=t).total, monto)

    def test_mock_pay_sin_qr_registrado_usa_el_monto_con_descuento(self):
        t = self.premarcado(self.pct)
        esperado = precio_con_descuento(t, self.pct)
        r = self.client.get(f'/ticket/api/ticket/{t.id}/mock-pay/')
        self.assertEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.total_amount, esperado)
        self.assertEqual(t.discount, self.pct)

    def test_kiosco_anulado_premarcado_no_muestra_monto(self):
        t = self.premarcado(self.pct)
        ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')
        d = self.buscar(t.ticket_number)['ticket']
        self.assertTrue(d['voided'])
        self.assertNotIn('total_amount', d)
        self.assertEqual(self.client.get(f'/ticket/api/ticket/{t.id}/mock-pay/').status_code, 409)
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')
        self.assertFalse(Factura.objects.filter(ticket=t).exists())

    def test_total_cero_no_registra_qr_ni_factura(self):
        t = self.premarcado(self.total100)
        self.assertEqual(self.preferencia(t).status_code, 400)
        self.assertEqual(self.redis.sets.get(payments.PENDING_SET_KEY, set()), set())
        self.assertFalse(Factura.objects.filter(ticket=t).exists())


class CajaQATest(Base):
    def test_json_script_escapa_la_etiqueta(self):
        malo = Discount.objects.create(label='</script><script>alert(1)</script>', kind=Discount.KIND_PERCENT,
                                       percent=Decimal('5'))
        t = self.premarcado(malo)
        self.client.force_login(self.admin)
        html = self.client.get(f'/ticket/finish/{t.id}').content.decode()
        self.assertNotIn('<script>alert(1)</script>', html)
        self.assertIn('\\u003C/script\\u003E', html)  # json_script
        self.assertIn('&lt;/script&gt;', html)         # leyenda autoescapada

    def test_busqueda_de_caja_con_premarcado_inactivo_cobra_completo(self):
        t = self.premarcado(self.pct10)
        Discount.objects.filter(pk=self.pct10.pk).update(is_active=False)
        self.client.force_login(self.admin)
        d = self.client.get('/ticket/api/search-by-plate/', {'license_plate': t.license_plate}).json()['ticket']
        self.assertEqual(Decimal(str(d['total_amount'])), t.calculate_total())
        self.assertIsNone(d['premarked_discount'])
        r = self.client.get(f'/ticket/finish/{t.id}')
        self.assertIsNone(r.context['premarked_adjustment'])

    def test_caja_no_puede_usar_monto_cobrado_ni_ajuste_inactivo(self):
        # La API de la caja no expone los kwargs nuevos del autocobro.
        t = self.premarcado(self.pct)
        inactivo = Discount.objects.create(label='OFF', kind=Discount.KIND_PERCENT, percent=Decimal('90'), is_active=False)
        r = self.caja().put(f'/api/ticket/{t.pk}/close/', {'payment_method': 'CASH', 'adjustment_id': inactivo.id,
                                                          'monto_cobrado': '1', 'permitir_ajuste_inactivo': True},
                            format='json')
        self.assertNotEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
