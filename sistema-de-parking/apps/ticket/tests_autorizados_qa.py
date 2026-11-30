"""#7 — Tests de QA: casos de borde de la regla que decide si se abre la barrera.

Complementan apps/ticket/tests_autorizados.py:
  - tabla de verdad completa de estado_acceso (perfil x activo x fecha x error);
  - el FRECUENTE da exactamente los mismos estados que antes;
  - los payloads de Redis de los casos que abren no cambian;
  - el rechazo congela la patente solo en esa cámara (no bloquea el resto);
  - salida: el autorizado vencido cae a la lógica de tickets (pagado o anulado);
  - tarjeta en ENTRADA_ABONADOS y el frecuente desactivado como antes;
  - migración 0027 aditiva y después de la 0026.
Redis siempre con MagicMock: nada se publica en un Redis real.
"""
import importlib
import json
from datetime import date, datetime, timedelta, timezone as dt_timezone
from unittest.mock import MagicMock, patch

from django.test import TestCase, override_settings
from django.utils.timezone import now
from rest_framework.test import APIClient

from apps.ticket.helpers import autorizados, salida_real
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.management.commands.auto_exit_barrier import Command
from apps.ticket.models import FrequentClient, Ticket
from apps.ticket.tests_anulados import Base as BaseAnulados
from apps.ticket.tests_autorizados import _fila_cache, _pedestal

AUT = FrequentClient.PROFILE_AUTHORIZED
PROP = FrequentClient.PROFILE_OWNER
FREC = FrequentClient.PROFILE_FREQUENT
OK, INACTIVO, VENCIDO = autorizados.ACCESO_OK, autorizados.ACCESO_INACTIVO, autorizados.ACCESO_VENCIDO


class TablaDeVerdadTest(TestCase):
    def test_tabla_completa(self):
        ahora = datetime(2026, 11, 10, 12, 0, tzinfo=dt_timezone.utc)
        fechas = {
            'NULL': None,
            'pasada': ahora - timedelta(minutes=1),
            'futura': ahora + timedelta(minutes=1),
            'fecha_sola_pasada': date(2026, 11, 9),
            'fecha_sola_hoy': date(2026, 11, 10),  # vale hasta el final del día
        }
        esperado = {
            # (perfil, activo, fecha): estado
            (FREC, True, 'NULL'): OK, (FREC, True, 'pasada'): OK, (FREC, True, 'futura'): OK,
            (FREC, False, 'NULL'): OK, (FREC, False, 'pasada'): OK, (FREC, False, 'futura'): OK,
            (AUT, True, 'NULL'): OK, (AUT, True, 'pasada'): VENCIDO, (AUT, True, 'futura'): OK,
            (AUT, False, 'NULL'): INACTIVO, (AUT, False, 'pasada'): INACTIVO, (AUT, False, 'futura'): INACTIVO,
            (PROP, True, 'NULL'): OK, (PROP, True, 'pasada'): OK, (PROP, True, 'futura'): OK,
            (PROP, False, 'NULL'): INACTIVO, (PROP, False, 'pasada'): INACTIVO, (PROP, False, 'futura'): INACTIVO,
            (AUT, True, 'fecha_sola_pasada'): VENCIDO, (AUT, True, 'fecha_sola_hoy'): OK,
            (FREC, True, 'fecha_sola_pasada'): OK, (PROP, True, 'fecha_sola_pasada'): OK,
        }
        for (perfil, activo, f), estado in esperado.items():
            with self.subTest(perfil=perfil, activo=activo, fecha=f):
                self.assertEqual(autorizados.estado_acceso(perfil, activo, fechas[f], ahora), estado)
                self.assertEqual(autorizados.puede_abrir(perfil, activo, fechas[f], ahora), estado == OK)

    def test_error_leyendo_la_fecha(self):
        raro = 'no-es-fecha'
        # Activo: se deja pasar como antes (no encierra a nadie).
        for perfil in (FREC, AUT, PROP):
            self.assertEqual(autorizados.estado_acceso(perfil, True, raro), OK, perfil)
        # Desactivado (propietario/autorizado): nunca abre, aunque la fecha falle.
        for perfil in (AUT, PROP):
            self.assertEqual(autorizados.estado_acceso(perfil, False, raro), INACTIVO, perfil)
        # La comparación misma explota (fecha con tipo raro que pasa isinstance): igual no abre si está desactivado.
        with patch.object(autorizados, 'autorizado_vencido', side_effect=RuntimeError('boom')):
            self.assertEqual(autorizados.estado_acceso(AUT, False, None), INACTIVO)
            self.assertEqual(autorizados.estado_acceso(AUT, True, None), OK)

    def test_perfil_desconocido_o_vacio_sigue_como_antes(self):
        for perfil in (None, '', 'OTRO'):
            self.assertEqual(autorizados.estado_acceso(perfil, False, now() - timedelta(days=9)), OK)


class FrecuenteIgualQueAntesTest(TestCase):
    """Estados que daba get_subscriber_info antes del #7 (copiados de origin/la rama de desarrollo)."""

    def test_estados_del_frecuente(self):
        ahora = datetime.now(dt_timezone.utc)
        casos = [
            # (activo, vence, estado viejo)
            (True, None, 'valid'),
            (True, ahora + timedelta(days=30), 'valid'),
            (True, ahora + timedelta(days=3), 'expiring_soon'),
            (True, ahora - timedelta(days=5), 'grace_period'),
            (True, ahora - timedelta(days=40), 'expired'),
            (False, None, 'valid'),
            (False, ahora + timedelta(days=30), 'expired'),
            (False, ahora - timedelta(days=40), 'expired'),
        ]
        for i, (activo, vence, estado) in enumerate(casos):
            with self.subTest(activo=activo, vence=vence):
                ped = _pedestal([_fila_cache(i, 'FREC1', FREC, activo=activo, vence=vence)])
                d = ped.get_subscriber_info('FREC1')
                self.assertEqual(d['subscription_status'], estado)
                self.assertEqual(d['acceso'], OK)

    def test_propietario_activo_con_fecha_vieja_sigue_valido(self):
        ped = _pedestal([_fila_cache(1, 'PROP1', PROP, vence=now() - timedelta(days=400))])
        d = ped.get_subscriber_info('PROP1')
        self.assertEqual((d['acceso'], d['subscription_status']), (OK, 'valid'))


class EntradaPayloadsYCongelamientoTest(TestCase):
    def armar(self, filas):
        ped = _pedestal(filas)
        ped.redis_client.publish.return_value = 1
        ped.reingreso_con_pase = MagicMock(return_value=False)
        ped.capture_frame_from_ocr = MagicMock(return_value=None)
        ped.save_capture = MagicMock()
        ped.save_event_to_db = MagicMock()
        return ped

    def detectar(self, ped, patente, camara='Entrada abonado'):
        ped.camera_names = {'Entrada abonado', 'Entrada mixta'}
        ped.process_detection({'camera_name': camara, 'deteccion': patente, 'timestamp': 't'})

    def test_payload_de_barrera_y_browser_igual_que_antes(self):
        manana = now() + timedelta(days=1)
        ped = self.armar([_fila_cache(9, 'AUTVIG', AUT, vence=manana)])
        self.detectar(ped, 'AUTVIG')
        llamadas = {c.args[0]: json.loads(c.args[1]) for c in ped.redis_client.publish.call_args_list}
        barrera = llamadas['barrier:command']
        self.assertEqual(set(barrera), {'command', 'relay', 'device_id', 'timestamp', 'requested_by',
                                        'license_plate', 'subscriber_id', 'subscriber_name', 'reason'})
        self.assertEqual((barrera['command'], barrera['reason'], barrera['subscriber_id']), ('OPEN', 'ocr_detection', 9))
        browser = [v for k, v in llamadas.items() if k != 'barrier:command'][0]
        self.assertEqual(set(browser), {'license_plate', 'camera_name', 'source_timestamp', 'published_at',
                                        'subscriber_name', 'subscription_end', 'subscription_status',
                                        'is_valid_subscriber', 'is_permissive', 'ticket_number',
                                        'is_open_ticket', 'is_reentry'})
        self.assertNotIn('acceso', json.dumps(browser))

    def test_rechazo_congela_solo_esa_camara_y_no_globalmente(self):
        ped = self.armar([_fila_cache(1, 'AUTVENC', AUT, vence=now() - timedelta(days=1))])
        cache_antes = dict(ped.subscribers_cache['AUTVENC'])
        self.detectar(ped, 'AUTVENC')
        ped.redis_client.publish.assert_not_called()
        ped.redis_client.setex.assert_not_called()
        self.assertTrue(ped.is_plate_frozen('AUTVENC', 'Entrada abonado'))
        # Ni global ni en otra cámara: es el mismo freeze de 60 s que un auto sin abono.
        self.assertFalse(ped.is_plate_frozen('AUTVENC', 'Entrada mixta'))
        self.assertFalse(ped.is_plate_frozen('AUTVENC'))
        self.assertEqual(ped.last_detections, {})
        self.assertEqual(ped.entrada_freeze, {})
        # Cooldown de barrera intacto: no frena una apertura posterior (ticket, botón, tarjeta).
        self.assertEqual(ped.last_barrier_open_time, {})
        self.assertEqual(ped.subscribers_cache['AUTVENC'], cache_antes)

    def test_desactivado_con_fecha_ilegible_no_abre(self):
        ped = self.armar([
            _fila_cache(1, 'AUTINAC', AUT, activo=False, vence='basura'),
            _fila_cache(2, 'PROPINAC', PROP, activo=False, vence='basura'),
        ])
        for patente in ('AUTINAC', 'PROPINAC'):
            d = ped.get_subscriber_info(patente)
            self.assertEqual(d['acceso'], INACTIVO, patente)
            self.detectar(ped, patente)
        ped.redis_client.publish.assert_not_called()

    def test_autorizado_vencido_lectura_fuzzy_registra_con_la_patente_real_congelada(self):
        ped = self.armar([_fila_cache(1, 'AUTVENC', AUT, vence=now() - timedelta(days=1))])
        self.detectar(ped, 'AUTVENX')
        self.assertTrue(ped.is_plate_frozen('AUTVENX', 'Entrada abonado'))
        self.assertTrue(ped.is_plate_frozen('AUTVENC', 'Entrada abonado'))
        self.assertFalse(ped.is_plate_frozen('AUTVENC', 'Entrada mixta'))


@override_settings(SALIDA_TOLERANCIA_MINUTOS=15)
class SalidaCaeALaLogicaDeTicketsTest(BaseAnulados):
    def setUp(self):
        super().setUp()
        p = patch('apps.ticket.management.commands.auto_exit_barrier.close_old_connections')
        p.start()
        self.addCleanup(p.stop)

    def comando(self):
        cmd = Command()
        cmd.redis_client = MagicMock()
        cmd.redis_client.exists.return_value = 0
        cmd.pedestal_device_id = 'DEV'
        cmd.camera_name = 'Camara Salida'
        cmd.ticket_window = 15
        cmd.match_threshold = 0.8
        cmd.log = MagicMock()
        return cmd

    def salir(self, patente):
        cmd = self.comando()
        det = json.dumps({'camera_name': 'Camara Salida', 'tipo_deteccion': 'plate', 'deteccion': patente,
                          'timestamp': now().isoformat(), 'is_average': True})
        with patch.object(Command, 'is_ticket_already_used', return_value=False), \
                patch.object(Command, 'register_exit_event'), \
                patch.object(salida_real, 'guardar_foto'), self.captureOnCommitCallbacks(execute=True):
            cmd.process_ocr_detection(det)
        return [json.loads(c.args[1]) for c in cmd.redis_client.publish.call_args_list
                if c.args[0] == 'barrier:command']

    def cliente(self, patente, perfil=AUT, **kw):
        return FrequentClient.objects.create(full_name=f'C {patente}', license_plate=patente,
                                             vehicle_type=self.vt, profile_type=perfil, **kw)

    def test_autorizado_vencido_sin_ticket_no_sale(self):
        self.cliente('AV111AA', subscription_end=now() - timedelta(days=1))
        self.assertEqual(self.salir('AV111AA'), [])

    def test_autorizado_vencido_con_ticket_pagado_sale_por_ticket(self):
        self.cliente('AV222AA', subscription_end=now() - timedelta(days=1))
        t = self.abierto('AV222AA')
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', exit_time=now() - timedelta(minutes=2))
        comandos = self.salir('AV222AA')
        self.assertEqual(len(comandos), 1)
        self.assertEqual(comandos[0]['reason'], 'auto_exit_ocr')  # camino de tickets, no de abonado

    def test_autorizado_vencido_con_ticket_anulado_sale_por_ticket(self):
        self.cliente('AV333AA', subscription_end=now() - timedelta(days=1))
        self.anulado(minutos_atras=3, patente='AV333AA')
        comandos = self.salir('AV333AA')
        self.assertEqual([c['reason'] for c in comandos], ['auto_exit_ocr'])

    def test_autorizado_sin_fecha_y_vigente_salen_como_abonado(self):
        self.cliente('AS444AA')
        self.cliente('AG555AA', subscription_end=now() + timedelta(days=3))
        for patente in ('AS444AA', 'AG555AA'):
            comandos = self.salir(patente)
            self.assertEqual([c['reason'] for c in comandos], ['auto_exit_subscriber'], patente)

    def test_frecuente_vencido_sigue_saliendo_como_abonado(self):
        self.cliente('FV666AA', perfil=FREC, subscription_end=now() - timedelta(days=60))
        self.assertEqual([c['reason'] for c in self.salir('FV666AA')], ['auto_exit_subscriber'])


class TarjetaQaTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        from apps.ticket.models import VehicleType
        cls.vt = VehicleType.objects.create(code='AUTO_7Q', label='Auto')
        mk = lambda patente, perfil, uid, **kw: FrequentClient.objects.create(  # noqa: E731
            full_name=f'C {patente}', license_plate=patente, vehicle_type=cls.vt, profile_type=perfil,
            rfid_uid=uid, **kw)
        mk('AUTVQ', AUT, 'QVENC', subscription_end=now() - timedelta(hours=1))
        mk('FRECVQ', FREC, 'QFREC', subscription_end=now() - timedelta(days=60))
        mk('FRECIQ', FREC, 'QFRECI', is_active=False)
        mk('PROPIQ', PROP, 'QPROPI', is_active=False)

    def setUp(self):
        self.redis = MagicMock()
        p = patch('apps.ticket.api.views._get_redis_client', return_value=self.redis)
        p.start()
        self.addCleanup(p.stop)

    def pasar(self, uid, pedestal='ENTRADA_ABONADOS'):
        return APIClient().post('/api/ticket/rfid/validate/', {'rfid_uid': uid, 'pedestal': pedestal}, format='json')

    def test_autorizado_vencido_en_entrada_y_salida(self):
        for pedestal in ('ENTRADA_ABONADOS', 'SALIDA'):
            r = self.pasar('QVENC', pedestal)
            self.assertEqual(r.status_code, 403, pedestal)
            self.assertEqual(r.json(), {'success': False, 'error': 'Autorización vencida'})
        self.redis.publish.assert_not_called()

    def test_frecuente_vencido_abre_con_aviso_como_antes(self):
        r = self.pasar('QFREC')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()['is_expired'])
        self.assertEqual(json.loads(self.redis.publish.call_args.args[1])['reason'], 'subscriber_rfid')

    def test_desactivados_como_tarjeta_no_reconocida(self):
        for uid in ('QFRECI', 'QPROPI'):
            r = self.pasar(uid)
            self.assertEqual(r.status_code, 403, uid)
            self.assertEqual(r.json()['error'], 'Tarjeta no autorizada')
        self.redis.publish.assert_not_called()


class Migracion0027Test(TestCase):
    def test_aditiva_y_despues_de_0026(self):
        from django.db import migrations
        mig = importlib.import_module('apps.ticket.migrations.0027_frequentclient_alta_y_autorizados').Migration
        self.assertIn(('ticket', '0026_ticket_anulado'), mig.dependencies)
        for op in mig.operations:
            self.assertIsInstance(op, (migrations.AddField, migrations.AlterField))
            if isinstance(op, migrations.AddField):
                self.assertTrue(op.field.null, op.name)
                # Los clientes que ya existen quedan en NULL, no con la fecha de la actualización.
                self.assertFalse(getattr(op.field, 'auto_now_add', False), op.name)
            elif (op.model_name, op.name) == ('frequentclient', 'created_at'):
                # Después del AddField pasa a auto_now_add, solo para las altas nuevas (sin SQL).
                self.assertTrue(op.field.auto_now_add)
                self.assertTrue(op.field.null)
            else:  # solo cambia la etiqueta de los choices del evento
                self.assertEqual((op.model_name, op.name), ('frequentclientevent', 'event_type'))
                self.assertEqual(op.field.max_length, 30)

    def test_clientes_existentes_quedan_sin_fecha_de_alta(self):
        """La 0027 no completa created_at de las filas viejas (sin DEFAULT en el SQL)."""
        from io import StringIO
        from django.core.management import call_command
        out = StringIO()
        call_command('sqlmigrate', 'ticket', '0027', stdout=out)
        sql = out.getvalue()
        linea = next(l for l in sql.splitlines() if 'ADD COLUMN "created_at"' in l)
        self.assertNotIn('DEFAULT', linea)
