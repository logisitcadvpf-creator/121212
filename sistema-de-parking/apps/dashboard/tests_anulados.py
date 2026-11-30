"""Página "Tickets anulados" en Reportes, anulación desde el panel y pantallas que
no deben tratar un ANULADO como abierto (#5, #19)."""
import io
import shutil
import tempfile
from datetime import timedelta
from unittest.mock import MagicMock, patch

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.utils.timezone import localdate, localtime, now

from apps.cashier.models import Shift, WorkDay
from apps.settings.models import UserProfile
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.models import Ticket, VehicleType

URL = '/dashboard/reports/anulados/'


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_A', label='Auto')
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.staff = User.objects.create_user('jefa', password='x', is_staff=True, first_name='Ana', last_name='Jefa')
        cls.cajero = User.objects.create_user('cajero', password='x')
        cls.cajero2 = User.objects.create_user('cajero2', password='x')
        dia = WorkDay.objects.create(date=localdate(), opened_by=cls.cajero)
        cls.turno = Shift.objects.create(cashier=cls.cajero, workday=dia, shift_type='FULL')

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        # Redis del autocobro falso: sin QR en curso.
        self.redis_autocobro = MagicMock()
        self.redis_autocobro.lrange.return_value = []
        p = patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=self.redis_autocobro)
        p.start()
        self.addCleanup(p.stop)

    def abierto(self, patente='AB123CD'):
        return Ticket.objects.create(license_plate=patente, vehicle_type=self.vt,
                                     entry_time=now() - timedelta(hours=2))

    def anulado(self, user, razon='DUPLICADO', nota='', patente='AB123CD', dias_atras=0):
        t = self.abierto(patente)
        res = ActionsTicket.anular_ticket(t, user, razon, note=nota)
        self.assertTrue(res['success'], res)
        if dias_atras:
            momento = now() - timedelta(days=dias_atras)
            Ticket.objects.filter(pk=t.pk).update(voided_at=momento, exit_time=momento)
        t.refresh_from_db()
        return t


class PaginaAnuladosPermisosTest(Base):
    def test_anonimo_va_al_login(self):
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])

    def test_no_staff_403(self):
        self.client.force_login(self.cajero)
        self.assertEqual(self.client.get(URL).status_code, 403)
        self.assertEqual(self.client.get(URL + '?format=xlsx').status_code, 403)

    def test_staff_y_superusuario_entran(self):
        for u in (self.staff, self.admin):
            self.client.force_login(u)
            self.assertEqual(self.client.get(URL).status_code, 200, u.username)

    def test_tarjeta_en_reportes_solo_para_staff(self):
        self.client.force_login(self.staff)
        r = self.client.get('/dashboard/reports/')
        self.assertContains(r, 'id="card-tickets-anulados"')
        self.client.force_login(self.cajero)
        r = self.client.get('/dashboard/reports/')
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'id="card-tickets-anulados"')


class PaginaAnuladosFiltrosTest(Base):
    def setUp(self):
        super().setUp()
        self.t1 = self.anulado(self.cajero, 'DUPLICADO', patente='AAA111')
        self.t2 = self.anulado(self.cajero, 'ENTRO_Y_SALIO', patente='BBB222')
        self.t3 = self.anulado(self.cajero2, 'OTRO', nota='<b>se fue</b>', patente='CCC333')
        self.viejo = self.anulado(self.cajero2, 'DUPLICADO', patente='OLD999', dias_atras=60)
        self.abierto_ = self.abierto('OPEN000')
        self.client.force_login(self.staff)

    def ids(self, r):
        return {t.id for t in r.context['tickets']}

    def conteo(self, r):
        return {f['nombre']: f['cantidad'] for f in r.context['conteo_por_usuario']}

    def test_por_defecto_ultimos_30_dias_y_solo_anulados(self):
        r = self.client.get(URL)
        self.assertEqual(self.ids(r), {self.t1.id, self.t2.id, self.t3.id})
        self.assertEqual(r.context['total'], 3)
        self.assertEqual(self.conteo(r), {'cajero': 2, 'cajero2': 1})

    def test_fechas_vacias_muestran_todo(self):
        r = self.client.get(URL, {'desde': '', 'hasta': ''})
        self.assertEqual(self.ids(r), {self.t1.id, self.t2.id, self.t3.id, self.viejo.id})
        self.assertEqual(self.conteo(r), {'cajero': 2, 'cajero2': 2})

    def test_filtro_por_fecha(self):
        dia = localtime(now() - timedelta(days=60)).date().isoformat()
        r = self.client.get(URL, {'desde': dia, 'hasta': dia})
        self.assertEqual(self.ids(r), {self.viejo.id})

    def test_filtro_por_usuario(self):
        r = self.client.get(URL, {'usuario': self.cajero2.id, 'desde': '', 'hasta': ''})
        self.assertEqual(self.ids(r), {self.t3.id, self.viejo.id})
        self.assertEqual(self.conteo(r), {'cajero2': 2})

    def test_filtro_por_razon(self):
        r = self.client.get(URL, {'razon': 'DUPLICADO', 'desde': '', 'hasta': ''})
        self.assertEqual(self.ids(r), {self.t1.id, self.viejo.id})
        self.assertEqual(self.conteo(r), {'cajero': 1, 'cajero2': 1})

    def test_razon_invalida_se_ignora(self):
        r = self.client.get(URL, {'razon': 'NADA'})
        self.assertEqual(r.context['total'], 3)

    def test_tabla_muestra_datos_y_escapa_la_nota(self):
        r = self.client.get(URL)
        html = r.content.decode()
        self.assertIn(self.t3.ticket_number, html)
        self.assertIn('CCC333', html)
        self.assertIn('Entró y salió', html)
        self.assertIn('&lt;b&gt;se fue&lt;/b&gt;', html)
        self.assertNotIn('<b>se fue</b>', html)

    def test_nombre_completo_en_el_conteo(self):
        self.anulado(self.staff, 'DUPLICADO', patente='DDD444')
        r = self.client.get(URL, {'usuario': self.staff.id})
        self.assertEqual(self.conteo(r), {'Ana Jefa': 1})

    def test_excel_respeta_filtros(self):
        r = self.client.get(URL, {'usuario': self.cajero.id, 'format': 'xlsx'})
        self.assertEqual(r.status_code, 200)
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        filas = list(ws.iter_rows(values_only=True))
        self.assertEqual(filas[0][:3], ('Ticket', 'Patente', 'Ingreso'))
        self.assertEqual({f[1] for f in filas[1:]}, {'AAA111', 'BBB222'})


class PanelPermisosTest(Base):
    def test_contexto_del_panel_segun_perfil(self):
        self.client.force_login(self.cajero)
        r = self.client.get('/ticket/panel/')
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context['can_void'])
        self.assertContains(r, 'const CAN_VOID                        = true')

        p = self.cajero.profile
        p.can_void_tickets = False
        p.can_general_control = False
        p.save()
        r = self.client.get('/ticket/panel/')
        self.assertFalse(r.context['can_void'])
        self.assertFalse(r.context['can_control'])
        self.assertContains(r, 'const CAN_VOID                        = false')
        self.assertContains(r, 'const CAN_CONTROL                     = false')

    def test_superusuario_siempre_puede(self):
        UserProfile.objects.update_or_create(
            user=self.admin, defaults={'can_void_tickets': False, 'can_general_control': False})
        self.client.force_login(User.objects.get(pk=self.admin.pk))
        r = self.client.get('/ticket/panel/')
        self.assertTrue(r.context['can_void'])
        self.assertTrue(r.context['can_control'])

    def test_razones_del_modal_sin_control_general(self):
        self.client.force_login(self.cajero)
        r = self.client.get('/ticket/panel/')
        valores = [x['value'] for x in r.context['void_reasons']]
        self.assertEqual(len(valores), 7)
        self.assertNotIn('CONTROL_GENERAL', valores)
        self.assertIn('OTRO', valores)
        etiquetas = dict(Ticket.VOID_REASON_CHOICES)
        for x in r.context['void_reasons']:
            self.assertEqual(x['label'], etiquetas[x['value']])
        self.assertContains(r, 'id="void-reasons"')


class FinishAnuladoTest(Base):
    def test_finish_de_un_anulado_no_muestra_el_formulario_de_cobro(self):
        t = self.anulado(self.cajero, 'OTRO', nota='<script>x</script>')
        self.client.force_login(self.cajero)
        r = self.client.get(f'/ticket/finish/{t.id}')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Ticket anulado')
        self.assertContains(r, 'id="ticket-anulado"')
        self.assertNotContains(r, 'id="ticket-close"')
        self.assertNotContains(r, '<script>x</script>')
        self.assertContains(r, '&lt;script&gt;x&lt;/script&gt;')

    def test_finish_de_un_abierto_sigue_con_el_formulario(self):
        t = self.abierto()
        self.client.force_login(self.cajero)
        r = self.client.get(f'/ticket/finish/{t.id}')
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="ticket-close"')
        self.assertNotContains(r, 'id="ticket-anulado"')
