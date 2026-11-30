"""#7 — Autorizados con fecha límite, alta registrada y desactivados que no abren.

Cubre los tres caminos que abren la barrera solos (entrada por patente en
pedestal_frecuentes.py, salida por patente en auto_exit_barrier y tarjeta en
validate_rfid), el alta/edición y la regla pura de apps/ticket/helpers/autorizados.
Redis siempre con MagicMock: nada se publica en un Redis real.
"""
import json
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils.timezone import localdate, localtime, now
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.cashier.models import Shift, WorkDay
from apps.ticket.helpers import autorizados
from apps.ticket.management.commands.auto_exit_barrier import Command
from apps.ticket.models import FrequentClient, FrequentClientEvent, VehicleType
from apps.ticket.tests import _load_pedestal_class

AUT = FrequentClient.PROFILE_AUTHORIZED
PROP = FrequentClient.PROFILE_OWNER
FREC = FrequentClient.PROFILE_FREQUENT


# ---------------------------------------------------------------------------
# Regla pura
# ---------------------------------------------------------------------------
class ReglaPuraTest(TestCase):
    def test_autorizado_vencido_no_abre(self):
        ayer = now() - timedelta(days=1)
        self.assertEqual(autorizados.estado_acceso(AUT, True, ayer), autorizados.ACCESO_VENCIDO)

    def test_autorizado_vigente_y_sin_fecha_abren(self):
        self.assertEqual(autorizados.estado_acceso(AUT, True, now() + timedelta(days=1)), autorizados.ACCESO_OK)
        self.assertEqual(autorizados.estado_acceso(AUT, True, None), autorizados.ACCESO_OK)

    def test_desactivados_propietario_y_autorizado_no_abren(self):
        self.assertEqual(autorizados.estado_acceso(PROP, False, None), autorizados.ACCESO_INACTIVO)
        self.assertEqual(autorizados.estado_acceso(AUT, False, None), autorizados.ACCESO_INACTIVO)

    def test_frecuente_nunca_lo_frena_la_regla(self):
        hace_un_anio = now() - timedelta(days=365)
        self.assertEqual(autorizados.estado_acceso(FREC, True, hace_un_anio), autorizados.ACCESO_OK)
        self.assertEqual(autorizados.estado_acceso(FREC, False, hace_un_anio), autorizados.ACCESO_OK)

    def test_fecha_sin_zona_se_toma_como_utc(self):
        ayer_naive = datetime.utcnow() - timedelta(days=1)
        self.assertEqual(autorizados.estado_acceso(AUT, True, ayer_naive), autorizados.ACCESO_VENCIDO)

    def test_error_leyendo_la_fecha_deja_pasar_como_antes(self):
        with self.assertLogs('apps.ticket.helpers.autorizados', 'ERROR'):
            self.assertEqual(autorizados.estado_acceso(AUT, True, 'fecha-rota'), autorizados.ACCESO_OK)

    def test_error_leyendo_la_fecha_nunca_abre_a_un_desactivado(self):
        self.assertEqual(autorizados.estado_acceso(AUT, False, 'fecha-rota'), autorizados.ACCESO_INACTIVO)

    def test_error_fecha_limite(self):
        self.assertEqual(autorizados.error_fecha_limite(AUT, None), autorizados.MENSAJE_FECHA_OBLIGATORIA)
        self.assertIsNone(autorizados.error_fecha_limite(AUT, now()))
        self.assertIsNone(autorizados.error_fecha_limite(FREC, None))
        self.assertIsNone(autorizados.error_fecha_limite(PROP, None))


# ---------------------------------------------------------------------------
# Entrada por patente: pedestal_frecuentes.py
# ---------------------------------------------------------------------------
def _fila_cache(id_, patente, perfil, activo=True, vence=None):
    return {
        'id': id_, 'license_plate': patente, 'full_name': f'Cliente {patente}',
        'subscription_start': now() - timedelta(days=60), 'subscription_end': vence,
        'is_active': activo, 'vehicle_type_id': 1, 'profile_type': perfil,
    }


def _pedestal(filas):
    Pedestal = _load_pedestal_class()
    p = Pedestal.__new__(Pedestal)
    p.redis_client = MagicMock()
    p.subscribers_cache = {f['license_plate']: f for f in filas}
    p.camera_names = {'Entrada abonado'}
    p.routing = {}
    p.last_detections = {}
    p.denied_freeze = {}
    p.entrada_freeze = {}
    p.subscriber_freeze = {}
    p._miss_buffers = {}
    p.last_barrier_open_time = {}
    p._barrier_cooldown_duration = {}
    return p


class EntradaGetSubscriberInfoTest(TestCase):
    def setUp(self):
        ayer = datetime.now(dt_timezone.utc) - timedelta(days=1)
        manana = datetime.now(dt_timezone.utc) + timedelta(days=1)
        self.ped = _pedestal([
            _fila_cache(1, 'AUTVENC', AUT, vence=ayer),
            _fila_cache(2, 'AUTVIG', AUT, vence=manana),
            _fila_cache(3, 'AUTSINF', AUT, vence=None),
            _fila_cache(4, 'AUTINAC', AUT, activo=False, vence=manana),
            _fila_cache(5, 'PROPINAC', PROP, activo=False),
            _fila_cache(6, 'PROPOK', PROP),
            _fila_cache(7, 'FRECVENC', FREC, vence=ayer - timedelta(days=30)),
            _fila_cache(8, 'FRECINAC', FREC, activo=False, vence=manana),
        ])

    def info(self, patente):
        return self.ped.get_subscriber_info(patente)

    def test_niega_autorizado_vencido(self):
        d = self.info('AUTVENC')
        self.assertEqual(d['acceso'], autorizados.ACCESO_VENCIDO)
        self.assertEqual(d['subscription_status'], 'expired')

    def test_niega_propietario_y_autorizado_desactivados(self):
        self.assertEqual(self.info('AUTINAC')['acceso'], autorizados.ACCESO_INACTIVO)
        self.assertEqual(self.info('PROPINAC')['acceso'], autorizados.ACCESO_INACTIVO)

    def test_abre_autorizado_vigente_sin_fecha_y_propietario(self):
        for patente in ('AUTVIG', 'AUTSINF', 'PROPOK'):
            d = self.info(patente)
            self.assertEqual(d['acceso'], autorizados.ACCESO_OK, patente)
            self.assertEqual(d['subscription_status'], 'valid', patente)

    def test_frecuente_vencido_sigue_como_hoy(self):
        d = self.info('FRECVENC')
        self.assertEqual(d['acceso'], autorizados.ACCESO_OK)
        self.assertEqual(d['subscription_status'], 'expired')  # solo aviso, abre igual

    def test_no_muta_el_cache(self):
        self.info('AUTVENC')
        self.assertNotIn('acceso', self.ped.subscribers_cache['AUTVENC'])


class EntradaProcessDetectionTest(TestCase):
    """process_detection completo, con la base y la barrera mockeadas."""

    def setUp(self):
        ayer = datetime.now(dt_timezone.utc) - timedelta(days=1)
        manana = datetime.now(dt_timezone.utc) + timedelta(days=1)
        self.ped = _pedestal([
            _fila_cache(1, 'AUTVENC', AUT, vence=ayer),
            _fila_cache(2, 'AUTVIG', AUT, vence=manana),
            _fila_cache(3, 'AUTSINF', AUT, vence=None),
            _fila_cache(4, 'PROPINAC', PROP, activo=False),
            _fila_cache(5, 'FRECVENC', FREC, vence=ayer - timedelta(days=30)),
            _fila_cache(6, 'FRECINAC', FREC, activo=False, vence=manana),
        ])
        self.ped.reingreso_con_pase = MagicMock(return_value=False)
        self.ped.capture_frame_from_ocr = MagicMock(return_value=None)
        self.ped.save_capture = MagicMock()
        self.ped.save_event_to_db = MagicMock()
        self.ped.publish_browser_detection = MagicMock()
        self.ped.open_barrier = MagicMock(return_value=True)

    def detectar(self, patente):
        self.ped.process_detection({'camera_name': 'Entrada abonado', 'deteccion': patente, 'timestamp': 't'})

    def test_autorizado_vencido_no_abre_y_registra_entry_expired(self):
        self.detectar('AUTVENC')
        self.ped.open_barrier.assert_not_called()
        self.ped.publish_browser_detection.assert_not_called()
        self.ped.save_event_to_db.assert_called_once()
        args, kwargs = self.ped.save_event_to_db.call_args
        self.assertFalse(args[3])  # is_success
        self.assertEqual(kwargs['event_type'], 'ENTRY_EXPIRED')
        self.assertTrue(self.ped.is_plate_frozen('AUTVENC', 'Entrada abonado'))

    def test_propietario_desactivado_no_abre_y_registra_entry_denied(self):
        self.detectar('PROPINAC')
        self.ped.open_barrier.assert_not_called()
        self.assertEqual(self.ped.save_event_to_db.call_args.kwargs['event_type'], 'ENTRY_DENIED')

    def test_autorizado_vigente_y_sin_fecha_abren(self):
        self.detectar('AUTVIG')
        self.detectar('AUTSINF')
        self.assertEqual(self.ped.open_barrier.call_count, 2)

    def test_frecuente_vencido_y_desactivado_abren_como_hoy(self):
        self.detectar('FRECVENC')
        self.detectar('FRECINAC')
        self.assertEqual(self.ped.open_barrier.call_count, 2)

    def test_fuzzy_un_casillero_tambien_niega(self):
        self.detectar('AUTVENX')  # lectura con un casillero distinto
        self.ped.open_barrier.assert_not_called()
        self.assertEqual(self.ped.save_event_to_db.call_args.kwargs['event_type'], 'ENTRY_EXPIRED')


class EntradaEventoEnBaseTest(TransactionTestCase):
    """save_event_to_db cierra la conexión (proceso largo): va en TransactionTestCase."""

    def test_denegar_entrada_guarda_entry_expired_y_publica_denied(self):
        vt = VehicleType.objects.create(code='AUTO_7', label='Auto')
        cliente = FrequentClient.objects.create(
            full_name='Autorizado Vencido', license_plate='AUT777', vehicle_type=vt,
            profile_type=AUT, subscription_end=now() - timedelta(days=2),
        )
        ped = _pedestal([_fila_cache(cliente.id, 'AUT777', AUT, vence=cliente.subscription_end)])
        datos = ped.get_subscriber_info('AUT777')
        ped.denegar_entrada('AUT777', 'Entrada abonado', datos)

        ev = FrequentClientEvent.objects.get(license_plate='AUT777')
        self.assertEqual(ev.event_type, 'ENTRY_EXPIRED')
        self.assertFalse(ev.is_success)
        self.assertEqual(ev.subscriber_id, cliente.id)
        self.assertEqual(ev.subscription_status, 'expired')
        canal, payload = ped.redis_client.publish.call_args.args
        self.assertEqual(canal, 'entrada_abonados:events')
        # Mismo formato de payload de siempre; ENTRY_EXPIRED se avisa como rechazo.
        self.assertEqual(set(json.loads(payload)), {'event', 'event_id', 'timestamp'})
        self.assertEqual(json.loads(payload)['event'], 'subscriber_denied')


# ---------------------------------------------------------------------------
# Salida por patente y tarjeta
# ---------------------------------------------------------------------------
class SalidaYTarjetaBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_7S', label='Auto')
        mk = lambda patente, perfil, **kw: FrequentClient.objects.create(  # noqa: E731
            full_name=f'Cliente {patente}', license_plate=patente, vehicle_type=cls.vt, profile_type=perfil, **kw)
        cls.aut_vencido = mk('AUTVENC', AUT, subscription_end=now() - timedelta(days=1), rfid_uid='CARDVENC')
        cls.aut_vigente = mk('AUTVIG', AUT, subscription_end=now() + timedelta(days=5), rfid_uid='CARDVIG')
        cls.aut_sin_fecha = mk('AUTSINF', AUT, rfid_uid='CARDSINF')
        cls.aut_inactivo = mk('AUTINAC', AUT, is_active=False, subscription_end=now() + timedelta(days=5),
                              rfid_uid='CARDINAC')
        cls.frec_vencido = mk('FRECVENC', FREC, subscription_end=now() - timedelta(days=40), rfid_uid='CARDFREC')
        cls.prop = mk('PROPOK', PROP, rfid_uid='CARDPROP')


class SalidaGetActiveSubscribersTest(SalidaYTarjetaBase):
    def test_deja_afuera_al_autorizado_vencido(self):
        patentes = set(Command().get_active_subscribers().values_list('license_plate', flat=True))
        self.assertNotIn('AUTVENC', patentes)
        self.assertNotIn('AUTINAC', patentes)
        self.assertTrue({'AUTVIG', 'AUTSINF', 'FRECVENC', 'PROPOK'} <= patentes)


class TarjetaValidateRfidTest(SalidaYTarjetaBase):
    def setUp(self):
        self.redis = MagicMock()
        p = patch('apps.ticket.api.views._get_redis_client', return_value=self.redis)
        p.start()
        self.addCleanup(p.stop)

    def pasar(self, uid):
        return APIClient().post('/api/ticket/rfid/validate/', {'rfid_uid': uid, 'pedestal': 'SALIDA'}, format='json')

    def test_niega_autorizado_vencido(self):
        r = self.pasar('CARDVENC')
        self.assertEqual(r.status_code, 403)
        self.assertFalse(r.json()['success'])
        self.redis.publish.assert_not_called()

    def test_niega_autorizado_desactivado(self):
        self.assertEqual(self.pasar('CARDINAC').status_code, 403)
        self.redis.publish.assert_not_called()

    def test_abren_vigente_sin_fecha_propietario_y_frecuente_vencido(self):
        for uid in ('CARDVIG', 'CARDSINF', 'CARDPROP', 'CARDFREC'):
            r = self.pasar(uid)
            self.assertEqual(r.status_code, 200, uid)
            self.assertTrue(r.json()['success'], uid)
        self.assertEqual(self.redis.publish.call_count, 4)


# ---------------------------------------------------------------------------
# Alta, edición, lista y admin
# ---------------------------------------------------------------------------
class AltaYEdicionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_7A', label='Auto')
        cls.user = User.objects.create_superuser('cajero7', password='x')
        dia, _ = WorkDay.objects.get_or_create(date=localdate(), defaults={'opened_by': cls.user})
        Shift.objects.create(cashier=cls.user, workday=dia, shift_type='FULL')

    def setUp(self):
        self.client.force_login(self.user)

    def alta(self, **extra):
        datos = {'full_name': 'Empleado', 'license_plate': 'aa123bb', 'vehicle_type': self.vt.id,
                 'profile_type': AUT, **extra}
        return self.client.post(reverse('client.create'), json.dumps(datos), content_type='application/json')

    def test_alta_de_autorizado_sin_fecha_da_error(self):
        r = self.alta()
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], autorizados.MENSAJE_FECHA_OBLIGATORIA)
        self.assertFalse(FrequentClient.objects.exists())

    def test_alta_de_autorizado_con_fecha_guarda_quien_y_cuando(self):
        r = self.alta(subscription_end='2030-01-31')
        self.assertEqual(r.status_code, 201)
        c = FrequentClient.objects.get(license_plate='AA123BB')
        self.assertEqual(c.created_by, self.user)
        self.assertIsNotNone(c.created_at)
        self.assertEqual(c.alta_texto(), f"Alta por cajero7 el {localtime(c.created_at).strftime('%d/%m/%Y')}")
        self.assertTrue(AuditLog.objects.filter(object_id=c.id, action='CREATE').exists())

    def test_alta_de_frecuente_sin_fecha_sigue_permitida(self):
        self.assertEqual(self.alta(profile_type=FREC).status_code, 201)

    def editar(self, cliente, **extra):
        datos = {'full_name': cliente.full_name, 'license_plate': cliente.license_plate,
                 'vehicle_type': self.vt.id, 'profile_type': cliente.profile_type, 'is_active': '1',
                 'subscription_end': '', **extra}
        return self.client.post(reverse('client.edit', args=[cliente.id]), datos)

    def test_edicion_de_autorizado_sin_fecha_da_error(self):
        c = FrequentClient.objects.create(full_name='Viejo', license_plate='OLD111', vehicle_type=self.vt,
                                          profile_type=AUT)
        r = self.editar(c)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], autorizados.MENSAJE_FECHA_OBLIGATORIA)

    def test_pasar_a_autorizado_exige_fecha_y_con_fecha_guarda(self):
        c = FrequentClient.objects.create(full_name='Frec', license_plate='FRE111', vehicle_type=self.vt)
        self.assertEqual(self.editar(c, profile_type=AUT).status_code, 400)
        r = self.editar(c, profile_type=AUT, subscription_end='2030-05-01')
        self.assertEqual(r.status_code, 200)
        c.refresh_from_db()
        self.assertEqual(c.profile_type, AUT)
        self.assertEqual(localtime(c.subscription_end).date().isoformat(), '2030-05-01')
        self.assertTrue(AuditLog.objects.filter(object_id=c.id, action='UPDATE').exists())

    def test_edicion_muestra_alta_y_aviso_sin_fecha(self):
        viejo = FrequentClient.objects.create(full_name='Viejo', license_plate='OLD222', vehicle_type=self.vt,
                                              profile_type=AUT)
        FrequentClient.objects.filter(pk=viejo.pk).update(created_at=None)
        html = self.client.get(reverse('client.edit', args=[viejo.id])).content.decode()
        self.assertIn('Alta sin registrar', html)
        self.assertIn('sin fecha límite', html)

        self.alta(subscription_end='2030-01-31')
        nuevo = FrequentClient.objects.get(license_plate='AA123BB')
        html = self.client.get(reverse('client.edit', args=[nuevo.id])).content.decode()
        self.assertIn('Alta por cajero7 el', html)

    def test_lista_marca_sin_fecha_vencido_y_alta(self):
        FrequentClient.objects.create(full_name='Sin fecha', license_plate='SINF1', vehicle_type=self.vt,
                                      profile_type=AUT)
        FrequentClient.objects.create(full_name='Vencido', license_plate='VENC1', vehicle_type=self.vt,
                                      profile_type=AUT, subscription_end=now() - timedelta(days=1))
        self.alta(subscription_end='2030-01-31')
        r = self.client.get(reverse('client.get_all'), {'profile_type': AUT, 'order_column': 'id'})
        filas = {c['license_plate']: c for c in r.json()['clients']}
        self.assertTrue(filas['SINF1']['autorizado_sin_fecha'])
        self.assertFalse(filas['SINF1']['autorizado_vencido'])
        self.assertTrue(filas['VENC1']['autorizado_vencido'])
        self.assertFalse(filas['AA123BB']['autorizado_sin_fecha'])
        self.assertTrue(filas['AA123BB']['alta_texto'].startswith('Alta por cajero7 el '))

    def test_admin_filtra_por_perfil_y_exige_fecha(self):
        FrequentClient.objects.create(full_name='Prop', license_plate='PROP1', vehicle_type=self.vt,
                                      profile_type=PROP)
        r = self.client.get('/admin/ticket/frequentclient/', {'profile_type__exact': AUT})
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'PROP1')

        cliente = FrequentClient(full_name='X', license_plate='ADM1', vehicle_type=self.vt, profile_type=AUT)
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            cliente.full_clean()


class EventoEntryExpiredTest(TestCase):
    def test_entry_expired_ya_no_cuenta_como_ingreso(self):
        self.assertFalse(FrequentClientEvent(event_type='ENTRY_EXPIRED').is_success)
