"""Un pago de Mercado Pago se aplica una sola vez (#24) y la conciliación acotada (#25).

Escenario del #24: el pago A cierra el ticket en el autocobro, el cajero lo
reabre, el kiosco genera un QR nuevo y MP sigue informando A como aprobado.
A no puede volver a cerrar el ticket ni facturar: queda un aviso y el ticket
necesita un pago nuevo.

Nunca se llama a MP ni a ARCA de verdad (requests y emit_invoice mockeados).
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils.timezone import now

from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.models import AvisoPagoMP, PagoMPAplicado, Ticket
from apps.ticket.tests_pago_sobre_anulado import Base

MP = 'apps.ticket.helpers.self_checkout_payments.'


class Kiosco(Base):
    def setUp(self):
        super().setUp()
        p = patch(MP + '_current_shift', return_value=None)
        p.start()
        self.addCleanup(p.stop)

    def preferencia(self, t):
        """El kiosco pide un QR (la preferencia de MP, mockeada)."""
        with patch(MP + 'create_preference', return_value={'id': 'pref', 'init_point': 'https://mp/x'}):
            r = self.client.get(f'/ticket/api/ticket/{t.id}/mp-preference/')
        self.assertEqual(r.status_code, 200, r.content)
        return Decimal(str(r.json()['amount']))

    def status_kiosco(self, t, pagos):
        with patch(MP + 'find_approved_payments', return_value=pagos):
            return self.client.get(f'/ticket/api/ticket/{t.id}/mp-status/').json()

    def ticket(self, minutos=90):
        return Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt,
                                     entry_time=now() - timedelta(minutes=minutos))


class PagoReusadoTests(Kiosco):
    def test_escenario_del_issue_pago_A_no_cierra_el_ticket_reabierto(self):
        t = self.ticket()
        monto = self.preferencia(t)
        A = self.pago('A-111', float(monto))
        self.assertEqual(self.status_kiosco(t, [A])['status'], 'approved')
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertTrue(PagoMPAplicado.objects.filter(payment_id='A-111', ticket=t).exists())

        # El cajero reabre el ticket y el cliente vuelve al kiosco: QR nuevo, mismo precio.
        self.assertTrue(ActionsTicket.reabrir_ticket(t.id)['success'])
        self.assertEqual(self.preferencia(t), monto)
        for _ in range(3):  # el kiosco consulta cada pocos segundos; MP sigue informando A
            r = self.status_kiosco(t, [A])
            self.assertEqual(r['status'], 'pending')
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertEqual(self.emit_mock.call_count, 1)  # ninguna segunda factura
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual((aviso.payment_id, aviso.motivo, aviso.estado), ('A-111', 'PAGO_REUSADO', 'PENDIENTE'))

        # Con un pago NUEVO (B) sí se cobra y factura.
        B = self.pago('B-222', float(monto))
        self.assertEqual(self.status_kiosco(t, [A, B])['status'], 'approved')
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(payments.get_mp_payment_id(t), 'B-222')
        self.assertEqual(self.emit_mock.call_count, 2)
        self.assertEqual(AvisoPagoMP.objects.count(), 1)

    def test_ticket_reabierto_cobrado_antes_de_esta_version_solo_con_auditoria(self):
        """Cobros previos a PagoMPAplicado: alcanza con la auditoría del ticket."""
        t = self.ticket()
        monto = self.preferencia(t)
        self.status_kiosco(t, [self.pago('VIEJO', float(monto))])
        PagoMPAplicado.objects.all().delete()  # como un cobro de antes del deploy
        ActionsTicket.reabrir_ticket(t.id)
        self.preferencia(t)
        self.assertEqual(self.status_kiosco(t, [self.pago('VIEJO', float(monto))])['status'], 'pending')
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(AvisoPagoMP.objects.get().motivo, 'PAGO_REUSADO')

    def test_pago_que_no_cubre_el_qr_nuevo_no_traba_el_ticket(self):
        """Antes A era siempre results[0]: amount_mismatch para siempre. Ahora A se
        ignora y el ticket se puede cobrar con un pago nuevo."""
        t = self.ticket(minutos=40)
        monto = self.preferencia(t)
        A = self.pago('A-1', float(monto))
        self.status_kiosco(t, [A])
        ActionsTicket.reabrir_ticket(t.id)
        Ticket.objects.filter(pk=t.pk).update(entry_time=now() - timedelta(hours=5))  # más caro
        nuevo = self.preferencia(t)
        self.assertGreater(nuevo, monto)
        self.assertEqual(self.status_kiosco(t, [A])['status'], 'pending')
        self.assertEqual(self.status_kiosco(t, [A, self.pago('B-2', float(nuevo))])['status'], 'approved')
        t.refresh_from_db()
        self.assertEqual(t.total_amount, nuevo)

    def test_anulado_con_aviso_y_reabierto_no_se_cobra_solo(self):
        """Variante del #17: el pago con aviso pendiente no se aplica al reabrir."""
        t = self.ticket()
        monto = self.preferencia(t)
        self.anular(t)
        self.assertEqual(self.status_kiosco(t, [self.pago('P1', float(monto))])['status'], 'error')
        ActionsTicket.reabrir_ticket(t.id)
        self.preferencia(t)
        self.assertEqual(self.status_kiosco(t, [self.pago('P1', float(monto))])['status'], 'pending')
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.emit_mock.assert_not_called()
        self.assertEqual(AvisoPagoMP.objects.get().motivo, 'ANULADO')

    def test_finalize_directo_con_pago_ya_aplicado_no_cierra(self):
        t = self.ticket_con_qr()
        self.assertTrue(payments.finalize_payment(t.id, self.pago('X1', 2000))['closed_now'])
        ActionsTicket.reabrir_ticket(t.id)
        payments.register_qr(t.id, Decimal('2000'), now())
        res = payments.finalize_payment(t.id, self.pago('X1', 2000))
        self.assertFalse(res['ok'])
        self.assertEqual(res['reason'], 'pago_ya_aplicado')
        self.assertTrue(res['aviso_nuevo'])
        res2 = payments.finalize_payment(t.id, self.pago('X1', 2000))
        self.assertFalse(res2['ok'])
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')
        self.assertEqual(self.emit_mock.call_count, 1)


class DosPagosTests(Kiosco):
    def test_dos_pagos_aprobados_uno_cierra_y_el_otro_es_aviso(self):
        t = self.ticket()
        monto = self.preferencia(t)
        r = self.status_kiosco(t, [self.pago('P-A', float(monto)), self.pago('P-B', float(monto))])
        self.assertEqual(r['status'], 'approved')
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(payments.get_mp_payment_id(Ticket.objects.get(pk=t.pk)), 'P-A')
        aviso = AvisoPagoMP.objects.get()
        self.assertEqual((aviso.payment_id, aviso.motivo), ('P-B', 'YA_COBRADO'))
        # Más consultas no generan más avisos ni facturas.
        self.status_kiosco(t, [self.pago('P-A', float(monto)), self.pago('P-B', float(monto))])
        self.assertEqual(AvisoPagoMP.objects.count(), 1)
        self.assertEqual(self.emit_mock.call_count, 1)

    def test_elige_el_pago_que_cubre_el_qr_y_no_el_primero(self):
        t = self.ticket()
        monto = self.preferencia(t)
        chico = self.pago('CHICO', float(monto - 500))
        bueno = self.pago('BUENO', float(monto))
        self.assertEqual(self.status_kiosco(t, [chico, bueno])['status'], 'approved')
        t.refresh_from_db()
        self.assertEqual(payments.get_mp_payment_id(t), 'BUENO')
        self.assertEqual(t.total_amount, monto)
        # El otro pago quedó como aviso (la plata se cobró y no tiene factura).
        self.assertEqual(AvisoPagoMP.objects.get().payment_id, 'CHICO')

    def test_segundo_pago_tardio_lo_avisa_la_conciliacion(self):
        t = self.ticket()
        monto = self.preferencia(t)
        self.status_kiosco(t, [self.pago('P1', float(monto))])
        self.assertIn(t.id, payments.pending_ticket_ids())  # en vigilancia
        stats, _ = self.conciliar(None)  # MP todavía no informa otro
        self.assertEqual(stats['avisos'], 0)
        with patch(MP + 'find_approved_payments',
                   return_value=[self.pago('P1', float(monto)), self.pago('P2', float(monto))]):
            stats = payments.reconcile_pending_payments()
        self.assertEqual((stats['avisos'], stats['errors'], stats['closed']), (1, 0, 0))
        self.assertEqual(AvisoPagoMP.objects.get().payment_id, 'P2')
        self.assertEqual(self.emit_mock.call_count, 1)

    def test_pago_de_otro_ticket_no_se_usa(self):
        t1 = self.ticket_con_qr()
        payments.finalize_payment(t1.id, self.pago('AJENO', 2000))
        t2 = self.ticket_con_qr()
        r = self.status_kiosco(t2, [self.pago('AJENO', 2000)])
        self.assertEqual(r['status'], 'pending')
        res = payments.finalize_payment(t2.id, self.pago('AJENO', 2000))
        self.assertEqual(res['reason'], 'pago_de_otro_ticket')
        self.assertEqual(Ticket.objects.get(pk=t2.pk).status, 'OPEN')
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(AvisoPagoMP.objects.count(), 0)

    def test_registro_concurrente_del_mismo_pago_deshace_el_cierre(self):
        """Si al registrar el pago ya existe (carrera), el cierre se deshace."""
        t = self.ticket_con_qr()
        with patch(MP + 'uso_del_pago', return_value=(None, False)):
            PagoMPAplicado.objects.create(payment_id='DUP', ticket=None, monto=Decimal('2000'))
            res = payments.finalize_payment(t.id, self.pago('DUP', 2000))
        self.assertFalse(res['ok'])
        self.assertEqual(res['reason'], 'pago_ya_aplicado')
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertIsNone(payments.get_mp_payment_id(t))
        self.emit_mock.assert_not_called()


class FlujoNormalTests(Kiosco):
    def test_un_pago_una_factura_sin_avisos(self):
        t = self.ticket()
        monto = self.preferencia(t)
        A = self.pago('NORMAL', float(monto))
        for _ in range(3):
            self.assertEqual(self.status_kiosco(t, [A])['status'], 'approved')
        stats, _ = self.conciliar(A)
        self.assertEqual((stats['closed'], stats['avisos'], stats['errors']), (0, 0, 0))
        t.refresh_from_db()
        self.assertEqual((t.status, t.total_amount, t.payment_method), ('CLOSED', monto, 'MERCADOPAGO'))
        self.assertEqual(self.emit_mock.call_count, 1)
        self.assertEqual(AvisoPagoMP.objects.count(), 0)
        self.assertEqual(PagoMPAplicado.objects.get().payment_id, 'NORMAL')

    def test_sin_pagos_sigue_pendiente(self):
        t = self.ticket()
        self.preferencia(t)
        self.assertEqual(self.status_kiosco(t, [])['status'], 'pending')
        self.assertEqual(Ticket.objects.get(pk=t.pk).status, 'OPEN')


class ConciliacionAcotadaTests(Kiosco):
    """#25: los tickets que no están abiertos se consultan hasta que vence el QR + margen."""

    def test_anulado_con_qr_de_hace_45_min_se_olvida_sin_consultar_mp(self):
        t = self.anular(self.ticket_con_qr(minutos_qr=45))
        stats, fap = self.conciliar(self.pago())
        self.assertEqual(fap.call_count, 0)
        self.assertEqual(stats['expired'], 1)
        self.assertNotIn(t.id, payments.pending_ticket_ids())

    def test_cerrado_en_caja_dentro_del_margen_se_consulta(self):
        t = self.cerrar_en_caja(self.ticket_con_qr(minutos_qr=payments.QR_VALID_MINUTES + 5))
        stats, fap = self.conciliar(None)
        self.assertEqual(fap.call_count, 1)
        self.assertIn(t.id, payments.pending_ticket_ids())

    def test_abierto_se_sigue_consultando_hasta_2_horas(self):
        t = self.ticket_con_qr(minutos_qr=90)
        stats, fap = self.conciliar(None)
        self.assertEqual(fap.call_count, 1)
        self.assertIn(t.id, payments.pending_ticket_ids())

    def test_corta_la_vuelta_por_tiempo_y_deja_el_resto_para_la_proxima(self):
        tickets = [self.ticket_con_qr() for _ in range(4)]
        reloj = iter([0, 0, 10, payments.RECONCILE_MAX_SECONDS + 1] + [999] * 10)
        with patch(MP + '_reloj', side_effect=lambda: next(reloj)):
            stats, fap = self.conciliar(None)
        self.assertTrue(stats['cortada'])
        self.assertEqual(fap.call_count, 2)
        for t in tickets:
            self.assertIn(t.id, payments.pending_ticket_ids())

    def test_corta_la_vuelta_si_mp_no_responde(self):
        for _ in range(5):
            self.ticket_con_qr()
        with patch(MP + 'find_approved_payments', side_effect=RuntimeError('timeout')) as fap:
            stats = payments.reconcile_pending_payments()
        self.assertTrue(stats['cortada'])
        self.assertEqual(fap.call_count, payments.RECONCILE_MAX_FALLOS)
        self.assertEqual(stats['errors'], payments.RECONCILE_MAX_FALLOS)
        self.assertEqual(fap.call_args.kwargs['timeout'], payments.RECONCILE_MP_TIMEOUT)

    def test_primero_los_abiertos(self):
        anulado = self.anular(self.ticket_con_qr())
        abierto = self.ticket_con_qr()
        consultados = []
        with patch(MP + 'find_approved_payments',
                   side_effect=lambda tid, timeout=15: consultados.append(tid) or []):
            payments.reconcile_pending_payments()
        self.assertEqual(consultados, [abierto.id, anulado.id])
