"""Re-entrante con media estadía, movimientos del pase en el panel y botón "Cerrar Ticket".

- Se vende por estadías completas (24 h) y media estadía (12 h) de la tarifa:
  "media estadía", "2 estadías y media"...
- Cada entrada y salida que abre la barrera queda como movimiento en el panel, junto a
  los de abonados, con la leyenda de re-entrante.
- Ver ticket: el botón "Cerrar Ticket" solo aparece con el ticket abierto.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.contenttypes.models import ContentType
from django.utils.timezone import now

from apps.audit.models import AuditLog
from apps.ticket.helpers import reentry
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.models import FrequentClientEvent, Tariff, Ticket, VehicleType
from apps.ticket.tests import _load_pedestal_class
from apps.ticket.tests_reentrante import ESTADIA, ReentranteBase

MEDIA = Decimal('5500')


class MediaEstadiaBase(ReentranteBase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        Tariff.objects.filter(vehicle_type=cls.vt).update(half_day_enabled=True, half_day_rate=MEDIA)

    def cotizar_media(self, t, dias, media):
        return self.client.get(f'/ticket/api/ticket/{t.id}/reentry/', {'days': dias, 'half': 1 if media else 0})


class TextoTest(MediaEstadiaBase):
    def test_textos(self):
        casos = [
            ((0, True), 'media estadía'),
            ((1, False), '1 estadía'),
            ((1, True), '1 estadía y media'),
            ((3, True), '3 estadías y media'),
            ((2, False), '2 estadías'),
            ((0, False), ''),
        ]
        for (dias, media), texto in casos:
            self.assertEqual(reentry.texto_estadias(dias, media), texto)


class CotizarMediaTest(MediaEstadiaBase):
    def test_media_sola_cobra_la_media_de_la_tarifa_y_vale_12_horas(self):
        t = self.abierto()
        r = self.cotizar_media(t, 0, True).json()
        self.assertTrue(r['success'])
        self.assertEqual(r['amount'], 5500)
        self.assertEqual(r['hours'], 12)
        self.assertEqual(r['label'], 'media estadía')
        self.assertTrue(r['half_available'])

    def test_dias_y_media_suman_estadias_mas_media(self):
        t = self.abierto()
        for dias, total, horas in [(1, 9000 + 5500, 36), (2, 18000 + 5500, 60), (3, 27000 + 5500, 84)]:
            r = self.cotizar_media(t, dias, True).json()
            self.assertEqual((r['amount'], r['hours']), (total, horas))
        self.assertEqual(self.cotizar_media(t, 3, True).json()['label'], '3 estadías y media')

    def test_sin_media_sigue_igual_que_antes(self):
        t = self.abierto()
        r = self.cotizar_media(t, 2, False).json()
        self.assertEqual((r['amount'], r['hours'], r['label']), (18000, 48, '2 estadías'))

    def test_cero_sin_media_no_se_puede(self):
        r = self.cotizar_media(self.abierto(), 0, False)
        self.assertEqual(r.status_code, 400)
        self.assertIn('media estadía', r.json()['message'])

    def test_tarifa_sin_media_no_la_ofrece(self):
        moto = VehicleType.objects.create(code='MOTO_R', label='Moto')
        Tariff.objects.create(vehicle_type=moto, first_hour_rate=1, fraction_5min_rate=1, daily_rate=Decimal('4000'))
        t = Ticket.objects.create(license_plate='MM111MM', vehicle_type=moto)
        r = self.cotizar_media(t, 1, True)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()['half_available'])
        ok = self.cotizar_media(t, 1, False).json()
        self.assertTrue(ok['success'])
        self.assertFalse(ok['half_available'])

    def test_media_ya_pasada_pide_mas(self):
        t = self.abierto(hace_horas=13)
        self.assertEqual(self.cotizar_media(t, 0, True).status_code, 400)
        self.assertEqual(self.cotizar_media(t, 1, False).status_code, 200)


class VenderMediaTest(MediaEstadiaBase):
    def test_cobra_dos_y_media_y_cuenta_desde_la_entrada(self):
        t = self.abierto(hace_horas=2)
        entrada = t.entry_time
        r = self.accion(t, days=2, half=True, payment_method='CASH')
        self.assertEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.total_amount, ESTADIA * 2 + MEDIA)
        self.assertEqual(t.reentry_until, entrada + timedelta(hours=60))
        self.assertEqual((t.reentry_days, t.reentry_half_day), (2, True))
        self.assertEqual(t.reentry_label, '2 estadías y media')
        log = AuditLog.objects.get(content_type=ContentType.objects.get_for_model(Ticket), object_id=t.pk)
        self.assertIn('2 estadías y media', log.reason)

    def test_media_sola(self):
        t = self.abierto()
        self.assertEqual(self.accion(t, days=0, half=True, payment_method='CASH').status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, MEDIA)
        self.assertEqual(t.reentry_label, 'media estadía')
        self.assertTrue(t.reentry_is_valid())

    def test_sin_half_vende_como_siempre(self):
        t = self.abierto()
        self.accion(t, days=1, payment_method='CASH')
        t.refresh_from_db()
        self.assertEqual((t.total_amount, t.reentry_half_day), (ESTADIA, False))

    def test_reabrir_borra_la_media(self):
        t = self.abierto()
        self.accion(t, days=1, half=True, payment_method='CASH')
        ActionsTicket.reabrir_ticket(t.id)
        t.refresh_from_db()
        self.assertFalse(t.reentry_half_day)
        self.assertIsNone(t.reentry_until)

    def test_ver_ticket_muestra_lo_vendido(self):
        t = self.abierto()
        self.accion(t, days=3, half=True, payment_method='CASH')
        html = self.client.get(f'/ticket/view/{t.id}').content.decode()
        self.assertIn('Ticket re-entrante por 3 estadías y media', html)


class BotonCerrarTicketTest(MediaEstadiaBase):
    BOTON = '>Cerrar Ticket</a>'

    def ver(self, t):
        return self.client.get(f'/ticket/view/{t.id}').content.decode()

    def test_abierto_tiene_el_boton(self):
        self.assertIn(self.BOTON, self.ver(self.abierto()))

    def test_cerrado_no_tiene_el_boton(self):
        t = self.abierto()
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', total_amount=1, exit_time=now())
        self.assertNotIn(self.BOTON, self.ver(t))

    def test_pase_no_tiene_el_boton(self):
        self.assertNotIn(self.BOTON, self.ver(self.pase()))

    def test_anulado_no_tiene_el_boton(self):
        t = self.abierto()
        Ticket.objects.filter(pk=t.pk).update(status='ANULADO', total_amount=0, exit_time=now())
        self.assertNotIn(self.BOTON, self.ver(t))


class MovimientosTest(MediaEstadiaBase):
    def eventos(self, tipo=None):
        qs = FrequentClientEvent.objects.all()
        return qs.filter(event_type=tipo) if tipo else qs

    def filas_pase(self):
        return [f for f in self.client.get('/ticket/api/panel/').json()['data'] if f.get('is_pass_event')]

    def test_salida_con_qr_queda_en_el_panel(self):
        t = self.pase()
        self.assertEqual(self.salir(t).status_code, 200)
        ev = self.eventos('EXIT_PASS').get()
        self.assertEqual((ev.ticket_id, ev.opened_by, ev.license_plate), (t.id, 'qr', 'AB123CD'))
        fila = self.filas_pase()[0]
        self.assertEqual(fila['row_type'], 'subscriber_exit')
        self.assertEqual(fila['display_name'], f'Ticket {t.ticket_number}')
        self.assertEqual(fila['vehicle_type_label'], 'Auto')
        self.assertIsNotNone(fila['pass_until'])
        self.assertTrue(fila['is_success'])

    def test_reingreso_con_qr_queda_en_el_panel(self):
        t = self.pase()
        self.assertEqual(self.entrar(t).status_code, 200)
        ev = self.eventos('ENTRY_PASS').get()
        self.assertEqual((ev.ticket_id, ev.opened_by, ev.camera_name), (t.id, 'qr', 'Entrada test'))
        self.assertEqual(self.filas_pase()[0]['row_type'], 'subscriber_entry')

    def test_avisa_al_panel_por_sse(self):
        self.entrar(self.pase())
        canal, payload = self.redis_panel.publish.call_args[0]
        self.assertEqual(canal, 'tickets:events')
        self.assertIn('"pass_movement"', payload)

    def test_dos_lecturas_seguidas_dejan_una_sola_fila(self):
        t = self.pase()
        self.salir(t)
        self.salir(t)
        self.assertEqual(self.eventos('EXIT_PASS').count(), 1)

    def test_entrada_y_salida_son_dos_filas(self):
        t = self.pase()
        self.entrar(t)
        self.salir(t)
        self.assertEqual(self.eventos().count(), 2)
        self.assertEqual(len(self.filas_pase()), 2)

    def test_vencido_no_deja_movimiento(self):
        t = self.pase(horas=-1)
        self.salir(t)
        self.entrar(t)
        self.assertFalse(self.eventos().exists())

    def test_ticket_comun_no_deja_movimiento(self):
        t = self.abierto()
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', total_amount=1, exit_time=now())
        self.assertEqual(self.salir(t).status_code, 200)
        self.assertFalse(self.eventos().exists())

    def test_barrera_caida_no_deja_movimiento(self):
        self.redis.publish.side_effect = ConnectionError('sin redis')
        self.entrar(self.pase())
        self.assertFalse(self.eventos().exists())

    def test_si_falla_el_aviso_la_salida_igual_abre(self):
        self.redis_panel.publish.side_effect = ConnectionError('sin redis')
        t = self.pase()
        r = self.salir(t)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['barrier_opened'])
        self.assertEqual(self.eventos('EXIT_PASS').count(), 1)

    def test_si_falla_el_registro_la_salida_igual_abre(self):
        t = self.pase()
        original = FrequentClientEvent.objects.create
        FrequentClientEvent.objects.create = MagicMock(side_effect=RuntimeError('base caída'))
        try:
            r = self.salir(t)
        finally:
            FrequentClientEvent.objects.create = original
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['barrier_opened'])

    def test_salida_por_patente_queda_en_el_panel(self):
        from apps.ticket.management.commands.auto_exit_barrier import Command as AutoExit
        cmd = AutoExit()
        cmd.redis_client = MagicMock()
        cmd.pedestal_device_id = 'DEV_SALIDA_TEST'
        cmd.ticket_window = 20
        cmd.log = MagicMock()
        cmd.processed_plates = {}
        t = self.pase()
        self.assertTrue(cmd.salida_con_pase('AB123CD'))
        ev = self.eventos('EXIT_PASS').get()
        self.assertEqual((ev.ticket_id, ev.opened_by), (t.id, 'ocr'))

    def test_entrada_por_patente_queda_en_el_panel(self):
        Pedestal = _load_pedestal_class()
        ped = Pedestal.__new__(Pedestal)
        ped.open_barrier = MagicMock(return_value=True)
        ped.publish_browser_detection = MagicMock()
        ped.freeze_plate_global = MagicMock()
        ped.freeze_plate_entrada = MagicMock()
        t = self.pase()
        with patch('django.db.close_old_connections'):  # el pedestal cierra la conexión; en el test no
            self.assertTrue(ped.reingreso_con_pase('AB123CD', 'Entrada abonado', 't'))
        ev = self.eventos('ENTRY_PASS').get()
        self.assertEqual((ev.ticket_id, ev.opened_by, ev.camera_name), (t.id, 'ocr', 'Entrada abonado'))

    def test_entrada_por_patente_sin_barrera_no_deja_movimiento(self):
        Pedestal = _load_pedestal_class()
        ped = Pedestal.__new__(Pedestal)
        ped.open_barrier = MagicMock(return_value=False)
        self.pase()
        with patch('django.db.close_old_connections'):
            ped.reingreso_con_pase('AB123CD', 'Entrada abonado', 't')
        self.assertFalse(self.eventos().exists())

    def test_los_de_abonados_siguen_igual(self):
        FrequentClientEvent.objects.create(event_type='ENTRY_SUCCESS', camera_name='Entrada abonado',
                                           license_plate='ZZ000ZZ', subscriber_name='Juan')
        filas = [f for f in self.client.get('/ticket/api/panel/').json()['data']
                 if f.get('row_type', '').startswith('subscriber_')]
        self.assertEqual(len(filas), 1)
        self.assertFalse(filas[0]['is_pass_event'])
        self.assertEqual(filas[0]['display_name'], 'Juan')
