"""Control general (#6): tildar los tickets presentes y anular el resto."""
import json
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.timezone import localdate, now

from apps.cashier.models import Shift, WorkDay
from apps.settings.models import UserProfile
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.helpers.control_general import hacer_control_general
from apps.ticket.models import ControlGeneral, Ticket, VehicleType


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_A', label='Auto')
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.cajero = User.objects.create_user('cajero', password='x')
        cls.sin_permiso = User.objects.create_user('sinpermiso', password='x')
        UserProfile.objects.update_or_create(user=cls.sin_permiso, defaults={'can_general_control': False})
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
        self.url = reverse('ticket.control')

    def abierto(self, patente='AB123CD', **extra):
        return Ticket.objects.create(license_plate=patente, vehicle_type=self.vt,
                                     entry_time=now() - timedelta(hours=2), **extra)

    def post(self, user, mostrados, presentes):
        self.client.force_login(user)
        return self.client.post(self.url, data=json.dumps({'mostrados': mostrados, 'presentes': presentes}),
                                content_type='application/json')

    def qr(self, minutos_atras):
        creado = now() - timedelta(minutes=minutos_atras)
        return json.dumps({'amount': '1000', 'created_at': creado.isoformat(), 'preference_id': 'P1'})


class AnulacionTest(Base):
    def test_solo_se_anulan_los_no_marcados(self):
        a, b, c = self.abierto('AAA111'), self.abierto('BBB222'), self.abierto('CCC333')
        r = self.post(self.cajero, [a.pk, b.pk, c.pk], [a.pk])
        self.assertEqual(r.status_code, 200, r.content)
        for t in (a, b, c):
            t.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')
        self.assertEqual(b.status, 'ANULADO')
        self.assertEqual(c.status, 'ANULADO')
        control = ControlGeneral.objects.get()
        for t in (b, c):
            self.assertEqual(t.void_reason, 'CONTROL_GENERAL')
            self.assertEqual(t.void_control, control)
            self.assertEqual(t.voided_by, self.cajero)
            self.assertEqual(t.exit_time, t.voided_at)  # sale con tolerancia
        d = r.json()
        self.assertTrue(d['success'])
        self.assertEqual(d['presentes'], 1)
        self.assertEqual(sorted(d['anulados']), sorted([b.ticket_number, c.ticket_number]))
        self.assertEqual(d['no_anulables'], [])
        self.assertEqual(d['panel_url'], reverse('ticket.panel'))

    def test_control_se_crea_con_los_conteos(self):
        tickets = [self.abierto(f'PAT{i:03d}') for i in range(5)]
        ids = [t.pk for t in tickets]
        self.post(self.cajero, ids, ids[:2])
        control = ControlGeneral.objects.get()
        self.assertEqual(control.created_by, self.cajero)
        self.assertEqual(control.total_abiertos, 5)
        self.assertEqual(control.presentes, 2)
        self.assertEqual(control.anulados, 3)
        self.assertEqual(control.tickets_anulados.count(), 3)

    def test_todos_presentes_registra_el_control_sin_anular(self):
        a, b = self.abierto('AAA111'), self.abierto('BBB222')
        r = self.post(self.cajero, [a.pk, b.pk], [a.pk, b.pk])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Ticket.objects.filter(status='OPEN').count(), 2)
        control = ControlGeneral.objects.get()
        self.assertEqual((control.total_abiertos, control.presentes, control.anulados), (2, 2, 0))

    def test_ticket_creado_despues_de_cargar_no_se_toca(self):
        a = self.abierto('AAA111')
        # La página se cargó con [a]; entra otro auto mientras el playero recorre.
        nuevo = self.abierto('NUE999')
        self.post(self.cajero, [a.pk], [])
        a.refresh_from_db()
        nuevo.refresh_from_db()
        self.assertEqual(a.status, 'ANULADO')
        self.assertEqual(nuevo.status, 'OPEN')

    def test_ticket_cobrado_en_el_medio_no_se_toca(self):
        a, b = self.abierto('AAA111'), self.abierto('BBB222')
        # Se cobra b después de cargar la página.
        Ticket.objects.filter(pk=b.pk).update(status='CLOSED', exit_time=now(), total_amount=1500)
        r = self.post(self.cajero, [a.pk, b.pk], [])
        b.refresh_from_db()
        self.assertEqual(b.status, 'CLOSED')
        self.assertEqual(b.total_amount, 1500)
        self.assertIsNone(b.void_control)
        d = r.json()
        self.assertEqual(d['anulados'], [Ticket.objects.get(pk=a.pk).ticket_number])
        self.assertEqual(d['ya_cerrados'], 1)
        control = ControlGeneral.objects.get()
        self.assertEqual((control.total_abiertos, control.anulados), (1, 1))

    def test_ticket_anulado_en_el_medio_no_cambia_su_razon(self):
        a = self.abierto('AAA111')
        ActionsTicket.anular_ticket(a, self.admin, 'DUPLICADO')
        self.post(self.cajero, [a.pk], [])
        a.refresh_from_db()
        self.assertEqual(a.void_reason, 'DUPLICADO')
        self.assertIsNone(a.void_control)

    def test_presente_que_no_estaba_en_la_lista_se_ignora(self):
        a, otro = self.abierto('AAA111'), self.abierto('OTR000')
        self.post(self.cajero, [a.pk], [otro.pk])
        a.refresh_from_db()
        otro.refresh_from_db()
        self.assertEqual(a.status, 'ANULADO')
        self.assertEqual(otro.status, 'OPEN')
        self.assertEqual(ControlGeneral.objects.get().presentes, 0)

    def test_con_qr_en_curso_no_se_anula_y_se_informa(self):
        a, b = self.abierto('AAA111'), self.abierto('QRR222')

        def lrange(clave, *args):
            return [self.qr(5)] if clave == f'selfcheckout:qrs:{b.pk}' else []
        self.redis_autocobro.lrange.side_effect = lrange

        r = self.post(self.cajero, [a.pk, b.pk], [])
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.status, 'ANULADO')
        self.assertEqual(b.status, 'OPEN')
        d = r.json()
        self.assertEqual(d['no_anulables'], [
            {'numero': b.ticket_number, 'patente': 'QRR222', 'motivo': 'pago QR en curso'}])
        control = ControlGeneral.objects.get()
        self.assertEqual((control.total_abiertos, control.presentes, control.anulados), (2, 0, 1))

    def test_deja_auditoria_por_ticket(self):
        from apps.audit.models import AuditLog
        a = self.abierto('AAA111')
        self.post(self.cajero, [a.pk], [])
        log = AuditLog.objects.filter(object_id=a.pk).get()
        self.assertIn('Anulado por control general', log.reason)

    def test_lista_enorme(self):
        tickets = Ticket.objects.bulk_create([
            Ticket(license_plate=f'P{i:05d}', vehicle_type=self.vt, entry_time=now() - timedelta(hours=1),
                   ticket_number=f'TX{i:06d}')
            for i in range(400)
        ])
        ids = [t.pk for t in tickets]
        presentes = ids[::2]
        # GET: la cantidad de consultas no crece con la cantidad de tickets.
        self.client.force_login(self.cajero)
        with CaptureQueriesContext(connection) as q:
            r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertLess(len(q), 30)
        self.assertEqual(r.content.decode().count('class="control-item"'), 400)

        r = self.post(self.cajero, ids, presentes)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(Ticket.objects.filter(status='OPEN').count(), 200)
        self.assertEqual(Ticket.objects.filter(status='ANULADO', void_reason='CONTROL_GENERAL').count(), 200)
        control = ControlGeneral.objects.get()
        self.assertEqual((control.total_abiertos, control.presentes, control.anulados), (400, 200, 200))

    def test_falla_a_mitad_no_deja_nada_a_medias(self):
        a, b = self.abierto('AAA111'), self.abierto('BBB222')
        original = ActionsTicket.anular_ticket
        llamadas = []

        def anular_y_romper(ticket, *args, **kwargs):
            llamadas.append(ticket.pk)
            if len(llamadas) == 2:
                raise RuntimeError('se cortó la base')
            return original(ticket, *args, **kwargs)

        with patch.object(ActionsTicket, 'anular_ticket', side_effect=anular_y_romper):
            with self.assertRaises(RuntimeError):
                hacer_control_general(self.cajero, [a.pk, b.pk], [])
        self.assertEqual(Ticket.objects.filter(status='OPEN').count(), 2)
        self.assertFalse(ControlGeneral.objects.exists())


class PaginaYPermisosTest(Base):
    def test_sin_permiso_403(self):
        a = self.abierto()
        self.client.force_login(self.sin_permiso)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        r = self.post(self.sin_permiso, [a.pk], [])
        self.assertEqual(r.status_code, 403)
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')
        self.assertFalse(ControlGeneral.objects.exists())

    def test_anonimo_va_al_login(self):
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])

    def test_lista_solo_abiertos_sin_tildar_y_con_foto(self):
        con_foto = self.abierto('FOT111')
        con_foto.entry_image.save('entrada.jpg', ContentFile(b'jpg'), save=True)
        self.abierto('SIN222')
        cerrado = self.abierto('CER333')
        Ticket.objects.filter(pk=cerrado.pk).update(status='CLOSED')
        self.client.force_login(self.cajero)
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertIn('FOT111', html)
        self.assertIn('SIN222', html)
        self.assertNotIn('CER333', html)
        self.assertIn(con_foto.entry_image.url, html)
        self.assertIn('Sin foto', html)
        import re
        casillas = re.findall(r'<input type="checkbox" class="form-check-input control-check"[^>]*>', html)
        self.assertEqual(len(casillas), 2)
        self.assertFalse(any('checked' in c for c in casillas))
        self.assertIn('build/js/views/ticket/control/index.js', html)

    def test_patente_se_escapa(self):
        self.abierto('<b>X</b>')
        self.client.force_login(self.cajero)
        html = self.client.get(self.url).content.decode()
        self.assertNotIn('<b>X</b>', html)
        self.assertIn('&lt;b&gt;X&lt;/b&gt;', html)

    def test_datos_invalidos_400(self):
        a = self.abierto()
        self.client.force_login(self.cajero)
        for cuerpo in ('no es json', json.dumps([1, 2]), json.dumps({'mostrados': 'x'}),
                       json.dumps({'mostrados': [a.pk, 'abc']}), json.dumps({'mostrados': []})):
            r = self.client.post(self.url, data=cuerpo, content_type='application/json')
            self.assertEqual(r.status_code, 400, cuerpo)
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')
        self.assertFalse(ControlGeneral.objects.exists())

    def test_post_exige_csrf(self):
        from django.test import Client
        a = self.abierto()
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.cajero)
        r = c.post(self.url, data=json.dumps({'mostrados': [a.pk], 'presentes': []}),
                   content_type='application/json')
        self.assertEqual(r.status_code, 403)
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')

    def test_boton_en_el_panel_segun_permiso(self):
        self.client.force_login(self.cajero)
        self.assertIn(self.url, self.client.get(reverse('ticket.panel')).content.decode())
        self.client.force_login(self.sin_permiso)
        self.assertNotIn(self.url, self.client.get(reverse('ticket.panel')).content.decode())

    def test_admin_muestra_los_tickets_del_control(self):
        a = self.abierto('ADM111')
        self.post(self.cajero, [a.pk], [])
        control = ControlGeneral.objects.get()
        self.client.force_login(self.admin)
        r = self.client.get(reverse('admin:ticket_controlgeneral_change', args=[control.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertIn('ADM111', r.content.decode())
