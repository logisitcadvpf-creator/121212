"""Descuento pre-marcado en el ticket: el autocobro y la caja lo aplican (#10)."""
import json
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.utils.timezone import localdate, now
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.cashier.models import Shift, WorkDay
from apps.settings.models import UserProfile
from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.helpers.premarcado import premarcar_descuento, quitar_premarcado
from apps.ticket.helpers.pricing import calcular_precio, descuento_vigente, precio_con_descuento
from apps.ticket.models import Discount, Tariff, Ticket, VehicleType


def total_viejo(ticket, base_amount, adj, calc_time):
    """Copia textual del cálculo que tenía cerrar_ticket antes de #10 (referencia)."""
    percent = adj.percent if adj else None
    fixed_amount = adj.amount if adj else None
    adj_kind = adj.kind if adj else None
    if adj_kind == Discount.KIND_FIXED and fixed_amount is not None:
        total = fixed_amount
        stay_minutes = (calc_time - ticket.entry_time).total_seconds() / 60
        if stay_minutes > 24 * 60:
            tariff = Tariff.objects.filter(vehicle_type=ticket.vehicle_type).first()
            if tariff:
                total = fixed_amount + tariff.charge_for_stay(stay_minutes - 24 * 60)
        total = total.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        percent = None
    elif percent:
        factor = (Decimal("100") - percent) / Decimal("100")
        total = (base_amount * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    else:
        total = base_amount
    return total, (percent if percent else None)


class FakeRedis:
    """Lo mínimo de Redis que usa el autocobro (listas y sets en memoria)."""
    def __init__(self):
        self.lists, self.sets, self.strings = {}, {}, {}

    def pipeline(self):
        return self

    def execute(self):
        return []

    def rpush(self, k, v):
        self.lists.setdefault(k, []).append(v.encode() if isinstance(v, str) else v)

    def expire(self, *a):
        pass

    def sadd(self, k, v):
        self.sets.setdefault(k, set()).add(v)

    def srem(self, k, v):
        self.sets.get(k, set()).discard(v)

    def smembers(self, k):
        return set(self.sets.get(k, set()))

    def lrange(self, k, a, b):
        return list(self.lists.get(k, []))

    def exists(self, k):
        return 1 if self.lists.get(k) else 0

    def delete(self, k):
        self.lists.pop(k, None)
        self.strings.pop(k, None)

    def set(self, k, v, ex=None):
        self.strings[k] = v.encode() if isinstance(v, str) else v
        return True

    def get(self, k):
        return self.strings.get(k)


def _sin_red(*a, **kw):
    raise AssertionError('Un test intentó llamar a Mercado Pago de verdad')


@override_settings(MP_ACCESS_TOKEN=None, SELF_CHECKOUT_MOCK=True, AFIP_MOCK=True, PEDESTAL_ALLOWED_IPS=['*'])
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_D', label='Auto')
        cls.tarifa = Tariff.objects.create(
            vehicle_type=cls.vt, first_hour_rate=Decimal('1000'), fraction_5min_rate=Decimal('85'),
            daily_rate=Decimal('15000'), half_day_enabled=True, half_day_rate=Decimal('9000'),
            half_day_from_minutes=200, full_day_from_minutes=720)
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.cajero = User.objects.create_user('cajero', password='x')
        dia = WorkDay.objects.create(date=localdate(), opened_by=cls.cajero)
        cls.turno = Shift.objects.create(cashier=cls.cajero, workday=dia, shift_type='FULL')
        cls.pct = Discount.objects.create(label='CONVENIO', kind=Discount.KIND_PERCENT, percent=Decimal('33.33'))
        cls.pct10 = Discount.objects.create(label='ALAS', kind=Discount.KIND_PERCENT, percent=Decimal('10'))
        cls.fijo = Discount.objects.create(label='EVENTO', kind=Discount.KIND_FIXED, amount=Decimal('13000'))
        cls.total100 = Discount.objects.create(label='GRATIS', kind=Discount.KIND_PERCENT, percent=Decimal('100'))

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.redis = FakeRedis()
        for p in (patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=self.redis),
                  patch('apps.ticket.helpers.self_checkout_payments.requests.post', side_effect=_sin_red),
                  patch('apps.ticket.helpers.self_checkout_payments.requests.get', side_effect=_sin_red)):
            p.start()
            self.addCleanup(p.stop)

    def abierto(self, minutos=150, patente='AB123CD'):
        return Ticket.objects.create(license_plate=patente, vehicle_type=self.vt,
                                     entry_time=now() - timedelta(minutes=minutos))

    def premarcado(self, discount, minutos=150, patente='AB123CD'):
        t = self.abierto(minutos, patente)
        res = premarcar_descuento(t, discount, self.admin)
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        return t

    def buscar(self, valor):
        return self.client.get('/ticket/api/self-checkout/search/', {'license_plate': valor}).json()

    def preferencia(self, ticket):
        return self.client.get(f'/ticket/api/ticket/{ticket.id}/mp-preference/')

    def caja(self):
        # El admin con su turno abierto (cerrar en caja exige turno).
        Shift.objects.get_or_create(cashier=self.admin, workday=self.turno.workday, shift_type='FULL')
        c = APIClient()
        c.force_authenticate(self.admin)
        return c


class PrecioConDescuentoTest(Base):
    """El cálculo que salió de cerrar_ticket da exactamente lo mismo que antes."""
    ESTADIAS = [3, 30, 61, 95, 199, 200, 400, 719, 720, 1439, 1440, 1441, 1500, 2000, 2885, 4400]

    def test_equivalente_al_calculo_viejo(self):
        for minutos in self.ESTADIAS:
            t = self.abierto(minutos)
            momento = now()
            base = t.calculate_total(checkout_time=momento)
            for adj in (None, self.pct, self.pct10, self.fijo, self.total100):
                with self.subTest(minutos=minutos, ajuste=adj and adj.label):
                    viejo, _ = total_viejo(t, base, adj, momento)
                    if minutos < 5:
                        # #21: con menos de 5 minutos es gratis con cualquier descuento
                        # (antes la tarifa fija cobraba el fijo; los % ya daban 0).
                        viejo = Decimal('0')
                    self.assertEqual(precio_con_descuento(t, adj, momento), viejo)

    def test_cerrar_ticket_da_lo_mismo_que_antes(self):
        for minutos in (30, 400, 1500, 2885):
            for adj in (self.pct, self.fijo, None):
                with self.subTest(minutos=minutos, ajuste=adj and adj.label):
                    t = self.abierto(minutos)
                    momento = now()
                    base = t.calculate_total(checkout_time=momento)
                    esperado, pct_esperado = total_viejo(t, base, adj, momento)
                    res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero,
                                                      checkout_time=momento, adjustment_id=adj.id if adj else None)
                    self.assertTrue(res['success'], res)
                    t.refresh_from_db()
                    self.assertEqual(t.total_amount, esperado)
                    self.assertEqual(t.discount_id, adj.id if adj else None)
                    self.assertEqual(t.discount_percent, pct_esperado)

    def test_cerrar_ticket_con_monto_redondeado_y_ajuste_puntual(self):
        # amount_override (base redondeada por el cajero) y ajuste tipeado sin preset.
        t = self.abierto(95)
        momento = now()
        base = t.calculate_total(checkout_time=momento)
        override = base + Decimal('15')
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero, checkout_time=momento,
                                          amount_override=override, adjustment_kind='PERCENT', adjustment_value='15')
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, (override * Decimal('0.85')).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        self.assertEqual(t.discount_percent, Decimal('15'))
        self.assertIsNone(t.discount)

    def test_cerrar_sin_ajuste_ignora_el_premarcado(self):
        t = self.premarcado(self.pct)
        momento = now()
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero, checkout_time=momento)
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, t.calculate_total(checkout_time=momento))
        self.assertIsNone(t.discount)

    def test_cerrar_con_descuento_inactivo_falla_salvo_permitido(self):
        inactivo = Discount.objects.create(label='VIEJO', kind=Discount.KIND_PERCENT, percent=Decimal('20'), is_active=False)
        t = self.abierto(95)
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero, adjustment_id=inactivo.id)
        self.assertFalse(res['success'])
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero, adjustment_id=inactivo.id,
                                          permitir_ajuste_inactivo=True)
        self.assertTrue(res['success'], res)


class PremarcarTest(Base):
    def test_premarca_y_deja_auditoria(self):
        t = self.premarcado(self.pct)
        self.assertEqual(t.premarked_discount, self.pct)
        self.assertEqual(t.premarked_by, self.admin)
        self.assertIsNotNone(t.premarked_at)
        log = AuditLog.objects.filter(content_type=ContentType.objects.get_for_model(Ticket), object_id=t.pk).first()
        self.assertIn('CONVENIO', log.reason)

    def test_quitar(self):
        t = self.premarcado(self.pct)
        self.assertTrue(quitar_premarcado(t, self.admin)['success'])
        t.refresh_from_db()
        self.assertIsNone(t.premarked_discount)
        self.assertEqual(AuditLog.objects.filter(object_id=t.pk,
                                                 content_type=ContentType.objects.get_for_model(Ticket)).count(), 2)

    def test_anulado_o_cerrado_no_se_premarca(self):
        t = self.abierto()
        self.assertTrue(ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')['success'])
        res = premarcar_descuento(t, self.pct, self.admin)
        self.assertFalse(res['success'])
        self.assertIn('anulado', res['message'])
        t2 = self.abierto(patente='ZZ999ZZ')
        ActionsTicket.cerrar_ticket(t2.id, payment_method='CASH', user=self.cajero)
        self.assertFalse(premarcar_descuento(t2, self.pct, self.admin)['success'])

    def test_anulado_premarcado_no_se_cobra(self):
        t = self.premarcado(self.pct)
        self.assertTrue(ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')['success'])
        self.assertEqual(self.preferencia(t).status_code, 400)
        res = payments.finalize_payment(t.id, {'id': 'X', 'transaction_amount': 99999})
        self.assertFalse(res['ok'])
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')

    def test_descuento_inactivo_no_se_premarca_ni_se_aplica(self):
        inactivo = Discount.objects.create(label='VIEJO', kind=Discount.KIND_PERCENT, percent=Decimal('20'), is_active=False)
        self.assertFalse(premarcar_descuento(self.abierto(), inactivo, self.admin)['success'])
        t = self.premarcado(self.pct10)
        Discount.objects.filter(pk=self.pct10.pk).update(is_active=False)
        t.refresh_from_db()
        self.assertIsNone(descuento_vigente(t))

    def test_rol_convenio(self):
        u = User.objects.create_user('convenio1', password='x')
        UserProfile.objects.filter(user=u).update(role='CONVENIO', convenio_discount=self.pct)
        u.profile.refresh_from_db()
        self.assertTrue(u.profile.is_convenio())
        self.assertEqual(u.profile.convenio_discount, self.pct)


class AutocobroTest(Base):
    def test_busqueda_y_preferencia_con_descuento(self):
        t = self.premarcado(self.pct)
        d = self.buscar(t.ticket_number)['ticket']
        precio = calcular_precio(t, self.pct)
        self.assertEqual(Decimal(str(d['total_amount'])), precio['total'])
        self.assertEqual(Decimal(str(d['base_amount'])), precio['base'])
        self.assertLess(precio['total'], precio['base'])
        self.assertEqual(d['discount']['label'], 'CONVENIO')

        r = self.preferencia(t).json()
        self.assertTrue(r['success'])
        self.assertEqual(Decimal(str(r['amount'])), precio['total'])
        qr = payments.get_qrs(t.id)[0]
        self.assertEqual(qr['discount_id'], self.pct.id)
        self.assertEqual(qr['amount'], precio['total'])

    def test_sin_premarcado_igual_que_antes(self):
        t = self.abierto()
        d = self.buscar(t.ticket_number)['ticket']
        self.assertEqual(Decimal(str(d['total_amount'])), t.calculate_total())
        self.assertIsNone(d['discount'])
        self.preferencia(t)
        self.assertIsNone(payments.get_qrs(t.id)[0]['discount_id'])

    def test_preferencia_igual_al_cierre_y_a_la_factura(self):
        from apps.billing.models import Factura
        for adj in (self.pct, self.fijo):
            with self.subTest(ajuste=adj.label):
                t = self.premarcado(adj, minutos=1500, patente=f'PP{adj.id:03d}AA')
                monto = Decimal(str(self.preferencia(t).json()['amount']))
                r = self.client.get(f'/ticket/api/ticket/{t.id}/mock-pay/')
                self.assertEqual(r.status_code, 200)
                t.refresh_from_db()
                self.assertEqual(t.status, 'CLOSED')
                self.assertEqual(t.total_amount, monto)
                self.assertEqual(t.discount, adj)
                self.assertEqual(t.payment_method, 'MERCADOPAGO')
                self.assertEqual(Factura.objects.get(ticket=t).total, monto)

    def test_finalize_payment_cierra_con_descuento(self):
        t = self.premarcado(self.pct)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        res = payments.finalize_payment(t.id, {'id': 'MP1', 'transaction_amount': float(monto)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(t.discount, self.pct)
        self.assertEqual(t.discount_percent, Decimal('33.33'))

    def test_qr_sin_descuento_y_despues_premarcado(self):
        # El QR viejo (sin descuento) se cobra por su monto, sin descuento.
        t = self.abierto()
        monto_full = Decimal(str(self.preferencia(t).json()['amount']))
        premarcar_descuento(t, self.pct, self.admin)
        res = payments.finalize_payment(t.id, {'id': 'MP2', 'transaction_amount': float(monto_full)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto_full)
        self.assertIsNone(t.discount)

    def test_dos_qr_paga_el_de_descuento(self):
        t = self.abierto()
        monto_full = Decimal(str(self.preferencia(t).json()['amount']))
        premarcar_descuento(t, self.pct, self.admin)
        monto_desc = Decimal(str(self.preferencia(t).json()['amount']))
        self.assertLess(monto_desc, monto_full)
        res = payments.finalize_payment(t.id, {'id': 'MP3', 'transaction_amount': float(monto_desc)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto_desc)
        self.assertEqual(t.discount, self.pct)

    def test_qr_con_descuento_y_despues_se_quita(self):
        t = self.premarcado(self.pct)
        monto_desc = Decimal(str(self.preferencia(t).json()['amount']))
        quitar_premarcado(t, self.admin)
        Discount.objects.filter(pk=self.pct.pk).update(is_active=False)  # y además lo desactivan
        res = payments.finalize_payment(t.id, {'id': 'MP4', 'transaction_amount': float(monto_desc)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto_desc)
        self.assertEqual(t.discount_id, self.pct.id)

    def test_qr_registrado_antes_de_la_actualizacion(self):
        # Registro de QR sin 'discount_id' (versión anterior): se cierra sin descuento.
        t = self.premarcado(self.pct)
        creado = now()
        monto = t.calculate_total(checkout_time=creado)
        self.redis.rpush(payments._qr_key(t.id), json.dumps({
            'amount': str(monto), 'created_at': creado.isoformat(), 'preference_id': 'P'}))
        res = payments.finalize_payment(t.id, {'id': 'MP5', 'transaction_amount': float(monto)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto)
        self.assertIsNone(t.discount)

    def cobrar(self, t, mp_id, monto=None):
        """Paga el QR emitido (o `monto`) y devuelve el ticket y su factura."""
        from apps.billing.models import Factura
        if monto is None:
            monto = payments.get_qrs(t.id)[-1]['amount']
        res = payments.finalize_payment(t.id, {'id': mp_id, 'transaction_amount': float(monto)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        return t, Factura.objects.get(ticket=t)

    def test_descuento_editado_entre_qr_y_pago(self):
        t = self.premarcado(self.pct)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        Discount.objects.filter(pk=self.pct.pk).update(percent=Decimal('50'))
        with self.assertLogs('apps', level='WARNING') as logs:
            t, factura = self.cobrar(t, 'MP20')
        self.assertTrue(any('Se cierra por lo pagado' in m for m in logs.output))
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(factura.total, monto)
        self.assertEqual(t.discount_id, self.pct.id)
        self.assertEqual(t.discount_percent, Decimal('33.33'))  # el porcentaje que se cobró

    def test_tarifa_editada_entre_qr_y_pago(self):
        t = self.premarcado(self.pct)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        Tariff.objects.filter(pk=self.tarifa.pk).update(first_hour_rate=Decimal('5000'))
        with self.assertLogs('apps', level='WARNING'):
            t, factura = self.cobrar(t, 'MP21')
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(factura.total, monto)
        self.assertEqual(t.discount, self.pct)

    def test_descuento_borrado_entre_qr_y_pago(self):
        borrable = Discount.objects.create(label='BORRAR', kind=Discount.KIND_PERCENT, percent=Decimal('25'))
        t = self.premarcado(borrable)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        borrable.delete()
        with self.assertLogs('apps', level='WARNING') as logs:
            t, factura = self.cobrar(t, 'MP22')
        self.assertTrue(any('ya no existe' in m for m in logs.output))
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(factura.total, monto)
        self.assertIsNone(t.discount)

    def test_fijo_editado_entre_qr_y_pago(self):
        t = self.premarcado(self.fijo, minutos=1500)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        Discount.objects.filter(pk=self.fijo.pk).update(amount=Decimal('20000'))
        with self.assertLogs('apps', level='WARNING'):
            t, factura = self.cobrar(t, 'MP23')
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(factura.total, monto)
        self.assertEqual(t.discount, self.fijo)
        self.assertIsNone(t.discount_percent)

    def test_pago_por_encima_del_qr_cierra_por_lo_pagado(self):
        t = self.abierto()
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        t, factura = self.cobrar(t, 'MP24', monto + Decimal('0.40'))
        self.assertEqual(t.total_amount, monto + Decimal('0.40'))
        self.assertEqual(factura.total, t.total_amount)

    def test_cerrar_ticket_monto_cobrado_registra_el_descuento(self):
        t = self.abierto(95)
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='MERCADOPAGO', adjustment_id=self.pct.id,
                                          monto_cobrado=Decimal('777'))
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, Decimal('777'))
        self.assertEqual(t.discount, self.pct)
        self.assertEqual(t.discount_percent, Decimal('33.33'))

    def test_pago_menor_no_cierra(self):
        t = self.premarcado(self.pct)
        monto = Decimal(str(self.preferencia(t).json()['amount']))
        res = payments.finalize_payment(t.id, {'id': 'MP6', 'transaction_amount': float(monto - 10)})
        self.assertFalse(res['ok'])
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')

    def test_sin_registro_de_qr_redis_caido(self):
        # Pagó el monto con descuento: cierra con descuento.
        t = self.premarcado(self.pct)
        monto_desc = precio_con_descuento(t, self.pct)
        res = payments.finalize_payment(t.id, {'id': 'MP7', 'transaction_amount': float(monto_desc)})
        self.assertTrue(res['ok'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto_desc)
        self.assertEqual(t.discount, self.pct)
        # Pagó el monto completo: cierra sin descuento por el monto completo.
        t2 = self.premarcado(self.pct, patente='CD456EF')
        full = t2.calculate_total()
        res = payments.finalize_payment(t2.id, {'id': 'MP8', 'transaction_amount': float(full)})
        self.assertTrue(res['ok'], res)
        t2.refresh_from_db()
        self.assertEqual(t2.total_amount, full)
        self.assertIsNone(t2.discount)
        # Pagó algo que no es ninguno de los dos: no cierra.
        t3 = self.premarcado(self.pct, patente='GH789IJ')
        raro = precio_con_descuento(t3, self.pct) + 100
        self.assertFalse(payments.finalize_payment(t3.id, {'id': 'MP9', 'transaction_amount': float(raro)})['ok'])

    @override_settings(MP_ACCESS_TOKEN='TEST-token')
    def test_conciliacion_cierra_con_el_descuento_del_qr(self):
        t = self.premarcado(self.pct)
        creado = now()
        monto = precio_con_descuento(t, self.pct, creado)
        payments.register_qr(t.id, monto, creado, 'PREF', discount_id=self.pct.id)
        with patch.object(payments, 'find_approved_payments',
                          return_value=[{'id': 'MP10', 'transaction_amount': float(monto)}]):
            stats = payments.reconcile_pending_payments()
        self.assertEqual(stats['closed'], 1)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(t.discount, self.pct)

    def test_total_cero_va_a_la_caja(self):
        t = self.premarcado(self.total100)
        self.assertEqual(self.buscar(t.ticket_number)['ticket']['total_amount'], 0)
        r = self.preferencia(t)
        self.assertEqual(r.status_code, 400)
        self.assertIn('caja', r.json()['error'])
        self.assertEqual(payments.get_qrs(t.id), [])

    def test_pantalla_del_kiosco_version(self):
        html = self.client.get('/ticket/self-checkout/').content.decode()
        self.assertIn('autocobro-24', html)
        self.assertIn('display-discount-row', html)


class CajaTest(Base):
    def test_finish_preselecciona_el_premarcado(self):
        t = self.premarcado(self.pct)
        self.client.force_login(self.admin)
        r = self.client.get(f'/ticket/finish/{t.id}')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context['premarked_adjustment']['id'], self.pct.id)
        self.assertContains(r, 'id="premarked-adjustment"')
        self.assertContains(r, 'Descuento pre-marcado: CONVENIO')

    def test_finish_sin_premarcado(self):
        t = self.abierto()
        self.client.force_login(self.admin)
        r = self.client.get(f'/ticket/finish/{t.id}')
        self.assertIsNone(r.context['premarked_adjustment'])

    def test_cajero_quita_el_descuento(self):
        # La caja no manda ajuste (el cajero lo quitó): cierra sin descuento.
        t = self.premarcado(self.pct)
        r = self.caja().put(f'/api/ticket/{t.pk}/close/', {'payment_method': 'CASH', 'adjustment_id': None}, format='json')
        self.assertEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertIsNone(t.discount)
        self.assertEqual(t.premarked_discount, self.pct)  # queda registrado qué estaba pre-marcado

    def test_cajero_cambia_el_descuento(self):
        t = self.premarcado(self.pct)
        r = self.caja().put(f'/api/ticket/{t.pk}/close/', {'payment_method': 'CASH', 'adjustment_id': self.pct10.id},
                            format='json')
        self.assertEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.discount, self.pct10)

    def test_busqueda_de_caja_muestra_monto_con_descuento(self):
        t = self.premarcado(self.pct)
        self.client.force_login(self.admin)
        d = self.client.get('/ticket/api/search-by-plate/', {'license_plate': t.license_plate}).json()['ticket']
        self.assertEqual(Decimal(str(d['total_amount'])), precio_con_descuento(t, self.pct))
        self.assertEqual(d['premarked_discount'], 'CONVENIO')

    def test_ver_ticket_muestra_el_premarcado(self):
        t = self.premarcado(self.pct)
        self.client.force_login(self.admin)
        r = self.client.get(f'/ticket/view/{t.id}')
        self.assertContains(r, 'Descuento pre-marcado: CONVENIO')
