"""Ticket re-entrante: pase pagado por adelantado para entrar y salir con QR o patente."""
import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils.timezone import localdate, now

from apps.audit.models import AuditLog
from apps.billing.models import Factura
from apps.cashier.models import Shift, WorkDay
from apps.settings.models import Pedestal
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.management.commands.auto_exit_barrier import Command as AutoExit
from apps.ticket.models import Tariff, Ticket, VehicleType

ESTADIA = Decimal('9000')


class ReentranteBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_R', label='Auto')
        Tariff.objects.create(vehicle_type=cls.vt, first_hour_rate=Decimal('1000'),
                              fraction_5min_rate=Decimal('100'), daily_rate=ESTADIA)
        cls.cajero = User.objects.create_user('cajero', password='x')
        cls.cajero.groups.add(Group.objects.get_or_create(name='Cajero')[0])
        dia = WorkDay.objects.create(date=localdate(), opened_by=cls.cajero)
        cls.turno = Shift.objects.create(cashier=cls.cajero, workday=dia, shift_type='FULL')
        Pedestal.objects.update_or_create(slug='entrada-test', defaults={
            'name': 'Entrada test', 'kind': Pedestal.KIND_ENTRADA_MIXTA,
            'barrier_device_id': 'DEV_ENTRADA_TEST', 'barrier_relay': 'R2', 'is_active': True,
        })
        Pedestal.objects.update_or_create(slug='salida-test', defaults={
            'name': 'Salida test', 'kind': Pedestal.KIND_SALIDA_HORA,
            'barrier_device_id': 'DEV_SALIDA_TEST', 'is_active': True,
        })

    def setUp(self):
        self.redis = MagicMock()
        p = patch('apps.ticket.api.views.get_redis', return_value=self.redis)
        # Aviso al panel de los movimientos del pase: nunca a un Redis real.
        self.redis_panel = MagicMock()
        q = patch('apps.ticket.helpers.reentry.get_redis', return_value=self.redis_panel)
        q.start()
        self.addCleanup(q.stop)
        p.start()
        self.addCleanup(p.stop)
        self.client.force_login(self.cajero)

    def abierto(self, patente='AB123CD', hace_horas=0):
        t = Ticket.objects.create(license_plate=patente, vehicle_type=self.vt)
        if hace_horas:
            Ticket.objects.filter(pk=t.pk).update(entry_time=now() - timedelta(hours=hace_horas))
            t.refresh_from_db()
        return t

    def pase(self, horas=24, patente='AB123CD'):
        """Un pase ya cobrado, que vence dentro de `horas` (negativo: ya venció)."""
        return Ticket.objects.create(
            license_plate=patente, vehicle_type=self.vt, status='CLOSED', total_amount=ESTADIA,
            payment_method='CASH', exit_time=now(), reentry_until=now() + timedelta(hours=horas),
            reentry_days=1,
        )

    def post(self, url, data):
        return self.client.post(url, json.dumps(data), content_type='application/json')

    def accion(self, t, **body):
        return self.post(f'/ticket/api/ticket/{t.id}/reentry/', body)

    def cotizar(self, t, dias):
        return self.client.get(f'/ticket/api/ticket/{t.id}/reentry/', {'days': dias})

    def salir(self, t):
        return self.post('/api/ticket/qr/exit/', {'ticket_number': t.ticket_number})

    def entrar(self, t, pedestal='entrada-test'):
        return self.post('/api/ticket/qr/reentry/', {'ticket_number': t.ticket_number, 'pedestal': pedestal})


class VentaTest(ReentranteBase):
    def test_precio_es_estadia_por_dias(self):
        t = self.abierto()
        for dias, total in [(1, 9000), (2, 18000), (3, 27000), (10, 90000)]:
            self.assertEqual(self.cotizar(t, dias).json()['amount'], total)

    def test_el_vehiculo_define_el_precio(self):
        suv = VehicleType.objects.create(code='SUV_R', label='SUV')
        Tariff.objects.create(vehicle_type=suv, first_hour_rate=1, fraction_5min_rate=1, daily_rate=Decimal('12000'))
        t = Ticket.objects.create(license_plate='CC111CC', vehicle_type=suv)
        self.assertEqual(self.cotizar(t, 2).json()['amount'], 24000)

    def test_cobra_cierra_y_cuenta_desde_la_entrada(self):
        t = self.abierto(hace_horas=4)
        self.assertEqual(self.accion(t, action='sell', days=3, payment_method='DEBIT_CARD').status_code, 200)
        entrada = t.entry_time
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.total_amount, Decimal('27000'))
        self.assertEqual(t.payment_method, 'DEBIT_CARD')
        self.assertEqual(t.shift, self.turno)
        self.assertEqual(t.reentry_until, entrada + timedelta(days=3))
        self.assertEqual(t.reentry_days, 3)
        self.assertEqual(t.reentry_enabled_by, self.cajero)
        log = AuditLog.objects.get(content_type=ContentType.objects.get_for_model(Ticket), object_id=t.pk)
        self.assertIn('3 estadías', log.reason)

    def test_dias_invalidos(self):
        t = self.abierto()
        for dias in (0, -1, 366, 'x', None):
            self.assertEqual(self.accion(t, action='sell', days=dias, payment_method='CASH').status_code, 400)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')

    def test_tiempo_ya_pasado_pide_mas_dias(self):
        t = self.abierto(hace_horas=30)
        self.assertEqual(self.cotizar(t, 1).status_code, 400)
        self.assertEqual(self.cotizar(t, 2).status_code, 200)

    def test_sin_turno_no_cobra(self):
        Shift.objects.filter(pk=self.turno.pk).update(status='CLOSED')
        t = self.abierto()
        r = self.accion(t, action='sell', days=1, payment_method='CASH')
        self.assertEqual(r.status_code, 400)
        self.assertIn('turno', r.json()['message'])

    def test_metodo_invalido(self):
        self.assertEqual(self.accion(self.abierto(), action='sell', days=1, payment_method='X').status_code, 400)

    def test_cortesia_es_gratis(self):
        t = self.abierto()
        self.accion(t, action='sell', days=2, payment_method='CORTESIA')
        t.refresh_from_db()
        self.assertEqual(t.total_amount, 0)
        self.assertTrue(t.reentry_is_valid())

    def test_cerrado_no_se_vende_dos_veces(self):
        t = self.abierto()
        self.accion(t, action='sell', days=1, payment_method='CASH')
        self.assertEqual(self.accion(t, action='sell', days=1, payment_method='CASH').status_code, 400)

    def test_sin_login_no_vende(self):
        self.client.logout()
        self.assertEqual(self.accion(self.abierto(), action='sell', days=1, payment_method='CASH').status_code, 302)

    def test_entra_en_reportes_una_sola_vez(self):
        from apps.dashboard.views import _revenue_breakdown
        t = self.abierto()
        self.accion(t, action='sell', days=2, payment_method='CASH')
        Factura.objects.create(ticket=t, cbte_tipo=6, pv=5, number=1, total=Decimal('18000'), imp_neto=Decimal('14876.03'),
                               imp_iva=Decimal('3123.97'), payment_method='EFECTIVO', cashier=self.cajero,
                               items=[{'description': 'Pase re-entrante 2 días', 'amount': '18000'}])
        total = _revenue_breakdown(now() - timedelta(hours=1), now() + timedelta(hours=1))['total']
        self.assertEqual(total, 18000)


class SalidaQRTest(ReentranteBase):
    def test_vigente_abre_todas_las_veces(self):
        t = self.pase()
        for _ in range(2):
            r = self.salir(t)
            self.assertEqual(r.status_code, 200)
            self.assertTrue(r.json()['reentry'])
        self.assertEqual(self.redis.publish.call_count, 2)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')

    def test_vencido_no_abre_y_no_crea_tickets(self):
        t = self.pase(horas=-1)
        cantidad = Ticket.objects.count()
        r = self.salir(t)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'Pase vencido')
        self.redis.publish.assert_not_called()
        self.assertEqual(Ticket.objects.count(), cantidad)

    def test_ticket_comun_igual_que_siempre(self):
        impago = self.abierto()
        self.assertEqual(self.salir(impago).json()['error'], 'Ticket no pagado')
        self.redis.publish.assert_not_called()
        pagado = self.abierto('ZZ999ZZ')
        Ticket.objects.filter(pk=pagado.pk).update(status='CLOSED', total_amount=1, exit_time=now())
        r = self.salir(pagado)
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()['reentry'])


class ReingresoQRTest(ReentranteBase):
    def assertRechazo(self, t, titulo, **kw):
        r = self.entrar(t, **kw)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], titulo)
        self.redis.publish.assert_not_called()

    def test_entra_por_el_pedestal_correcto(self):
        self.assertEqual(self.entrar(self.pase()).status_code, 200)
        comando = json.loads(self.redis.publish.call_args[0][1])
        self.assertEqual((comando['device_id'], comando['relay']), ('DEV_ENTRADA_TEST', 'R2'))

    def test_vencido_no_entra(self):
        self.assertRechazo(self.pase(horas=-1), 'Ticket vencido')

    def test_ticket_abierto_no_entra(self):
        self.assertRechazo(self.abierto(), 'Ticket no habilitado')

    def test_pagado_comun_no_entra(self):
        t = self.abierto()
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED')
        self.assertRechazo(t, 'Ticket no habilitado')

    def test_pedestal_de_salida_no_sirve(self):
        self.assertRechazo(self.pase(), 'Pedestal de entrada inválido', pedestal='salida-test')

    def test_barrera_caida_avisa(self):
        self.redis.publish.side_effect = ConnectionError('sin redis')
        self.assertEqual(self.entrar(self.pase()).status_code, 503)

    def test_reabrir_borra_el_pase(self):
        t = self.pase()
        ActionsTicket.reabrir_ticket(t.id)
        t.refresh_from_db()
        self.assertIsNone(t.reentry_until)
        self.assertEqual(t.status, 'OPEN')


class SalidaPorPatenteTest(ReentranteBase):
    def setUp(self):
        super().setUp()
        self.cmd = AutoExit()
        self.cmd.redis_client = MagicMock()
        self.cmd.pedestal_device_id = 'DEV_SALIDA_TEST'
        self.cmd.ticket_window = 20
        self.cmd.log = MagicMock()
        self.cmd.processed_plates = {}

    def test_vigente_abre(self):
        self.pase()
        self.assertTrue(self.cmd.salida_con_pase('AB123CD'))
        comando = json.loads(self.cmd.redis_client.publish.call_args[0][1])
        self.assertEqual(comando['device_id'], 'DEV_SALIDA_TEST')

    def test_patente_con_un_caracter_distinto_abre(self):
        self.pase()
        self.assertTrue(self.cmd.salida_con_pase('AB123CE'))
        comando = json.loads(self.cmd.redis_client.publish.call_args[0][1])
        self.assertEqual(comando['device_id'], 'DEV_SALIDA_TEST')

    def test_dos_caracteres_distintos_no_abre(self):
        self.pase()
        self.assertFalse(self.cmd.salida_con_pase('AB123XE'))
        self.cmd.redis_client.publish.assert_not_called()

    def test_a_un_caracter_de_dos_pases_no_abre(self):
        self.pase(patente='AB123CD')
        self.pase(patente='AB123CF')
        self.assertFalse(self.cmd.salida_con_pase('AB123CE'))
        self.cmd.redis_client.publish.assert_not_called()

    def test_la_exacta_gana_a_la_parecida(self):
        self.pase(patente='AB123CF')
        exacto = self.pase(patente='AB123CE')
        from apps.ticket.helpers.reentry import pase_vigente_por_patente
        self.assertEqual(pase_vigente_por_patente('AB123CE').id, exacto.id)

    def test_auto_con_ticket_abierto_no_sale_por_el_pase_de_una_parecida(self):
        self.pase(patente='AB123CD')
        self.abierto(patente='AB123CE')
        self.assertFalse(self.cmd.salida_con_pase('AB123CE'))
        self.cmd.redis_client.publish.assert_not_called()

    def test_vencido_no_lo_toma(self):
        self.pase(horas=-1)
        self.assertFalse(self.cmd.salida_con_pase('AB123CD'))

    def test_pase_vencido_no_abre_por_la_ventana_de_cerrados(self):
        self.pase(horas=-1)
        self.assertFalse(self.cmd.get_recent_closed_tickets().exists())

    def test_ticket_pagado_comun_sigue_en_la_ventana(self):
        t = self.abierto()
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', exit_time=now())
        self.assertTrue(self.cmd.get_recent_closed_tickets().exists())


class PantallasTest(ReentranteBase):
    def filas(self):
        return {f['id']: f for f in self.client.get('/ticket/api/panel/').json()['data']
                if f.get('row_type') == 'ticket'}

    def test_panel_muestra_un_pase_viejo_si_sigue_vigente(self):
        t = self.pase(horas=48)
        Ticket.objects.filter(pk=t.pk).update(exit_time=now() - timedelta(days=2))
        fila = self.filas()[t.id]
        self.assertTrue(fila['is_pass'])
        self.assertTrue(fila['reentry_valid'])

    def test_panel_marca_el_vencido(self):
        vencido = self.pase(horas=-1, patente='BB222BB')
        self.assertFalse(self.filas()[vencido.id]['reentry_valid'])

    def test_autopago_manda_el_vencido_a_caja(self):
        t = self.pase(horas=-1)
        r = self.client.get('/ticket/api/self-checkout/search/', {'license_plate': t.ticket_number})
        self.assertTrue(r.json()['ticket']['pass_expired'])

    def test_ver_muestra_el_pase_sin_adentro_ni_afuera(self):
        html = self.client.get(f'/ticket/view/{self.pase().id}').content.decode()
        self.assertIn('Ticket re-entrante por 1 estadía', html)
        self.assertNotIn('afuera', html.lower())


class VerMetodoDePagoTest(ReentranteBase):
    def ver(self, t):
        return self.client.get(f'/ticket/view/{t.id}').content.decode()

    def cerrado(self, metodo):
        t = self.abierto()
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', payment_method=metodo, total_amount=Decimal('5000'),
                                              exit_time=now())
        return t

    def test_muestra_el_metodo_de_cada_ticket_cerrado(self):
        for metodo, texto in [('CASH', 'Efectivo'), ('MERCADOPAGO', 'Mercadopago'), ('DEBIT_CARD', 'Tarjeta de Débito'),
                              ('CREDIT_CARD', 'Tarjeta de Crédito'), ('CORTESIA', 'Cortesía')]:
            html = self.ver(self.cerrado(metodo))
            self.assertIn('Método de pago', html)
            self.assertIn(f'value="{texto}"', html)

    def test_sin_metodo_dice_sin_cargo(self):
        self.assertIn('value="Sin cargo"', self.ver(self.cerrado(None)))

    def test_abierto_no_inventa_metodo(self):
        self.assertNotIn('Método de pago', self.ver(self.abierto()))
