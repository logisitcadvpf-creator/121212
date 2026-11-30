"""Ticket ANULADO: anulación con razón, salida con tolerancia y permisos por usuario (#4)."""
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase, override_settings
from django.utils.timezone import localdate, now
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.cashier.models import Shift, WorkDay
from apps.settings.models import puede_anular, puede_control_general
from apps.ticket.helpers import salida_real
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.management.commands.auto_exit_barrier import Command
from apps.ticket.models import ControlGeneral, Ticket, VehicleType


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_A', label='Auto')
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.cajero = User.objects.create_user('cajero', password='x')
        dia = WorkDay.objects.create(date=localdate(), opened_by=cls.cajero)
        cls.turno = Shift.objects.create(cashier=cls.cajero, workday=dia, shift_type='FULL')

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        # Redis del autocobro falso: sin QR emitidos salvo que el test los cargue.
        self.redis_autocobro = MagicMock()
        self.redis_autocobro.lrange.return_value = []
        p = patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=self.redis_autocobro)
        p.start()
        self.addCleanup(p.stop)

    def abierto(self, patente='AB123CD', **extra):
        return Ticket.objects.create(license_plate=patente, vehicle_type=self.vt,
                                     entry_time=now() - timedelta(hours=2), **extra)

    def anulado(self, minutos_atras=0, patente='AB123CD'):
        t = self.abierto(patente)
        res = ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')
        self.assertTrue(res['success'], res)
        if minutos_atras:
            momento = now() - timedelta(minutes=minutos_atras)
            Ticket.objects.filter(pk=t.pk).update(voided_at=momento, exit_time=momento)
        t.refresh_from_db()
        return t

    def api(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c


class AnularTest(Base):
    def test_anular_completa_todos_los_campos(self):
        t = self.abierto(payment_method='CASH')
        control = ControlGeneral.objects.create(created_by=self.cajero, total_abiertos=1)
        res = ActionsTicket.anular_ticket(t, self.cajero, 'ABONADO_CON_TICKET', note='tenía abono', control=control)
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')
        self.assertIsNotNone(t.voided_at)
        self.assertEqual(t.exit_time, t.voided_at)
        self.assertEqual(t.voided_by, self.cajero)
        self.assertEqual(t.void_reason, 'ABONADO_CON_TICKET')
        self.assertEqual(t.void_note, 'tenía abono')
        self.assertEqual(t.void_control, control)
        self.assertEqual(t.total_amount, Decimal('0'))
        self.assertIsNone(t.payment_method)
        self.assertEqual(t.shift, self.turno)

    def test_anular_escribe_auditoria(self):
        t = self.abierto()
        ActionsTicket.anular_ticket(t, self.cajero, 'ENTRO_Y_SALIO')
        log = AuditLog.objects.get(content_type=ContentType.objects.get_for_model(Ticket), object_id=t.pk)
        self.assertEqual(log.user, self.cajero)
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('Entró y salió', log.reason)
        self.assertEqual(log.changes['status']['new'], 'ANULADO')

    def test_sin_turno_abierto_anula_igual_sin_turno(self):
        t = self.abierto()
        res = ActionsTicket.anular_ticket(t, self.admin, 'DUPLICADO')
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertIsNone(t.shift)

    def test_otro_sin_nota_falla(self):
        t = self.abierto()
        for nota in ('', '   '):
            res = ActionsTicket.anular_ticket(t, self.cajero, 'OTRO', note=nota)
            self.assertFalse(res['success'])
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertTrue(ActionsTicket.anular_ticket(t, self.cajero, 'OTRO', note='se fue sin pagar')['success'])

    def test_razon_invalida_falla(self):
        t = self.abierto()
        self.assertFalse(ActionsTicket.anular_ticket(t, self.cajero, 'CUALQUIERA')['success'])
        self.assertFalse(ActionsTicket.anular_ticket(t, self.cajero, None)['success'])

    def test_cerrado_o_anulado_no_se_puede_anular(self):
        cerrado = Ticket.objects.create(license_plate='CC111CC', vehicle_type=self.vt, status='CLOSED',
                                        total_amount=1000, payment_method='CASH', exit_time=now())
        self.assertFalse(ActionsTicket.anular_ticket(cerrado, self.cajero, 'DUPLICADO')['success'])
        anulado = self.anulado()
        self.assertFalse(ActionsTicket.anular_ticket(anulado, self.cajero, 'DUPLICADO')['success'])

    def test_un_anulado_no_se_cobra(self):
        t = self.anulado()
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero)
        self.assertFalse(res['success'])
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')

    def test_reabrir_limpia_la_anulacion(self):
        t = self.anulado()
        self.assertTrue(ActionsTicket.reabrir_ticket(t.id)['success'])
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertIsNone(t.voided_at)
        self.assertIsNone(t.voided_by)
        self.assertIsNone(t.void_reason)
        self.assertEqual(t.void_note, '')
        self.assertIsNone(t.void_control)
        self.assertIsNone(t.exit_time)


class TotalesTest(Base):
    def test_totales_del_turno_no_cambian(self):
        Ticket.objects.create(license_plate='PP111PP', vehicle_type=self.vt, status='CLOSED', shift=self.turno,
                              total_amount=Decimal('1500'), payment_method='CASH', exit_time=now())
        t = self.abierto()
        recaudado = self.turno.get_total_collected()
        cantidad = self.turno.get_total_tickets()
        efectivo = self.turno.get_total_cash_collected()
        ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')
        t.refresh_from_db()
        self.assertEqual(t.shift, self.turno)
        self.assertEqual(self.turno.get_total_collected(), recaudado)
        self.assertEqual(self.turno.get_total_tickets(), cantidad)
        self.assertEqual(self.turno.get_total_cash_collected(), efectivo)


class PermisosTest(Base):
    def test_por_defecto_puede(self):
        self.assertTrue(self.cajero.profile.can_void_tickets)
        self.assertTrue(self.cajero.profile.can_general_control)
        self.assertTrue(puede_anular(self.cajero))
        self.assertTrue(puede_control_general(self.cajero))

    def test_superusuario_siempre_puede(self):
        from apps.settings.models import UserProfile
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={'can_void_tickets': False, 'can_general_control': False})
        admin = User.objects.get(pk=self.admin.pk)
        self.assertTrue(puede_anular(admin))
        self.assertTrue(puede_control_general(admin))

    def test_sin_permiso(self):
        p = self.cajero.profile
        p.can_void_tickets = False
        p.can_general_control = False
        p.save()
        u = User.objects.get(pk=self.cajero.pk)
        self.assertFalse(puede_anular(u))
        self.assertFalse(puede_control_general(u))

    def test_anonimo_no_puede(self):
        self.assertFalse(puede_anular(None))


class ApiAnularTest(Base):
    def url(self, t):
        return f'/api/ticket/{t.pk}/void/'

    def test_anula(self):
        t = self.abierto()
        r = self.api(self.cajero).post(self.url(t), {'reason': 'DUPLICADO', 'note': ''}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['ticket']['status'], 'ANULADO')
        t.refresh_from_db()
        self.assertEqual(t.voided_by, self.cajero)

    def test_sin_permiso_403(self):
        p = self.cajero.profile
        p.can_void_tickets = False
        p.save()
        t = self.abierto()
        r = self.api(User.objects.get(pk=self.cajero.pk)).post(self.url(t), {'reason': 'DUPLICADO'}, format='json')
        self.assertEqual(r.status_code, 403)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')

    def test_sin_login_rechaza(self):
        t = self.abierto()
        r = APIClient().post(self.url(t), {'reason': 'DUPLICADO'}, format='json')
        self.assertIn(r.status_code, (401, 403))

    def test_razon_invalida_400(self):
        t = self.abierto()
        r = self.api(self.cajero).post(self.url(t), {'reason': 'NADA'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_otro_sin_nota_400(self):
        t = self.abierto()
        r = self.api(self.cajero).post(self.url(t), {'reason': 'OTRO'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_no_abierto_400(self):
        t = self.anulado()
        r = self.api(self.cajero).post(self.url(t), {'reason': 'DUPLICADO'}, format='json')
        self.assertEqual(r.status_code, 400)

    def test_no_existe_404(self):
        r = self.api(self.cajero).post('/api/ticket/999999/void/', {'reason': 'DUPLICADO'}, format='json')
        self.assertEqual(r.status_code, 404)


@override_settings(SALIDA_TOLERANCIA_MINUTOS=15)
class SalidaQRTest(Base):
    def salir(self, t):
        with patch('apps.ticket.api.views.get_redis'), patch.object(salida_real, 'guardar_foto'), \
                self.captureOnCommitCallbacks(execute=True):
            return APIClient().post('/api/ticket/qr/exit/', {'ticket_number': t.ticket_number}, format='json')

    def test_dentro_de_la_tolerancia_sale(self):
        t = self.anulado(minutos_atras=5)
        self.assertFalse(t.tolerancia_vencida())
        r = self.salir(t)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()['barrier_opened'])

    def test_despues_de_la_tolerancia_no_sale(self):
        t = self.anulado(minutos_atras=20)
        self.assertTrue(t.tolerancia_vencida())
        r = self.salir(t)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'Tolerancia vencida')

    @override_settings(SALIDA_TOLERANCIA_MINUTOS=30)
    def test_respeta_la_configuracion(self):
        t = self.anulado(minutos_atras=20)
        self.assertEqual(self.salir(t).status_code, 200)

    def test_abierto_no_sale(self):
        t = self.abierto()
        r = self.salir(t)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()['error'], 'Ticket no pagado')

    def test_salida_por_qr_del_pedestal_acepta_anulado(self):
        t = self.anulado()
        with patch('apps.ticket.api.views.get_redis'):
            r = APIClient().post('/api/ticket/rfid/subscriber-exit/', {'rfid_uid': t.ticket_number}, format='json')
        self.assertEqual(r.status_code, 200, r.content)


@override_settings(SALIDA_TOLERANCIA_MINUTOS=15)
class SalidaPatenteTest(Base):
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

    def setUp(self):
        super().setUp()
        # close_old_connections cerraría la conexión de la transacción del test.
        p = patch('apps.ticket.management.commands.auto_exit_barrier.close_old_connections')
        p.start()
        self.addCleanup(p.stop)

    def deteccion(self, patente):
        import json
        return json.dumps({'camera_name': 'Camara Salida', 'tipo_deteccion': 'plate',
                           'deteccion': patente, 'timestamp': now().isoformat(), 'is_average': True})

    def test_abre_para_un_anulado_dentro_de_la_ventana(self):
        t = self.anulado(minutos_atras=5, patente='AA111BB')
        cmd = self.comando()
        self.assertIn(t, list(cmd.get_recent_closed_tickets()))
        with patch.object(Command, 'is_ticket_already_used', return_value=False), \
                patch.object(salida_real, 'guardar_foto'), self.captureOnCommitCallbacks(execute=True):
            cmd.process_ocr_detection(self.deteccion('AA111BB'))
        comandos = [c for c in cmd.redis_client.publish.call_args_list if c.args[0] == 'barrier:command']
        self.assertEqual(len(comandos), 1)
        t.refresh_from_db()
        self.assertIsNotNone(t.gate_exit_time)

    def test_fuera_de_la_ventana_no_abre(self):
        t = self.anulado(minutos_atras=20, patente='AA111BB')
        cmd = self.comando()
        self.assertNotIn(t, list(cmd.get_recent_closed_tickets()))
        with patch.object(Command, 'is_ticket_already_used', return_value=False):
            cmd.process_ocr_detection(self.deteccion('AA111BB'))
        comandos = [c for c in cmd.redis_client.publish.call_args_list if c.args[0] == 'barrier:command']
        self.assertEqual(comandos, [])


@override_settings(SALIDA_TOLERANCIA_MINUTOS=15)
class OtrosLugaresTest(Base):
    def test_autocobro_no_cobra_un_anulado(self):
        t = self.anulado()
        with override_settings(PEDESTAL_ALLOWED_IPS=['*']):
            r = self.client.get('/ticket/api/self-checkout/search/', {'license_plate': t.ticket_number})
        self.assertEqual(r.status_code, 200, r.content)
        datos = r.json()['ticket']
        self.assertEqual(datos['status'], 'ANULADO')
        self.assertTrue(datos['voided'])
        self.assertFalse(datos['tolerance_expired'])
        self.assertEqual(datos['message'], 'Ticket anulado, puede salir.')
        self.assertNotIn('total_amount', datos)

    def test_impresion_dice_anulado(self):
        from apps.ticket.escpos_printer import generate_ticket_escpos
        t = self.anulado()
        datos = generate_ticket_escpos(t, compact=True)
        self.assertIn(b'ANULADO', datos)

    def test_panel_muestra_anulados_de_las_ultimas_24h(self):
        t = self.anulado()
        viejo = self.anulado(patente='ZZ999ZZ')
        hace_dos_dias = now() - timedelta(days=2)
        Ticket.objects.filter(pk=viejo.pk).update(voided_at=hace_dos_dias, exit_time=hace_dos_dias)
        self.client.force_login(self.admin)
        r = self.client.get('/ticket/api/panel/')
        self.assertEqual(r.status_code, 200, r.content[:300])
        filas = {f['id']: f for f in r.json()['data'] if f.get('row_type') == 'ticket'}
        self.assertIn(t.id, filas)
        self.assertNotIn(viejo.id, filas)
        self.assertEqual(filas[t.id]['state'], 'ANULADO')
        self.assertEqual(filas[t.id]['state_label'], 'Anulado')
        self.assertEqual(filas[t.id]['void_reason_label'], 'Ticket duplicado')

    def test_limpieza_de_imagenes_incluye_anulados(self):
        from django.core.files.base import ContentFile
        from apps.settings.models import ImageCleanupSettings
        from apps.ticket.tasks import cleanup_old_ticket_images
        t = self.anulado()
        t.entry_image.save('e.jpg', ContentFile(b'x'), save=True)
        viejo = now() - timedelta(days=400)
        Ticket.objects.filter(pk=t.pk).update(voided_at=viejo, exit_time=viejo)
        cfg = ImageCleanupSettings.load()
        cfg.is_enabled = True
        cfg.retention_days = 30
        cfg.save()
        cleanup_old_ticket_images()
        t.refresh_from_db()
        self.assertFalse(t.entry_image)


class UsuariosPermisosTest(Base):
    """Los checkboxes de Configuración → Usuarios guardan los permisos."""
    def test_alta_y_edicion_guardan_los_permisos(self):
        c = self.api(self.admin)
        r = c.post('/settings/api/users/create/', {
            'username': 'nuevo', 'email': 'nuevo@example.com', 'first_name': 'N', 'last_name': 'U',
            'password': 'Clave-Segura-123', 'password_confirm': 'Clave-Segura-123',
            'profile': {'role': 'CAJERO', 'phone_number': '', 'is_active': True,
                        'can_void_tickets': False, 'can_general_control': True},
        }, format='json')
        self.assertEqual(r.status_code, 201, r.content)
        u = User.objects.get(username='nuevo')
        self.assertFalse(u.profile.can_void_tickets)
        self.assertTrue(u.profile.can_general_control)

        r = c.put(f'/settings/api/users/{u.pk}/update/', {
            'username': 'nuevo', 'email': 'nuevo@example.com', 'first_name': 'N', 'last_name': 'U',
            'profile': {'role': 'CAJERO', 'phone_number': '', 'is_active': True,
                        'can_void_tickets': True, 'can_general_control': False},
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        u.profile.refresh_from_db()
        self.assertTrue(u.profile.can_void_tickets)
        self.assertFalse(u.profile.can_general_control)

        r = c.get(f'/settings/api/users/{u.pk}/')
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn('can_void_tickets', r.json()['profile'])


class QREnCursoTest(Base):
    """No se anula un ticket con un pago QR del autocobro en curso (pago sin factura)."""
    def qr(self, minutos_atras):
        import json
        creado = now() - timedelta(minutes=minutos_atras)
        return json.dumps({'amount': '1000', 'created_at': creado.isoformat(), 'preference_id': 'P1'})

    def test_con_qr_pendiente_no_anula(self):
        t = self.abierto()
        self.redis_autocobro.lrange.return_value = [self.qr(5)]
        res = ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')
        self.assertFalse(res['success'])
        self.assertEqual(res['message'], 'Hay un pago con QR en curso en el autocobro para este ticket. '
                                         'Esperá a que termine o venza.')
        self.redis_autocobro.lrange.assert_called_with(f'selfcheckout:qrs:{t.pk}', 0, -1)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')

    def test_por_api_devuelve_400(self):
        t = self.abierto()
        self.redis_autocobro.lrange.return_value = [self.qr(5)]
        r = self.api(self.cajero).post(f'/api/ticket/{t.pk}/void/', {'reason': 'DUPLICADO'}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('QR en curso', r.json()['error'])

    def test_sin_qr_anula(self):
        t = self.abierto()
        self.assertTrue(ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')['success'])

    def test_con_qr_vencido_anula(self):
        t = self.abierto()
        self.redis_autocobro.lrange.return_value = [self.qr(45)]
        self.assertTrue(ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')['success'])

    def test_si_redis_no_responde_anula_igual(self):
        t = self.abierto()
        self.redis_autocobro.lrange.side_effect = ConnectionError('redis caído')
        with self.assertLogs('apps', level='WARNING') as logs:
            res = ActionsTicket.anular_ticket(t, self.cajero, 'DUPLICADO')
        self.assertTrue(res['success'], res)
        self.assertTrue(any('QR en curso' in linea for linea in logs.output))


class QAComplementosTest(Base):
    """Casos agregados por QA (#4): CSRF, admin y totales de la jornada."""

    def test_api_anular_exige_csrf_con_sesion(self):
        from django.test import Client
        t = self.abierto()
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.cajero)
        r = c.post(f'/api/ticket/{t.pk}/void/', {'reason': 'DUPLICADO'}, content_type='application/json')
        self.assertEqual(r.status_code, 403)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')

    def test_admin_de_tickets(self):
        from django.contrib import admin as django_admin
        ta = django_admin.site._registry[Ticket]
        for campo in ('voided_at', 'voided_by', 'void_reason'):
            self.assertIn(campo, ta.list_display)
        for campo in ('status', 'voided_by', 'void_reason'):
            self.assertIn(campo, ta.list_filter)
        self.assertTrue(ta.date_hierarchy)
        self.assertIn(ControlGeneral, django_admin.site._registry)

    def test_estado_y_razones(self):
        self.assertIn(('ANULADO', 'Anulado'), Ticket.TICKET_STATUS)
        self.assertEqual([c for c, _ in Ticket.VOID_REASON_CHOICES], [
            'ABONADO_CON_TICKET', 'DUPLICADO', 'AUTORIZADO_VENCIDO', 'INVITADO_PROPIETARIO',
            'CAMBIO_AUTO', 'ENTRO_Y_SALIO', 'CONTROL_GENERAL', 'OTRO'])

    def test_totales_de_la_jornada_no_cambian(self):
        Ticket.objects.create(license_plate='PP222PP', vehicle_type=self.vt, status='CLOSED', shift=self.turno,
                              total_amount=Decimal('2000'), payment_method='CASH', exit_time=now())
        t = self.abierto()
        dia = self.turno.workday
        recaudado = dia.get_total_collected()
        efectivo = dia.get_total_cash_collected()
        cantidad = dia.get_total_tickets()
        ActionsTicket.anular_ticket(t, self.cajero, 'ENTRO_Y_SALIO')
        self.assertEqual(dia.get_total_collected(), recaudado)
        self.assertEqual(dia.get_total_cash_collected(), efectivo)
        self.assertEqual(dia.get_total_tickets(), cantidad)


class VistaYEdicionAnuladoTest(Base):
    """Ver ticket muestra el anulado (razón, nota, quién y cuándo) y editar no lo cambia de estado."""

    def ver(self, t):
        self.client.force_login(self.admin)
        r = self.client.get(f'/ticket/view/{t.pk}')
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def test_vista_muestra_anulado_razon_y_usuario(self):
        t = self.abierto()
        ActionsTicket.anular_ticket(t, self.cajero, 'ABONADO_CON_TICKET', note='<b>tenía abono</b>')
        t.refresh_from_db()
        html = self.ver(t)
        self.assertIn('<option value="3" selected>Anulado</option>', html)
        self.assertIn('id="ticket-anulado"', html)
        self.assertIn('Abonado que sacó ticket', html)
        self.assertIn('por cajero', html)
        self.assertIn(t.ticket_number, html)
        # La nota va escapada (nada de |safe).
        self.assertIn('&lt;b&gt;tenía abono&lt;/b&gt;', html)
        self.assertNotIn('<b>tenía abono</b>', html)
        # Un anulado no se manda a cerrar/cobrar.
        self.assertNotIn(f'/ticket/finish/{t.pk}"', html.split('card-footer')[-1])

    def test_vista_control_general(self):
        t = self.abierto()
        control = ControlGeneral.objects.create(created_by=self.cajero)
        ActionsTicket.anular_ticket(t, self.cajero, 'CONTROL_GENERAL', control=control)
        html = self.ver(t)
        self.assertIn('Anulado por control general', html)

    def test_vista_abierto_sin_bloque_anulado(self):
        html = self.ver(self.abierto())
        self.assertNotIn('id="ticket-anulado"', html)
        self.assertNotIn('<option value="3" selected>', html)

    def test_edit_muestra_anulado(self):
        self.client.force_login(self.admin)
        t = self.anulado()
        html = self.client.get(f'/ticket/edit/{t.pk}').content.decode()
        self.assertIn('<option value="ANULADO" selected>Anulado</option>', html)
        html = self.client.get(f'/ticket/edit/{self.abierto("ZZ999ZZ").pk}').content.decode()
        self.assertIn('<option value="ANULADO" disabled>Anulado</option>', html)

    def test_patch_status_anulado_a_mano_400(self):
        t = self.abierto()
        r = self.api(self.admin).patch(f'/api/ticket/{t.pk}/', {'status': 'ANULADO', 'reason': 'lo anulo a mano'},
                                       format='json')
        self.assertEqual(r.status_code, 400, r.content)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertIsNone(t.voided_at)

    def test_patch_desanular_a_mano_400(self):
        t = self.anulado()
        r = self.api(self.admin).patch(f'/api/ticket/{t.pk}/', {'status': 'OPEN', 'reason': 'lo reabro a mano'},
                                       format='json')
        self.assertEqual(r.status_code, 400, r.content)
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')

    def test_editar_anulado_sin_status_lo_deja_anulado(self):
        t = self.anulado()
        r = self.api(self.admin).patch(f'/api/ticket/{t.pk}/', {'license_plate': 'XY987ZW', 'reason': 'patente mal leída'},
                                       format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')
        self.assertEqual(t.license_plate, 'XY987ZW')
        self.assertEqual(t.void_reason, 'DUPLICADO')


class QACobroDeAnuladoTest(Base):
    """QA (#4): un anulado no se cobra por ningún camino y la edición normal sigue andando."""

    def setUp(self):
        super().setUp()
        # El admin con turno abierto: así el 400 viene de "anulado" y no de "sin turno".
        Shift.objects.create(cashier=self.admin, workday=self.turno.workday, shift_type='FULL')

    def test_api_close_de_un_anulado_400(self):
        """El finish (Cerrar Ticket) cobra con PUT /close/: con un anulado rechaza."""
        t = self.anulado()
        r = self.api(self.admin).put(f'/api/ticket/{t.pk}/close/', {'payment_method': 'CASH'}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn('anulado', r.content.decode().lower())
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')
        self.assertEqual(t.total_amount, Decimal('0'))
        self.assertIsNone(t.payment_method)

    def test_api_close_free_de_un_anulado_400(self):
        t = self.anulado()
        r = self.api(self.admin).put(f'/api/ticket/{t.pk}/close-free/', {}, format='json')
        self.assertEqual(r.status_code, 400, r.content)
        t.refresh_from_db()
        self.assertEqual(t.status, 'ANULADO')

    def test_patch_normal_de_un_abierto_sigue_andando(self):
        t = self.abierto()
        r = self.api(self.admin).patch(f'/api/ticket/{t.pk}/', {'status': 'OPEN', 'license_plate': 'QA123QA',
                                                               'reason': 'corrijo patente'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual((t.status, t.license_plate), ('OPEN', 'QA123QA'))

    def test_patch_cerrado_sin_tocar_status_sigue_andando(self):
        t = Ticket.objects.create(license_plate='CC111CC', vehicle_type=self.vt, status='CLOSED',
                                  total_amount=Decimal('100'), payment_method='CASH', exit_time=now())
        r = self.api(self.admin).patch(f'/api/ticket/{t.pk}/', {'status': 'CLOSED', 'license_plate': 'CC222CC',
                                                               'reason': 'corrijo patente'}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual((t.status, t.license_plate, t.total_amount), ('CLOSED', 'CC222CC', Decimal('100')))
