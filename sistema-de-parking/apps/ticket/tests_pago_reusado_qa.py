"""QA del #24 (un pago de MP se aplica una sola vez) y del #25 (conciliación acotada).

Complementa tests_pago_reusado.py:
- reabrir por la API de caja y por la acción del admin, con facturas "de verdad"
  en la base (emit_invoice real con ARCA mockeado) para contar Facturas;
- reabierto y después anulado o cobrado en caja: el pago viejo no da avisos falsos;
- elección entre varios pagos (reusado, de otro ticket, chico, bueno);
- vigilancia después de cobrar: varias corridas sin avisos ni facturas;
- cortes de la conciliación: lo que no se procesó entra en la próxima, nada se
  reintenta para siempre;
- concurrencia real (hilos + Postgres) al registrar PagoMPAplicado.

Nunca se llama a MP ni a ARCA de verdad.
"""
import threading
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils.timezone import now

from apps.billing.models import Factura
from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.models import AvisoPagoMP, PagoMPAplicado, Tariff, Ticket, VehicleType
from apps.ticket.tests_descuento_premarcado import FakeRedis
from apps.ticket.tests_pago_reusado import Kiosco
from apps.ticket.tests_pago_sobre_anulado import _sin_red

MP = 'apps.ticket.helpers.self_checkout_payments.'
EMIT_REAL = payments.emit_invoice  # antes de que Base lo mockee
CAE_FALSO = {'number': 1, 'cae': '12345678901234', 'cae_expiry': date(2030, 1, 1)}


class ConFacturas(Kiosco):
    """emit_invoice real (crea la Factura en la base) con ARCA mockeado."""

    def setUp(self):
        super().setUp()
        self.emit_mock.side_effect = EMIT_REAL
        p = patch('apps.billing.afip_service.AFIPService.solicitar_cae', return_value=CAE_FALSO)
        self.cae = p.start()
        self.addCleanup(p.stop)

    def facturas(self, t):
        return Factura.objects.filter(ticket_id=t.id).count()

    def cobrar_por_kiosco(self, t, pid):
        monto = self.preferencia(t)
        A = self.pago(pid, float(monto))
        self.assertEqual(self.status_kiosco(t, [A])['status'], 'approved')
        return monto, A

    def reabrir_api(self, t):
        self.client.force_login(self.admin)
        r = self.client.put(f'/api/ticket/{t.id}/reopen/')
        self.assertEqual(r.status_code, 200, r.content)
        self.client.logout()
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')

    def reabrir_admin(self, t):
        self.client.force_login(self.admin)
        r = self.client.post('/admin/ticket/ticket/', {'action': 'reabrir_tickets', '_selected_action': [t.id]})
        self.assertIn(r.status_code, (200, 302))
        self.client.logout()
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')


class EscenarioIssueQATests(ConFacturas):
    def _escenario(self, reabrir):
        t = self.ticket()
        monto, A = self.cobrar_por_kiosco(t, 'A-900')
        self.assertEqual(self.facturas(t), 1)
        reabrir(t)
        self.assertEqual(self.preferencia(t), monto)  # misma franja: A cubriría el QR nuevo
        for _ in range(4):
            self.assertEqual(self.status_kiosco(t, [A])['status'], 'pending')
        # La conciliación tampoco lo usa.
        for _ in range(3):
            stats, _ = self.conciliar(A)
            self.assertEqual((stats['closed'], stats['errors']), (0, 0))
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertEqual(self.facturas(t), 1)
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual((aviso.payment_id, aviso.motivo, aviso.estado), ('A-900', 'PAGO_REUSADO', 'PENDIENTE'))
        self.assertIn(t.id, payments.pending_ticket_ids())  # sigue esperando un pago nuevo

        B = self.pago('B-900', float(monto))
        self.assertEqual(self.status_kiosco(t, [A, B])['status'], 'approved')
        t.refresh_from_db()
        self.assertEqual((t.status, t.total_amount, t.payment_method), ('CLOSED', monto, 'MERCADOPAGO'))
        self.assertEqual(self.facturas(t), 2)  # una por cada pago real, ninguna duplicada
        self.assertEqual(Factura.objects.filter(ticket=t).order_by('-id').first().total, monto)
        self.assertEqual(set(PagoMPAplicado.objects.values_list('payment_id', flat=True)), {'A-900', 'B-900'})
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        # Más consultas del kiosco y de la conciliación no cambian nada.
        for _ in range(3):
            self.assertEqual(self.status_kiosco(t, [A, B])['status'], 'approved')
            stats, _ = self.conciliar(B)
            self.assertEqual((stats['closed'], stats['avisos'], stats['errors']), (0, 0, 0))
        self.assertEqual(self.facturas(t), 2)
        self.assertEqual(AvisoPagoMP.objects.count(), 1)

    def test_reabierto_por_la_caja(self):
        self._escenario(self.reabrir_api)

    def test_reabierto_por_el_admin(self):
        self._escenario(self.reabrir_admin)

    def test_reabierto_y_anulado_el_pago_viejo_no_da_aviso_de_anulado(self):
        """A ya está facturado: un aviso ANULADO invitaría a devolverlo con factura emitida."""
        t = self.ticket()
        _, A = self.cobrar_por_kiosco(t, 'A-901')
        self.reabrir_api(t)
        self.preferencia(t)
        self.anular(t)
        self.status_kiosco(t, [A])
        self.conciliar(A)
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertEqual(self.facturas(t), 1)
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'ANULADO')

    def test_reabierto_y_cobrado_en_caja_el_pago_viejo_no_da_aviso(self):
        t = self.ticket()
        _, A = self.cobrar_por_kiosco(t, 'A-902')
        self.reabrir_api(t)
        self.preferencia(t)
        self.cerrar_en_caja(t)
        self.status_kiosco(t, [A])
        stats, _ = self.conciliar(A)
        self.assertEqual((stats['avisos'], stats['errors'], stats['closed']), (0, 0, 0))
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertEqual(self.facturas(t), 1)

    def test_variante_17_anulado_con_aviso_reabierto_y_pagado_con_B(self):
        t = self.ticket()
        monto = self.preferencia(t)
        self.anular(t)
        P1 = self.pago('P1-17', float(monto))
        self.assertEqual(self.status_kiosco(t, [P1])['status'], 'error')
        self.reabrir_admin(t)
        self.preferencia(t)
        self.assertEqual(self.status_kiosco(t, [P1])['status'], 'pending')
        stats, _ = self.conciliar(P1)
        self.assertEqual((stats['closed'], stats['avisos']), (0, 0))
        self.assertEqual(self.facturas(t), 0)
        B = self.pago('B-17', float(monto))
        self.assertEqual(self.status_kiosco(t, [P1, B])['status'], 'approved')
        self.assertEqual(self.facturas(t), 1)
        self.assertEqual(payments.get_mp_payment_id(Ticket.objects.get(pk=t.pk)), 'B-17')
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual((aviso.payment_id, aviso.motivo, aviso.estado), ('P1-17', 'ANULADO', 'PENDIENTE'))

    def test_aviso_resuelto_no_habilita_a_reusar_el_pago(self):
        t = self.ticket()
        monto, A = self.cobrar_por_kiosco(t, 'A-903')
        self.reabrir_api(t)
        self.preferencia(t)
        self.status_kiosco(t, [A])
        AvisoPagoMP.objects.update(estado='RESUELTO')
        self.assertEqual(self.status_kiosco(t, [A])['status'], 'pending')
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.assertEqual(self.facturas(t), 1)

    def test_cobro_historico_solo_auditoria_ticket_cerrado_con_mismo_pago_no_avisa(self):
        """Ticket cobrado antes del deploy (sin PagoMPAplicado), todavía cerrado."""
        t = self.ticket_con_qr()
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', total_amount=Decimal('2000'),
                                              exit_time=now(), payment_method='MERCADOPAGO')
        payments.record_mp_payment(t, 'HIST-1', Decimal('2000'), payments._system_user())
        t.refresh_from_db()
        res = payments.finalize_payment(t.id, self.pago('HIST-1', 2000))
        self.assertEqual((res['ok'], res['closed_now']), (True, False))
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        ActionsTicket.reabrir_ticket(t.id)
        payments.register_qr(t.id, Decimal('2000'), now())
        self.assertEqual(self.status_kiosco(t, [self.pago('HIST-1', 2000)])['status'], 'pending')
        self.assertEqual(AvisoPagoMP.objects.get().motivo, 'PAGO_REUSADO')
        self.assertEqual(self.facturas(t), 0)


class EleccionQATests(ConFacturas):
    def test_reusado_ajeno_chico_y_bueno(self):
        otro = self.ticket_con_qr()
        payments.finalize_payment(otro.id, self.pago('AJENO-1', 2000))
        t = self.ticket()
        monto, A = self.cobrar_por_kiosco(t, 'A-910')
        self.reabrir_api(t)
        self.preferencia(t)
        pagos = [A, self.pago('AJENO-1', 2000), self.pago('CHICO-1', float(monto - 300)),
                 self.pago('BUENO-1', float(monto))]
        self.assertEqual(self.status_kiosco(t, pagos)['status'], 'approved')
        t.refresh_from_db()
        self.assertEqual(payments.get_mp_payment_id(t), 'BUENO-1')
        self.assertEqual(t.total_amount, monto)
        self.assertEqual(self.facturas(t), 2)
        avisos = dict(AvisoPagoMP.objects.values_list('payment_id', 'motivo'))
        self.assertEqual(avisos, {'A-910': 'PAGO_REUSADO', 'CHICO-1': 'YA_COBRADO'})
        self.assertEqual(PagoMPAplicado.objects.get(payment_id='AJENO-1').ticket_id, otro.id)
        for _ in range(2):
            self.status_kiosco(t, pagos)
            self.conciliar(None)
        self.assertEqual(AvisoPagoMP.objects.count(), 2)
        self.assertEqual(self.facturas(t), 2)

    def test_ninguno_cubre_manda_a_caja_y_no_cierra(self):
        t = self.ticket()
        monto = self.preferencia(t)
        r = self.status_kiosco(t, [self.pago('C1', float(monto - 500)), self.pago('C2', float(monto - 400))])
        self.assertEqual(r['status'], 'error')
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')
        self.assertEqual(self.facturas(t), 0)
        self.assertEqual(AvisoPagoMP.objects.count(), 0)

    def test_segundo_pago_con_ticket_cerrado_por_kiosco_es_ya_cobrado(self):
        t = self.ticket()
        monto, A = self.cobrar_por_kiosco(t, 'A-911')
        B = self.pago('B-911', float(monto))
        # Con el ticket CLOSED el kiosco no consulta a MP: el segundo pago lo
        # encuentra la conciliación mientras el ticket está en vigilancia.
        self.assertEqual(self.status_kiosco(t, [A, B])['status'], 'approved')
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        with patch(MP + 'find_approved_payments', return_value=[A, B]):
            stats = payments.reconcile_pending_payments()
        self.assertEqual((stats['avisos'], stats['closed'], stats['errors']), (1, 0, 0))
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual((aviso.payment_id, aviso.motivo), ('B-911', 'YA_COBRADO'))
        self.assertEqual(self.facturas(t), 1)


class VigilanciaQATests(ConFacturas):
    def _campos(self, t):
        return Ticket.objects.filter(pk=t.pk).values().get()

    def test_varias_corridas_durante_la_vigilancia_sin_avisos_ni_facturas(self):
        t = self.ticket()
        _, A = self.cobrar_por_kiosco(t, 'N-1')
        antes = self._campos(t)
        hasta = payments.vigilancia_hasta(t.id)
        self.assertIsNotNone(hasta)
        llamadas = 0
        momento = now()
        while momento < hasta:
            with patch(MP + 'now', return_value=momento):
                stats, fap = self.conciliar(A)
            llamadas += fap.call_count
            self.assertEqual((stats['closed'], stats['avisos'], stats['errors']), (0, 0, 0))
            momento += timedelta(minutes=2)
        self.assertGreaterEqual(llamadas, 20)  # ~45 min / 2 min
        self.assertLessEqual(llamadas, 25)
        with patch(MP + 'now', return_value=hasta + timedelta(seconds=1)):
            stats, fap = self.conciliar(A)
        self.assertEqual(fap.call_count, 0)
        self.assertNotIn(t.id, payments.pending_ticket_ids())
        self.assertEqual(self._campos(t), antes)
        self.assertEqual(self.facturas(t), 1)
        self.assertEqual(AvisoPagoMP.objects.count(), 0)

    def test_vigilancia_cuenta_desde_el_ultimo_qr(self):
        t = Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt,
                                  entry_time=now() - timedelta(minutes=90))
        creado = now() - timedelta(minutes=40)
        monto = Decimal('2000')
        payments.register_qr(t.id, monto, creado)
        payments.finalize_payment(t.id, self.pago('V-1', 2000))
        hasta = payments.vigilancia_hasta(t.id)
        esperado = creado + timedelta(minutes=payments.QR_VALID_MINUTES) + payments.MARGEN_PAGO_TARDIO
        self.assertLess(abs((hasta - esperado).total_seconds()), 2)

    def test_qr_vencido_al_cobrar_no_queda_en_vigilancia(self):
        t = Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt,
                                  entry_time=now() - timedelta(minutes=120))
        payments.register_qr(t.id, Decimal('2000'), now() - timedelta(minutes=50))
        self.assertTrue(payments.finalize_payment(t.id, self.pago('V-2', 2000))['closed_now'])
        self.assertNotIn(t.id, payments.pending_ticket_ids())
        self.assertIsNone(payments.vigilancia_hasta(t.id))

    def test_sin_clave_de_vigilancia_se_olvida_sin_consultar(self):
        t = self.ticket()
        _, A = self.cobrar_por_kiosco(t, 'V-3')
        self.redis.delete(payments.WATCH_KEY.format(t.id))  # p. ej. Redis reiniciado
        self.redis.sadd(payments.PENDING_SET_KEY, str(t.id))
        stats, fap = self.conciliar(A)
        self.assertEqual(fap.call_count, 0)
        self.assertNotIn(t.id, payments.pending_ticket_ids())


class ConciliacionCortesQATests(Kiosco):
    def test_lo_cortado_por_tiempo_entra_en_la_proxima(self):
        tickets = [self.ticket_con_qr() for _ in range(4)]
        reloj = iter([0, 0, 10, payments.RECONCILE_MAX_SECONDS + 1] + [999] * 10)
        with patch(MP + '_reloj', side_effect=lambda: next(reloj)):
            _, fap1 = self.conciliar(None)
        vistos1 = [c.args[0] for c in fap1.call_args_list]
        _, fap2 = self.conciliar(None)
        vistos2 = [c.args[0] for c in fap2.call_args_list]
        self.assertEqual(len(vistos1), 2)
        self.assertEqual(sorted(vistos2), sorted(t.id for t in tickets))

    def test_una_falla_aislada_no_corta_la_vuelta(self):
        tickets = [self.ticket_con_qr() for _ in range(5)]
        respuestas = iter([RuntimeError('x'), [], RuntimeError('x'), [], RuntimeError('x')])

        def mp(tid, timeout=15):
            r = next(respuestas)
            if isinstance(r, Exception):
                raise r
            return r
        with patch(MP + 'find_approved_payments', side_effect=mp) as fap:
            stats = payments.reconcile_pending_payments()
        self.assertEqual(fap.call_count, 5)
        self.assertFalse(stats['cortada'])
        self.assertEqual(stats['errors'], 3)
        for t in tickets:
            self.assertIn(t.id, payments.pending_ticket_ids())

    def test_timeouts_reales_hacia_mp(self):
        t = self.ticket_con_qr()

        class Resp:
            def json(self):
                return {'results': []}
        with patch(MP + 'requests.get', return_value=Resp()) as get:
            payments.reconcile_pending_payments()
            self.assertEqual(get.call_args.kwargs['timeout'], payments.RECONCILE_MP_TIMEOUT)
            self.assertEqual(payments.RECONCILE_MP_TIMEOUT, 8)
            self.client.get(f'/ticket/api/ticket/{t.id}/mp-status/')
            self.assertEqual(get.call_args.kwargs['timeout'], 15)

    def test_bordes_de_las_ventanas(self):
        q = payments.QR_VALID_MINUTES + int(payments.MARGEN_PAGO_TARDIO.total_seconds() // 60)
        anulado_dentro = self.anular(self.ticket_con_qr(minutos_qr=q - 1))
        anulado_fuera = self.anular(self.ticket_con_qr(minutos_qr=q + 1))
        caja_fuera = self.cerrar_en_caja(self.ticket_con_qr(minutos_qr=q + 1))
        abierto_dentro = self.ticket_con_qr(minutos_qr=119)
        abierto_fuera = self.ticket_con_qr(minutos_qr=121)
        stats, fap = self.conciliar(None)
        vistos = {c.args[0] for c in fap.call_args_list}
        self.assertEqual(vistos, {anulado_dentro.id, abierto_dentro.id})
        self.assertEqual(stats['expired'], 3)
        pend = set(payments.pending_ticket_ids())
        self.assertFalse({anulado_fuera.id, caja_fuera.id, abierto_fuera.id} & pend)

    def test_pago_que_no_cubre_se_reintenta_solo_hasta_2_horas(self):
        t = self.ticket_con_qr(minutos_qr=5)
        chico = self.pago('CH', 100)
        stats, fap = self.conciliar(chico)
        self.assertEqual((fap.call_count, stats['errors']), (1, 1))
        self.assertIn(t.id, payments.pending_ticket_ids())
        luego = now() + payments.PENDING_MAX_AGE
        with patch(MP + 'now', return_value=luego):
            stats, fap = self.conciliar(chico)
        self.assertEqual(fap.call_count, 0)
        self.assertNotIn(t.id, payments.pending_ticket_ids())
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')


@override_settings(MP_ACCESS_TOKEN='TEST-TOKEN-FALSO', SELF_CHECKOUT_MOCK=False, AFIP_MOCK=True)
class ConcurrenciaPagoAplicadoQATests(TransactionTestCase):
    def setUp(self):
        self.vt = VehicleType.objects.create(code='AUTO_Q', label='Auto')
        Tariff.objects.create(vehicle_type=self.vt, first_hour_rate=Decimal('1000'),
                              fraction_5min_rate=Decimal('85'), daily_rate=Decimal('15000'))
        self.redis = FakeRedis()
        for p in (patch(MP + '_redis', return_value=self.redis),
                  patch(MP + 'requests.post', side_effect=_sin_red),
                  patch(MP + 'requests.get', side_effect=_sin_red),
                  patch(MP + '_current_shift', return_value=None)):
            p.start()
            self.addCleanup(p.stop)
        self.emit = patch(MP + 'emit_invoice', return_value=None)
        self.emit_mock = self.emit.start()
        self.addCleanup(self.emit.stop)

    def _ticket(self):
        t = Ticket.objects.create(license_plate='QQ111QQ', vehicle_type=self.vt,
                                  entry_time=now() - timedelta(minutes=90))
        payments.register_qr(t.id, Decimal('2000'), now() - timedelta(minutes=5))
        return t

    def _hilos(self, objetivos):
        barrera = threading.Barrier(len(objetivos))
        resultados, errores = [], []

        def correr(fn):
            try:
                barrera.wait()
                resultados.append(fn())
            except Exception as e:  # noqa: BLE001
                errores.append(e)
            finally:
                connection.close()
        hilos = [threading.Thread(target=correr, args=(fn,)) for fn in objetivos]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(60)
        return resultados, errores

    def test_mismo_payment_id_en_dos_tickets_a_la_vez_el_perdedor_se_deshace(self):
        t1, t2 = self._ticket(), self._ticket()
        pago = {'id': 'RACE-1', 'transaction_amount': 2000}
        # Los dos pasan el chequeo previo (como si se cruzaran) y chocan en el unique.
        with patch(MP + 'uso_del_pago', return_value=(None, False)):
            res, err = self._hilos([lambda: payments.finalize_payment(t1.id, pago),
                                    lambda: payments.finalize_payment(t2.id, pago)])
        self.assertEqual(err, [])
        self.assertEqual(sorted(bool(r.get('closed_now')) for r in res), [False, True])
        perdedor = next(r for r in res if not r.get('closed_now'))
        self.assertEqual(perdedor['reason'], 'pago_ya_aplicado')
        estados = sorted(Ticket.objects.filter(pk__in=[t1.pk, t2.pk]).values_list('status', flat=True))
        self.assertEqual(estados, ['CLOSED', 'OPEN'])
        abierto = Ticket.objects.get(pk__in=[t1.pk, t2.pk], status='OPEN')
        self.assertIsNone(abierto.total_amount)
        self.assertIsNone(payments.get_mp_payment_id(abierto))
        self.assertEqual(PagoMPAplicado.objects.count(), 1)
        self.assertEqual(self.emit_mock.call_count, 1)

    def test_kiosco_y_conciliacion_a_la_vez_con_dos_pagos(self):
        t = self._ticket()
        pagos = [{'id': 'D-1', 'transaction_amount': 2000}, {'id': 'D-2', 'transaction_amount': 2000}]
        res, err = self._hilos([lambda: payments.procesar_pagos_aprobados(t.id, list(pagos))
                                for _ in range(4)])
        self.assertEqual(err, [])
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'CLOSED')
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(PagoMPAplicado.objects.count(), 1)
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.assertNotEqual(AvisoPagoMP.objects.get().payment_id, PagoMPAplicado.objects.get().payment_id)

    def test_reabierto_y_consultas_concurrentes_con_el_pago_viejo(self):
        t = self._ticket()
        A = {'id': 'R-1', 'transaction_amount': 2000}
        payments.finalize_payment(t.id, A)
        ActionsTicket.reabrir_ticket(t.id)
        payments.register_qr(t.id, Decimal('2000'), now())
        res, err = self._hilos([lambda: payments.procesar_pagos_aprobados(t.id, [dict(A)])
                                for _ in range(4)])
        self.assertEqual(err, [])
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.assertTrue(all(r['resultado'] is None for r in res))
