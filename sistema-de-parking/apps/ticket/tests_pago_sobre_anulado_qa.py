"""QA del #17: pago de MP sobre ticket ANULADO o ya cobrado.

Cubre lo que no tenían los tests del Developer: el camino del kiosco, ids de MP
numéricos, reintentos kiosco + conciliación sin falsos avisos, llamadas
concurrentes, la conciliación acotada por PENDING_MAX_AGE, CSRF y escapado.
Nunca se llama a MP ni a ARCA de verdad.
"""
import json
import threading
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import Client, TransactionTestCase, override_settings
from django.utils.timezone import now

from apps.billing.models import Factura
from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.models import AvisoPagoMP, Tariff, Ticket, VehicleType
from apps.ticket.tests_descuento_premarcado import FakeRedis
from apps.ticket.tests_pago_sobre_anulado import Base, _sin_red


def _campos(t):
    t.refresh_from_db()
    return {f.attname: getattr(t, f.attname) for f in Ticket._meta.concrete_fields}


class KioscoYReintentosQATests(Base):
    def status_kiosco(self, t, pago):
        with patch('apps.ticket.helpers.self_checkout_payments.find_approved_payments',
                   return_value=[pago] if pago else []):
            return self.client.get(f'/ticket/api/ticket/{t.id}/mp-status/').json()

    def test_kiosco_con_ticket_anulado_manda_a_la_caja_y_deja_un_aviso(self):
        t = self.anular(self.ticket_con_qr())
        antes = _campos(t)
        for _ in range(3):  # el kiosco consulta cada pocos segundos
            r = self.status_kiosco(t, self.pago('31337'))
            self.assertEqual(r['status'], 'error')
            self.assertIn('caja', r['message'].lower())
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.assertEqual(_campos(t), antes)  # el ticket no se tocó
        self.emit_mock.assert_not_called()
        self.assertFalse(Factura.objects.filter(ticket=t).exists())

    def test_kiosco_cierra_y_despues_concilia_el_mismo_pago_sin_aviso(self):
        """Caso normal: el kiosco cierra con el pago y la conciliación lo vuelve a ver."""
        t = self.ticket_con_qr()
        with patch.object(payments, '_current_shift', return_value=None):
            r = self.status_kiosco(t, self.pago('9001', 2000))
            self.assertEqual(r['status'], 'approved')
            # forget falló: sigue en pendientes y la conciliación reintenta varias veces.
            for _ in range(3):
                self.redis.sadd(payments.PENDING_SET_KEY, str(t.id))
                payments.register_qr(t.id, Decimal('2000'), now() - timedelta(minutes=5))
                stats, _ = self.conciliar(self.pago('9001', 2000))
                self.assertEqual(stats['avisos'], 0)
                self.assertEqual(stats['errors'], 0)
            # Otra llamada directa a finalize con el mismo pago (webhook/kiosco duplicado).
            res = payments.finalize_payment(t.id, self.pago('9001', 2000))
            self.assertTrue(res['ok'])
            self.assertFalse(res['closed_now'])
            # El kiosco vuelve a consultar: sigue "approved".
            self.assertEqual(self.status_kiosco(t, self.pago('9001', 2000))['status'], 'approved')
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertEqual(self.emit_mock.call_count, 1)

    def test_id_de_mp_numerico_no_da_falso_aviso(self):
        """MP devuelve el id como número; la auditoría lo guarda como texto."""
        t = self.ticket_con_qr()
        with patch.object(payments, '_current_shift', return_value=None):
            self.assertTrue(payments.finalize_payment(t.id, self.pago(123456789012, 2000))['closed_now'])
            res = payments.finalize_payment(t.id, self.pago('123456789012', 2000))
            res2 = payments.finalize_payment(t.id, self.pago(123456789012, 2000))
        self.assertTrue(res['ok'] and res2['ok'])
        self.assertEqual(AvisoPagoMP.objects.count(), 0)

    def test_segundo_pago_distinto_sobre_ticket_cerrado_por_autocobro_es_aviso(self):
        """Doble cobro por MP (dos pagos aprobados): el segundo queda como aviso."""
        t = self.ticket_con_qr()
        with patch.object(payments, '_current_shift', return_value=None):
            payments.finalize_payment(t.id, self.pago('A1', 2000))
            antes = _campos(t)
            res = payments.finalize_payment(t.id, self.pago('B2', 2000))
        self.assertTrue(res['ok'])
        self.assertFalse(res['closed_now'])
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual((aviso.payment_id, aviso.motivo), ('B2', 'YA_COBRADO'))
        self.assertEqual(_campos(t), antes)
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(payments.get_mp_payment_id(t), 'A1')

    def test_cobro_normal_por_conciliacion_igual_que_antes(self):
        t = self.ticket_con_qr()
        with patch.object(payments, '_current_shift', return_value=None):
            stats, fap = self.conciliar(self.pago('5050', 2000))
        self.assertEqual(fap.call_count, 1)
        self.assertEqual((stats['closed'], stats['avisos'], stats['errors']), (1, 0, 0))
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.total_amount, Decimal('2000'))
        self.assertEqual(t.payment_method, 'MERCADOPAGO')
        # #24: sin QR registrados, pero en vigilancia hasta que vence el QR por un segundo pago.
        self.assertEqual(payments.get_qrs(t.id), [])
        self.assertIn(t.id, payments.pending_ticket_ids())
        self.assertIsNotNone(payments.vigilancia_hasta(t.id))
        self.assertEqual(AvisoPagoMP.objects.count(), 0)


class ConciliacionAcotadaQATests(Base):
    def test_anulado_con_qr_viejo_vence_sin_consultar_mp(self):
        t = self.anular(self.ticket_con_qr(minutos_qr=int(payments.PENDING_MAX_AGE.total_seconds() // 60) + 1))
        stats, fap = self.conciliar(self.pago())
        self.assertEqual(fap.call_count, 0)
        self.assertEqual(stats['expired'], 1)
        self.assertNotIn(t.id, payments.pending_ticket_ids())
        self.assertEqual(AvisoPagoMP.objects.count(), 0)

    def test_cerrado_en_caja_sin_pago_se_consulta_hasta_vencer_y_despues_no_mas(self):
        t = self.cerrar_en_caja(self.ticket_con_qr())
        stats, fap = self.conciliar(None)
        self.assertEqual(fap.call_count, 1)
        self.assertIn(t.id, payments.pending_ticket_ids())
        # Pasa PENDING_MAX_AGE desde el QR: se olvida.
        with patch('apps.ticket.helpers.self_checkout_payments.now',
                   return_value=now() + payments.PENDING_MAX_AGE + timedelta(minutes=1)):
            stats, fap = self.conciliar(None)
        self.assertEqual(fap.call_count, 0)
        self.assertEqual(stats['expired'], 1)
        self.assertNotIn(t.id, payments.pending_ticket_ids())

    def test_mp_caido_con_anulado_cuenta_error_y_vence(self):
        t = self.anular(self.ticket_con_qr())
        with patch('apps.ticket.helpers.self_checkout_payments.find_approved_payments',
                   side_effect=RuntimeError('timeout')):
            stats = payments.reconcile_pending_payments()
        self.assertEqual(stats['errors'], 1)
        self.assertIn(t.id, payments.pending_ticket_ids())
        with patch('apps.ticket.helpers.self_checkout_payments.now',
                   return_value=now() + payments.PENDING_MAX_AGE + timedelta(minutes=1)):
            stats, fap = self.conciliar(self.pago())
        self.assertEqual(fap.call_count, 0)
        self.assertNotIn(t.id, payments.pending_ticket_ids())

    def test_ticket_con_aviso_no_se_vuelve_a_consultar_aunque_vuelva_a_pendientes(self):
        t = self.anular(self.ticket_con_qr())
        self.conciliar(self.pago('1'))
        self.redis.sadd(payments.PENDING_SET_KEY, str(t.id))
        payments.register_qr(t.id, Decimal('2000'), now())
        stats, fap = self.conciliar(self.pago('1'))
        self.assertEqual(fap.call_count, 0)
        self.assertNotIn(t.id, payments.pending_ticket_ids())
        self.assertEqual(AvisoPagoMP.objects.count(), 1)


class PanelSeguridadQATests(Base):
    def setUp(self):
        super().setUp()
        self.t = self.anular(self.ticket_con_qr())
        payments.finalize_payment(self.t.id, self.pago('<img src=x onerror=alert(1)>', 1500))
        self.aviso = AvisoPagoMP.objects.get()
        self.url = f'/ticket/api/aviso-pago/{self.aviso.id}/resolver/'

    def test_resolver_sin_csrf_rechazado(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.staff)
        r = c.post(self.url, data=json.dumps({'nota': 'x'}), content_type='application/json')
        self.assertEqual(r.status_code, 403)
        self.aviso.refresh_from_db()
        self.assertEqual(self.aviso.estado, 'PENDIENTE')

    def test_resolver_get_no_permitido(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_resolver_aviso_inexistente_404_y_body_invalido_400(self):
        self.client.force_login(self.staff)
        r = self.client.post('/ticket/api/aviso-pago/999999/resolver/',
                             data=json.dumps({'nota': 'x'}), content_type='application/json')
        self.assertEqual(r.status_code, 404)
        r = self.client.post(self.url, data='no-es-json', content_type='application/json')
        self.assertEqual(r.status_code, 400)

    def test_admin_escapa_los_datos(self):
        self.client.force_login(self.admin)
        html = self.client.get('/admin/ticket/avisopagomp/').content.decode()
        self.assertNotIn('<img src=x onerror=alert(1)>', html)
        self.assertIn('&lt;img src=x onerror=alert(1)&gt;', html)

    def test_nota_con_html_se_guarda_tal_cual_y_no_se_muestra_en_el_panel(self):
        self.client.force_login(self.staff)
        nota = '<script>alert(1)</script> devuelto'
        r = self.client.post(self.url, data=json.dumps({'nota': nota}), content_type='application/json')
        self.assertEqual(r.status_code, 200)
        self.aviso.refresh_from_db()
        self.assertEqual(self.aviso.nota, nota)
        self.assertEqual(self.panel(self.cajero)['avisos_pago'], [])
        html = self.client.get(f'/admin/ticket/avisopagomp/{self.aviso.id}/change/').content.decode()
        self.assertNotIn('<script>alert(1)</script>', html)


@override_settings(MP_ACCESS_TOKEN='TEST-TOKEN-FALSO', SELF_CHECKOUT_MOCK=False, AFIP_MOCK=True)
class ConcurrenciaQATests(TransactionTestCase):
    """Dos llamadas a la vez (kiosco + conciliación) con el mismo pago."""

    def setUp(self):
        self.vt = VehicleType.objects.create(code='AUTO_C', label='Auto')
        Tariff.objects.create(vehicle_type=self.vt, first_hour_rate=Decimal('1000'),
                              fraction_5min_rate=Decimal('85'), daily_rate=Decimal('15000'))
        self.redis = FakeRedis()
        for p in (patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=self.redis),
                  patch('apps.ticket.helpers.self_checkout_payments.requests.post', side_effect=_sin_red),
                  patch('apps.ticket.helpers.self_checkout_payments.requests.get', side_effect=_sin_red),
                  patch('apps.ticket.helpers.self_checkout_payments._current_shift', return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        self.emit = patch('apps.ticket.helpers.self_checkout_payments.emit_invoice', return_value=None)
        self.emit_mock = self.emit.start()
        self.addCleanup(self.emit.stop)
        self.t = Ticket.objects.create(license_plate='CC111CC', vehicle_type=self.vt,
                                       entry_time=now() - timedelta(minutes=90))
        payments.register_qr(self.t.id, Decimal('2000'), now() - timedelta(minutes=5))

    def _en_paralelo(self, n=4):
        barrera = threading.Barrier(n)
        resultados, errores = [], []

        def correr():
            try:
                barrera.wait()
                resultados.append(payments.finalize_payment(
                    self.t.id, {'id': 'CONC-1', 'transaction_amount': 2000, 'status': 'approved'}))
            except Exception as e:  # noqa: BLE001
                errores.append(e)
            finally:
                connection.close()

        hilos = [threading.Thread(target=correr) for _ in range(n)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(60)
        return resultados, errores

    def test_mismo_pago_concurrente_sobre_ticket_abierto_cierra_una_vez_sin_aviso(self):
        resultados, errores = self._en_paralelo()
        self.assertEqual(errores, [])
        self.assertEqual(len(resultados), 4)
        self.assertEqual(sum(1 for r in resultados if r.get('closed_now')), 1)
        self.assertTrue(all(r['ok'] for r in resultados))
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertEqual(self.emit_mock.call_count, 1)

    def test_mismo_pago_concurrente_sobre_anulado_un_solo_aviso(self):
        Ticket.objects.filter(pk=self.t.pk).update(status='ANULADO', total_amount=Decimal('0'),
                                                    exit_time=now(), payment_method=None)
        resultados, errores = self._en_paralelo()
        self.assertEqual(errores, [])
        self.assertEqual(len(resultados), 4)
        self.assertTrue(all(r['reason'] == 'ticket_anulado' for r in resultados))
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.emit_mock.assert_not_called()
        self.assertEqual(Ticket.objects.get(pk=self.t.pk).status, 'ANULADO')
