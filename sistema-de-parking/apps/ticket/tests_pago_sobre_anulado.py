"""Pago de Mercado Pago aprobado sobre un ticket ANULADO o ya cobrado (#17).

El ticket no se toca ni se factura: queda un aviso (uno por pago de MP) que el
panel del cajero muestra en rojo hasta que alguien de staff lo resuelve con nota.
Nunca se llama a MP ni a ARCA de verdad.
"""
import json
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.utils.timezone import now

from apps.audit.models import AuditLog
from apps.billing.models import Factura
from apps.ticket.helpers import avisos_pago
from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.models import AvisoPagoMP, Tariff, Ticket, VehicleType
from apps.ticket.tests_descuento_premarcado import FakeRedis


def _sin_red(*a, **kw):
    raise AssertionError('Un test intentó llamar a Mercado Pago de verdad')


@override_settings(MP_ACCESS_TOKEN='TEST-TOKEN-FALSO', SELF_CHECKOUT_MOCK=False, AFIP_MOCK=True,
                   PEDESTAL_ALLOWED_IPS=['*'])
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_P', label='Auto')
        Tariff.objects.create(vehicle_type=cls.vt, first_hour_rate=Decimal('1000'),
                              fraction_5min_rate=Decimal('85'), daily_rate=Decimal('15000'))
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.staff = User.objects.create_user('jefe', password='x', is_staff=True)
        cls.cajero = User.objects.create_user('cajero', password='x')

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        self.redis = FakeRedis()
        self.emit = patch('apps.ticket.helpers.self_checkout_payments.emit_invoice', return_value=None)
        for p in (patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=self.redis),
                  patch('apps.ticket.helpers.self_checkout_payments.requests.post', side_effect=_sin_red),
                  patch('apps.ticket.helpers.self_checkout_payments.requests.get', side_effect=_sin_red)):
            p.start()
            self.addCleanup(p.stop)
        self.emit_mock = self.emit.start()
        self.addCleanup(self.emit.stop)

    # ── Ayudas ──
    def ticket_con_qr(self, monto=Decimal('2000'), minutos_qr=5):
        t = Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt,
                                  entry_time=now() - timedelta(minutes=90))
        payments.register_qr(t.id, monto, now() - timedelta(minutes=minutos_qr), preference_id='pref-1')
        return t

    def anular(self, t):
        Ticket.objects.filter(pk=t.pk).update(
            status='ANULADO', total_amount=Decimal('0'), exit_time=now(), voided_at=now(),
            voided_by=self.cajero, void_reason='OTRO', payment_method=None)
        t.refresh_from_db()
        return t

    def cerrar_en_caja(self, t):
        Ticket.objects.filter(pk=t.pk).update(
            status='CLOSED', total_amount=Decimal('2000'), exit_time=now(), payment_method='CASH')
        t.refresh_from_db()
        return t

    def pago(self, pid='123456789', monto=2000):
        return {'id': pid, 'transaction_amount': monto, 'status': 'approved'}

    def conciliar(self, pago):
        with patch('apps.ticket.helpers.self_checkout_payments.find_approved_payments',
                   return_value=[pago] if pago else []) as fap:
            stats = payments.reconcile_pending_payments()
        return stats, fap

    def panel(self, user):
        self.client.force_login(user)
        return self.client.get('/ticket/api/panel/').json()


class PagoSobreAnuladoTests(Base):
    def test_aviso_una_sola_vez_con_reintentos_y_ticket_sigue_anulado(self):
        t = self.anular(self.ticket_con_qr())
        stats, fap = self.conciliar(self.pago())
        self.assertEqual(fap.call_count, 1)
        self.assertEqual(stats['avisos'], 1)
        self.assertEqual(stats['errors'], 0)

        # Reintentos: la conciliación ya no lo consulta (salió de pendientes)...
        stats2, fap2 = self.conciliar(self.pago())
        self.assertEqual(fap2.call_count, 0)
        self.assertEqual(stats2['avisos'], 0)
        # ...y aunque el kiosco o alguien vuelva a llamar a finalize, no hay otro aviso.
        for _ in range(3):
            res = payments.finalize_payment(t.id, self.pago())
            self.assertFalse(res['ok'])
            self.assertEqual(res['reason'], 'ticket_anulado')

        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual(aviso.payment_id, '123456789')
        self.assertEqual(aviso.monto, Decimal('2000'))
        self.assertEqual(aviso.motivo, 'ANULADO')
        self.assertEqual(aviso.estado, 'PENDIENTE')
        self.assertEqual(aviso.ticket_id, t.id)
        self.assertEqual(aviso.ticket_number, t.ticket_number)

        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')
        self.assertEqual(t.total_amount, Decimal('0'))
        self.assertIsNone(t.payment_method)
        self.assertFalse(Factura.objects.filter(ticket=t).exists())
        self.emit_mock.assert_not_called()

        logs = AuditLog.objects.filter(content_type=ContentType.objects.get_for_model(Ticket),
                                       object_id=t.pk, reason=avisos_pago.AUDIT_REASON_AVISO)
        self.assertEqual(logs.count(), 1)
        self.assertEqual(logs.get().changes['mp_payment_id']['new'], '123456789')
        # No queda como "cobrado por el autocobro".
        self.assertIsNone(payments.get_mp_payment_id(t))

    def test_registrar_aviso_es_idempotente(self):
        t = self.anular(self.ticket_con_qr())
        a1, c1 = avisos_pago.registrar_aviso(t, '999', Decimal('10'))
        a2, c2 = avisos_pago.registrar_aviso(t, '999', Decimal('10'))
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(a1.pk, a2.pk)
        self.assertEqual(AuditLog.objects.filter(reason=avisos_pago.AUDIT_REASON_AVISO).count(), 1)

    def test_anulado_sin_pago_sigue_en_conciliacion_hasta_vencer(self):
        """Un pago "en proceso" puede aprobarse tarde: se sigue consultando."""
        t = self.anular(self.ticket_con_qr())
        stats, fap = self.conciliar(None)
        self.assertEqual(fap.call_count, 1)
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertIn(t.id, payments.pending_ticket_ids())

    def test_ticket_cerrado_en_caja_y_pagado_en_mp_genera_aviso(self):
        t = self.cerrar_en_caja(self.ticket_con_qr())
        stats, fap = self.conciliar(self.pago('555'))
        self.assertEqual(fap.call_count, 1)
        self.assertEqual(stats['avisos'], 1)
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual(aviso.motivo, 'YA_COBRADO')
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.payment_method, 'CASH')
        self.emit_mock.assert_not_called()
        # Para el kiosco no cambia nada: el ticket ya estaba cobrado.
        res = payments.finalize_payment(t.id, self.pago('555'))
        self.assertTrue(res['ok'])
        self.assertFalse(res['closed_now'])
        self.assertEqual(AvisoPagoMP.objects.count(), 1)

    def test_cierre_normal_del_autocobro_no_genera_aviso(self):
        t = self.ticket_con_qr()
        with patch.object(payments, '_current_shift', return_value=None):
            res = payments.finalize_payment(t.id, self.pago('777', 2000))
            self.assertTrue(res['ok'])
            self.assertTrue(res['closed_now'])
            # Reintento con el mismo pago (kiosco + conciliación): sin aviso.
            res2 = payments.finalize_payment(t.id, self.pago('777', 2000))
        self.assertTrue(res2['ok'])
        self.assertFalse(res2['closed_now'])
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertEqual(self.emit_mock.call_count, 1)

    def test_cerrado_por_el_autocobro_sale_de_pendientes_sin_consultar_mp(self):
        # #24: hasta que vence el QR (+ margen) se sigue mirando por un segundo pago;
        # el mismo pago no da aviso. Después sale de pendientes sin consultar a MP.
        t = self.ticket_con_qr()
        with patch.object(payments, '_current_shift', return_value=None):
            payments.finalize_payment(t.id, self.pago('888', 2000))
        stats, fap = self.conciliar(self.pago('888', 2000))
        self.assertEqual(fap.call_count, 1)
        self.assertEqual((stats['avisos'], stats['errors']), (0, 0))
        self.assertIn(t.id, payments.pending_ticket_ids())
        despues = now() + timedelta(minutes=payments.QR_VALID_MINUTES) + payments.MARGEN_PAGO_TARDIO
        with patch('apps.ticket.helpers.self_checkout_payments.now', return_value=despues):
            stats, fap = self.conciliar(self.pago('888', 2000))
        self.assertEqual(fap.call_count, 0)
        self.assertNotIn(t.id, payments.pending_ticket_ids())
        self.assertEqual(AvisoPagoMP.objects.count(), 0)


class PanelAvisosTests(Base):
    def setUp(self):
        super().setUp()
        self.t = self.anular(self.ticket_con_qr())
        payments.finalize_payment(self.t.id, self.pago('4242', 1500))
        self.aviso = AvisoPagoMP.objects.get()

    def resolver(self, user, nota):
        self.client.force_login(user)
        return self.client.post(f'/ticket/api/aviso-pago/{self.aviso.id}/resolver/',
                                data=json.dumps({'nota': nota}), content_type='application/json')

    def test_panel_muestra_el_aviso(self):
        data = self.panel(self.cajero)
        self.assertEqual(len(data['avisos_pago']), 1)
        a = data['avisos_pago'][0]
        self.assertEqual(a['texto'], 'Pago de MP recibido sobre ticket anulado: revisar')
        self.assertEqual(a['ticket_number'], self.t.ticket_number)
        self.assertEqual(a['ticket_id'], self.t.id)
        self.assertEqual(a['payment_id'], '4242')
        self.assertEqual(a['monto'], 1500.0)
        self.assertTrue(a['fecha'])
        self.assertFalse(data['puede_resolver_avisos'])
        self.assertTrue(self.panel(self.staff)['puede_resolver_avisos'])

    def test_template_del_panel_tiene_el_contenedor_y_la_url(self):
        self.client.force_login(self.cajero)
        html = self.client.get('/ticket/panel/').content.decode()
        self.assertIn('id="avisosPagoMP"', html)
        self.assertIn(f'/ticket/api/aviso-pago/0/resolver/', html)

    def test_resolver_requiere_staff(self):
        r = self.resolver(self.cajero, 'Se devolvió el pago')
        self.assertEqual(r.status_code, 403)
        self.aviso.refresh_from_db()
        self.assertEqual(self.aviso.estado, 'PENDIENTE')

    def test_resolver_requiere_nota(self):
        r = self.resolver(self.staff, '   ')
        self.assertEqual(r.status_code, 400)
        self.aviso.refresh_from_db()
        self.assertEqual(self.aviso.estado, 'PENDIENTE')

    def test_resolver_requiere_login(self):
        r = self.client.post(f'/ticket/api/aviso-pago/{self.aviso.id}/resolver/',
                             data=json.dumps({'nota': 'x'}), content_type='application/json')
        self.assertIn(r.status_code, (302, 403))
        self.aviso.refresh_from_db()
        self.assertEqual(self.aviso.estado, 'PENDIENTE')

    def test_aviso_resuelto_desaparece_del_panel(self):
        r = self.resolver(self.staff, 'Se devolvió el pago desde MP')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['success'])
        self.aviso.refresh_from_db()
        self.assertEqual(self.aviso.estado, 'RESUELTO')
        self.assertEqual(self.aviso.resuelto_por, self.staff)
        self.assertIsNotNone(self.aviso.resuelto_at)
        self.assertEqual(self.aviso.nota, 'Se devolvió el pago desde MP')
        self.assertEqual(self.panel(self.cajero)['avisos_pago'], [])
        log = AuditLog.objects.get(reason=avisos_pago.AUDIT_REASON_RESUELTO)
        self.assertEqual(log.user, self.staff)
        self.assertEqual(log.changes['nota']['new'], 'Se devolvió el pago desde MP')
        # Resolver dos veces no cambia nada.
        r2 = self.resolver(self.staff, 'otra')
        self.assertEqual(r2.status_code, 409)
        # El ticket sigue anulado.
        self.t.refresh_from_db()
        self.assertEqual(self.t.status, 'ANULADO')

    def test_superusuario_puede_resolver(self):
        r = self.resolver(self.admin, 'Reabierto y cobrado en caja')
        self.assertEqual(r.status_code, 200)

    def test_admin_lista_avisos(self):
        self.client.force_login(self.admin)
        r = self.client.get('/admin/ticket/avisopagomp/?estado__exact=PENDIENTE')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, '4242')
