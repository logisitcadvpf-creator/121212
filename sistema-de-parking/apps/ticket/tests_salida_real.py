"""Hora y foto reales de la salida: se guardan al abrir la barrera con el ticket."""
import base64
import json
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils.timezone import now
from rest_framework.test import APIClient

from apps.ticket.helpers import salida_real
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.management.commands.auto_exit_barrier import Command
from apps.ticket.models import Ticket, VehicleType

FOTO = b'\xff\xd8\xff foto de prueba'


def redis_con_respuesta(camara_responde=True):
    """Redis falso: contesta con la foto al pedido que recibió."""
    redis = MagicMock()
    canal = redis.pubsub.return_value
    pedidos = []

    def publicar(_nombre, datos):
        pedidos.append(json.loads(datos))

    redis.publish.side_effect = publicar

    def mensaje(timeout=None):
        if not camara_responde or not pedidos:
            return None
        return {'type': 'message', 'data': json.dumps({
            'request_id': pedidos[-1]['request_id'], 'success': True,
            'image': base64.b64encode(FOTO).decode(), 'camera_name': pedidos[-1]['camera_name'],
        })}

    canal.get_message.side_effect = mensaje
    redis.pedidos = pedidos
    return redis


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_S', label='Auto')
        cls.user = User.objects.create_superuser('admin', password='x')

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def pagado(self, **extra):
        return Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt, status='CLOSED',
                                     total_amount=1000, payment_method='CASH',
                                     exit_time=now() - timedelta(minutes=10), **extra)


class HoraTest(Base):
    def test_al_cobrar_todavia_no_salio(self):
        self.assertIsNone(self.pagado().gate_exit_time)

    def test_salida_por_patente(self):
        t = self.pagado()
        cmd = Command()
        cmd.redis_client = MagicMock()
        cmd.pedestal_device_id = 'DEV'
        cmd.camera_name = 'Camara Salida'
        cmd.log = MagicMock()
        with patch.object(salida_real, 'guardar_foto') as foto, self.captureOnCommitCallbacks(execute=True):
            cmd.open_barrier(t, 'AB123CD', 1.0)
        t.refresh_from_db()
        self.assertIsNotNone(t.gate_exit_time)
        foto.assert_called_once_with(t.id, 'Camara Salida')

    def test_salida_por_qr(self):
        t = self.pagado()
        with patch('apps.ticket.api.views.get_redis'), patch.object(salida_real, 'guardar_foto'), \
                self.captureOnCommitCallbacks(execute=True):
            r = APIClient().post('/api/ticket/qr/exit/', {'ticket_number': t.ticket_number}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertIsNotNone(t.gate_exit_time)

    def test_si_la_barrera_no_abre_no_figura_como_salida(self):
        t = self.pagado()
        with patch('apps.ticket.api.views.get_redis', side_effect=RuntimeError('sin redis')):
            r = APIClient().post('/api/ticket/qr/exit/', {'ticket_number': t.ticket_number}, format='json')
        self.assertFalse(r.json()['barrier_opened'])
        t.refresh_from_db()
        self.assertIsNone(t.gate_exit_time)

    def test_el_cobro_no_se_toca(self):
        t = self.pagado()
        cobro = t.exit_time
        salida_real.registrar_salida(t.id, 'Salida')
        t.refresh_from_db()
        self.assertEqual(t.exit_time, cobro)

    def test_un_error_no_rompe_la_salida(self):
        with patch.object(Ticket.objects, 'filter', side_effect=RuntimeError('base caida')):
            salida_real.registrar_salida(1, 'Salida')

    def test_reabrir_borra_la_salida(self):
        t = self.pagado(gate_exit_time=now())
        ActionsTicket.reabrir_ticket(t.id)
        t.refresh_from_db()
        self.assertIsNone(t.gate_exit_time)


class FotoTest(Base):
    def guardar(self, t, **kwargs):
        with patch.object(salida_real, 'get_redis', return_value=redis_con_respuesta(**kwargs)) as r, \
                patch.object(salida_real.connections, 'close_all'):
            salida_real.guardar_foto(t.id, 'Salida')
        t.refresh_from_db()
        return r.return_value

    def test_guarda_la_foto_de_esa_camara(self):
        t = self.pagado()
        redis = self.guardar(t)
        self.assertEqual(redis.pedidos[0]['camera_name'], 'Salida')
        self.assertEqual(t.gate_exit_image.read(), FOTO)

    def test_si_la_camara_no_responde_queda_la_hora_sola(self):
        t = self.pagado(gate_exit_time=now())
        with patch.object(salida_real, 'ESPERA_FOTO_SEGUNDOS', 0.05):
            self.guardar(t, camara_responde=False)
        self.assertFalse(t.gate_exit_image)
        self.assertIsNotNone(t.gate_exit_time)

    def test_si_la_camara_no_tiene_foto_no_espera(self):
        t = self.pagado(gate_exit_time=now())
        redis = MagicMock()
        pedidos = []
        redis.publish.side_effect = lambda _c, datos: pedidos.append(json.loads(datos))
        redis.pubsub.return_value.get_message.side_effect = lambda timeout=None: {'type': 'message', 'data': json.dumps(
            {'request_id': pedidos[-1]['request_id'], 'success': False, 'error': 'No frame available'})}
        inicio = __import__('time').time()
        with patch.object(salida_real, 'get_redis', return_value=redis), patch.object(salida_real.connections, 'close_all'):
            salida_real.guardar_foto(t.id, 'Salida')
        self.assertLess(__import__('time').time() - inicio, 1)
        t.refresh_from_db()
        self.assertFalse(t.gate_exit_image)

    def test_otra_salida_reemplaza_la_foto(self):
        t = self.pagado(reentry_until=now() + timedelta(days=1), reentry_days=1)
        self.guardar(t)
        primera = t.gate_exit_image.name
        with patch.object(salida_real, 'now', return_value=now() + timedelta(minutes=5)):
            self.guardar(t)
        self.assertNotEqual(t.gate_exit_image.name, primera)
        self.assertFalse(t.gate_exit_image.storage.exists(primera))
        self.assertTrue(t.gate_exit_image.storage.exists(t.gate_exit_image.name))


class VerTicketTest(Base):
    def ver(self, t):
        self.client.force_login(self.user)
        r = self.client.get(f'/ticket/view/{t.id}')
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_cerrado_sin_salida_lo_dice(self):
        self.assertIn('Sin registro', self.ver(self.pagado()))

    def test_muestra_hora_y_foto(self):
        t = self.pagado(gate_exit_time=now())
        with patch.object(salida_real, 'get_redis', return_value=redis_con_respuesta()), \
                patch.object(salida_real.connections, 'close_all'):
            salida_real.guardar_foto(t.id, 'Salida')
        html = self.ver(t)
        self.assertIn('Salió por la barrera', html)
        self.assertIn('Imagen de salida', html)
        self.assertNotIn('Sin registro', html)


class ToleranciaTest(Base):
    def cobrado_hace(self, minutos, **extra):
        return Ticket.objects.create(license_plate='AB123CD', vehicle_type=self.vt, status='CLOSED',
                                     total_amount=1000, payment_method='CASH',
                                     exit_time=now() - timedelta(minutes=minutos), **extra)

    def qr(self, t):
        with patch('apps.ticket.api.views.get_redis') as redis, patch.object(salida_real, 'guardar_foto'):
            r = APIClient().post('/api/ticket/qr/exit/', {'ticket_number': t.ticket_number}, format='json')
        return r, redis.return_value.publish

    def test_dentro_de_la_tolerancia_abre(self):
        r, publicar = self.qr(self.cobrado_hace(14))
        self.assertEqual(r.status_code, 200, r.content)
        publicar.assert_called_once()

    def test_pasada_la_tolerancia_no_abre_y_manda_a_caja(self):
        t = self.cobrado_hace(16)
        r, publicar = self.qr(t)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'Tolerancia vencida')
        self.assertIn('caja', r.json()['message'])
        publicar.assert_not_called()
        t.refresh_from_db()
        self.assertIsNone(t.gate_exit_time)

    def test_un_ticket_viejo_ya_no_abre(self):
        r, publicar = self.qr(self.cobrado_hace(60 * 24 * 3))
        self.assertEqual(r.status_code, 400)
        publicar.assert_not_called()

    def test_la_tolerancia_es_configurable(self):
        with override_settings(SALIDA_TOLERANCIA_MINUTOS=10):
            self.assertEqual(self.qr(self.cobrado_hace(11))[0].status_code, 400)
            self.assertEqual(self.qr(self.cobrado_hace(9))[0].status_code, 200)

    def test_el_reentrante_usa_su_vigencia(self):
        vigente = self.cobrado_hace(600, reentry_until=now() + timedelta(hours=5), reentry_days=1)
        self.assertEqual(self.qr(vigente)[0].status_code, 200)
        vencido = self.cobrado_hace(600, reentry_until=now() - timedelta(hours=1), reentry_days=1)
        self.assertEqual(self.qr(vencido)[0].json()['error'], 'Pase vencido')

    def test_ticket_abierto_sigue_diciendo_no_pagado(self):
        t = Ticket.objects.create(license_plate='CC111CC', vehicle_type=self.vt)
        self.assertEqual(self.qr(t)[0].json()['error'], 'Ticket no pagado')

    def test_el_autocobro_recibe_el_aviso(self):
        self.assertTrue(self.cobrado_hace(30).tolerancia_vencida())
        self.assertFalse(self.cobrado_hace(5).tolerancia_vencida())
        self.assertFalse(Ticket(status='OPEN').tolerancia_vencida())

    def test_patente_y_qr_usan_la_misma_tolerancia(self):
        parser = Command().create_parser('manage.py', 'auto_exit_barrier')
        with override_settings(SALIDA_TOLERANCIA_MINUTOS=7):
            parser = Command().create_parser('manage.py', 'auto_exit_barrier')
            self.assertEqual(parser.parse_args([]).ticket_window, 7)


class TextoDelTicketTest(TestCase):
    """El ticket impreso promete la misma tolerancia que aplica el sistema."""

    def migracion(self):
        from importlib import import_module
        return import_module('apps.settings.migrations.0014_tolerancia_15_minutos')

    def guardar(self, texto):
        from apps.settings.models import ParkingSettings
        ajustes = ParkingSettings.load()
        ajustes.ticket_instructions = texto
        ajustes.save()
        return ajustes

    def aplicar(self, ajustes, funcion):
        from django.apps import apps as registro
        funcion(registro, None)
        ajustes.refresh_from_db()
        return ajustes.ticket_instructions

    def test_cambia_solo_los_minutos_del_texto_guardado(self):
        original = 'ABONE SU TICKET ANTES DE RETIRAR\r\nEL VEHICULO, TOLERANCIA PARA\r\nSALIR LUEGO DE ABONAR 10 MINUTOS'
        ajustes = self.guardar(original)
        m = self.migracion()
        self.assertEqual(self.aplicar(ajustes, m.a_15_minutos), original.replace('10 MINUTOS', '15 MINUTOS'))
        self.assertEqual(self.aplicar(ajustes, m.a_10_minutos), original)

    def test_no_toca_un_texto_personalizado(self):
        ajustes = self.guardar('Texto propio del cliente, 10 MINUTOS de cortesia')
        self.assertEqual(self.aplicar(ajustes, self.migracion().a_15_minutos),
                         'Texto propio del cliente, 10 MINUTOS de cortesia')

    def test_el_texto_por_defecto_coincide_con_la_tolerancia(self):
        from django.conf import settings
        from apps.settings.models import ParkingSettings
        from apps.ticket.escpos_printer import DEFAULT_TICKET_INSTRUCTIONS
        minutos = f'ABONAR {settings.SALIDA_TOLERANCIA_MINUTOS} MINUTOS'
        self.assertIn(minutos, DEFAULT_TICKET_INSTRUCTIONS)
        self.assertIn(minutos, ParkingSettings._meta.get_field('ticket_instructions').default)


class FotosDelMismoTamanoTest(Base):
    """En "Ver" las tres fotos van en recuadros iguales, en el orden en que pasó el auto."""

    def con_fotos(self, *campos):
        from django.core.files.base import ContentFile
        t = self.pagado(gate_exit_time=now())
        for campo in campos:
            getattr(t, campo).save(f'{campo}.jpg', ContentFile(FOTO), save=False)
        t.save()
        return t

    def recuadros(self, t):
        import re
        self.client.force_login(self.user)
        html = self.client.get(f'/ticket/view/{t.id}').content.decode()
        bloque = html.split('id="ticket-fotos"')[1].split('</div>\n                </div>')[0] if 'ticket-fotos' in html else ''
        return re.findall(r'<div class="(col-\d+) text-center">\s*<p class="fw-semibold mb-2">([^<]+):</p>\s*<a href="[^"]+"[^>]*class="ratio ratio-16x9', bloque)

    def test_las_tres_iguales_y_en_orden(self):
        t = self.con_fotos('entry_image', 'entry_image_category', 'gate_exit_image')
        self.assertEqual(self.recuadros(t), [('col-6', 'Imagen OCR'), ('col-6', 'Imagen Categoría'), ('col-6', 'Imagen de salida')])

    def test_solo_salida_ocupa_el_ancho(self):
        self.assertEqual(self.recuadros(self.con_fotos('gate_exit_image')), [('col-12', 'Imagen de salida')])

    def test_sin_fotos_no_hay_recuadros(self):
        self.client.force_login(self.user)
        self.assertNotIn('ticket-fotos', self.client.get(f'/ticket/view/{self.pagado().id}').content.decode())
