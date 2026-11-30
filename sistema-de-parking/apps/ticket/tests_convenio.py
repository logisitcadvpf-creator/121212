"""Página del convenio (ej. una universidad) y aislamiento del rol CONVENIO (#11, incluye #18)."""
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils.timezone import localdate, now
from rest_framework.test import APIClient

from apps.audit.models import AuditLog
from apps.cashier.models import Shift, WorkDay
from apps.settings.models import UserProfile, es_usuario_convenio, puede_anular, puede_control_general
from apps.ticket.helpers.premarcado import premarcar_descuento
from apps.ticket.models import Discount, Tariff, Ticket, VehicleType

MARK = '/api/ticket/convenio/mark/'
UNMARK = '/api/ticket/convenio/unmark/'


def crear_convenio(username='convenio1', discount=None):
    u = User.objects.create_user(username, password='clave-x-123')
    UserProfile.objects.filter(user=u).update(role='CONVENIO', convenio_discount=discount)
    u = User.objects.get(pk=u.pk)
    u.profile.save()  # dispara el signal de grupos con el rol nuevo
    return u


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_C', label='Auto')
        Tariff.objects.create(
            vehicle_type=cls.vt, first_hour_rate=Decimal('1000'), fraction_5min_rate=Decimal('85'),
            daily_rate=Decimal('15000'))
        cls.admin = User.objects.create_superuser('admin', password='x')
        cls.cajero = User.objects.create_user('cajero', password='clave-x-123')
        cls.convenio1 = Discount.objects.create(label='CONVENIO', kind=Discount.KIND_PERCENT, percent=Decimal('33.33'))
        cls.alas = Discount.objects.create(label='ALAS', kind=Discount.KIND_PERCENT, percent=Decimal('10'))
        cls.conv = crear_convenio('convenio1', cls.convenio1)

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def abierto(self, minutos=60, patente='AB123CD', **kw):
        return Ticket.objects.create(license_plate=patente, vehicle_type=self.vt,
                                     entry_time=now() - timedelta(minutes=minutos), **kw)

    def api(self, user=None):
        c = APIClient()
        c.force_login(user or self.conv)
        return c


class RolYGrupoTest(Base):
    def test_rol_convenio_en_grupo_sin_permisos(self):
        grupos = list(self.conv.groups.values_list('name', flat=True))
        self.assertEqual(grupos, ['Convenio'])
        self.assertEqual(Group.objects.get(name='Convenio').permissions.count(), 0)
        self.assertFalse(self.conv.has_perm('ticket.view_ticket'))
        self.assertFalse(self.conv.is_staff)
        self.assertTrue(es_usuario_convenio(self.conv))
        self.assertFalse(es_usuario_convenio(self.cajero))
        self.assertFalse(es_usuario_convenio(self.admin))

    def test_setup_permissions_crea_convenio_sin_permisos(self):
        call_command('setup_permissions_and_groups', stdout=StringIO())
        self.assertEqual(Group.objects.get(name='Convenio').permissions.count(), 0)
        self.assertGreater(Group.objects.get(name='Cajero').permissions.count(), 0)


class PermisosPorRolTest(Base):
    """#18: anular y control general solo para ADMIN y CAJERO (y el superusuario)."""

    def test_convenio_no_anula_aunque_tenga_el_tilde(self):
        UserProfile.objects.filter(user=self.conv).update(can_void_tickets=True, can_general_control=True)
        u = User.objects.get(pk=self.conv.pk)
        self.assertFalse(puede_anular(u))
        self.assertFalse(puede_control_general(u))

    def test_cajero_y_superusuario_siguen_igual(self):
        self.assertTrue(puede_anular(self.cajero))
        self.assertTrue(puede_control_general(self.cajero))
        self.assertTrue(puede_anular(self.admin))
        UserProfile.objects.filter(user=self.cajero).update(can_void_tickets=False)
        self.assertFalse(puede_anular(User.objects.get(pk=self.cajero.pk)))

    def test_convenio_no_puede_anular_por_api(self):
        UserProfile.objects.filter(user=self.conv).update(can_void_tickets=True)
        t = self.abierto()
        r = self.api().post(f'/api/ticket/{t.id}/void/', {'reason': 'DUPLICADO'}, format='json')
        self.assertEqual(r.status_code, 403)
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')


class LoginYSesionTest(Base):
    @override_settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True, SESSION_COOKIE_AGE=1800)
    def test_login_convenio_va_a_su_pagina_con_sesion_de_12_horas(self):
        r = self.client.post('/login', {'user': 'convenio1', 'password': 'clave-x-123'})
        self.assertRedirects(r, '/convenio/', fetch_redirect_response=False)
        s = self.client.session
        self.assertEqual(s.get_expiry_age(), 12 * 3600)
        self.assertFalse(s.get_expire_at_browser_close())
        # La cookie también es persistente (sobrevive al cierre del navegador).
        self.assertEqual(r.cookies['sessionid']['max-age'], 12 * 3600)

    @override_settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True, SESSION_COOKIE_AGE=1800, CONVENIO_SESSION_HORAS=2)
    def test_horas_configurables(self):
        self.client.post('/login', {'user': 'convenio1', 'password': 'clave-x-123'})
        self.assertEqual(self.client.session.get_expiry_age(), 2 * 3600)

    @override_settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True, SESSION_COOKIE_AGE=1800)
    def test_cajero_mantiene_la_sesion_de_siempre(self):
        r = self.client.post('/login', {'user': 'cajero', 'password': 'clave-x-123'})
        self.assertEqual(r.status_code, 302)
        self.assertNotEqual(r['Location'], '/convenio/')
        s = self.client.session
        self.assertEqual(s.get_expiry_age(), 1800)
        self.assertTrue(s.get_expire_at_browser_close())


class AislamientoTest(Base):
    """El convenio no entra a nada fuera de /convenio/ y sus 2 APIs."""

    def setUp(self):
        super().setUp()
        self.ticket = self.abierto()
        self.client.force_login(self.conv)

    def assertBloqueado(self, r, path):
        self.assertIn(r.status_code, (302, 403), f'{path} → {r.status_code}')
        if r.status_code == 302:
            self.assertEqual(r['Location'], '/convenio/', path)

    def test_paginas_redirigen_a_convenio(self):
        t = self.ticket.id
        paginas = ['/', '/profile', '/ticket/panel/', '/ticket/', f'/ticket/finish/{t}', f'/ticket/view/{t}',
                   f'/ticket/edit/{t}', '/ticket/create', '/ticket/client/frequent/', '/ticket/client/authorized/',
                   '/cashier/', '/cashier/shift/history/', '/dashboard/', '/dashboard/reports/',
                   '/dashboard/reports/anulados/', '/settings/', '/settings/users/', '/audit/',
                   '/ticket/self-checkout/', '/entrada-por-hora', '/admin/', '/settings/users/datatable/']
        for p in paginas:
            r = self.client.get(p)
            self.assertBloqueado(r, p)
            self.assertEqual(r.status_code, 302, p)

    def test_apis_dan_403(self):
        t = self.ticket.id
        apis = ['/ticket/api/panel/', '/api/ticket/', f'/api/ticket/{t}/', '/api/ticket/discounts/',
                '/ticket/api/self-checkout/search/?license_plate=AB123CD', '/ticket/api/client/',
                '/cashier/api/shift/status/', '/dashboard/api/kpis/',
                '/api/ticket/vehicle-types/', '/settings/api/barrier/status/']
        for p in apis:
            r = self.client.get(p)
            self.assertEqual(r.status_code, 403, p)
        # Un fetch con Accept JSON a una ruta sin /api/ también recibe 403 (no un HTML)
        r = self.client.get('/settings/users/datatable/', HTTP_ACCEPT='application/json')
        self.assertEqual(r.status_code, 403)

    def test_posts_dan_403_y_no_cambian_nada(self):
        t = self.ticket.id
        c = self.api()
        posts = [
            ('post', f'/api/ticket/{t}/void/', {'reason': 'DUPLICADO'}),
            ('put', f'/api/ticket/{t}/close/', {'payment_method': 'CASH'}),
            ('put', f'/api/ticket/{t}/close-free/', {}),
            ('patch', f'/api/ticket/{t}/', {'license_plate': 'ZZ999ZZ'}),
            ('post', '/api/ticket/discounts/', {'label': 'X', 'kind': 'PERCENT', 'percent': '100'}),
            ('post', '/api/ticket/force-open-barrier/', {}),
            ('post', '/cashier/api/shift/open/', {}),
            ('post', '/settings/api/users/create/', {}),
        ]
        for metodo, p, data in posts:
            r = getattr(c, metodo)(p, data, format='json')
            self.assertEqual(r.status_code, 403, p)
        self.ticket.refresh_from_db()
        self.assertEqual(self.ticket.status, 'OPEN')
        self.assertEqual(self.ticket.license_plate, 'AB123CD')
        self.assertFalse(Discount.objects.filter(label='X').exists())

    def test_permiso_drf_por_defecto(self):
        # Aunque el middleware no estuviera, las APIs comunes de DRF le niegan el acceso.
        from apps.settings.convenio import NoEsUsuarioConvenio
        from rest_framework.settings import api_settings
        self.assertIn(NoEsUsuarioConvenio, api_settings.DEFAULT_PERMISSION_CLASSES)

    def test_puede_usar_su_pagina_y_salir(self):
        self.assertEqual(self.client.get('/convenio/').status_code, 200)
        self.assertEqual(self.client.get('/convenio/marcados/').status_code, 200)
        r = self.client.get('/logout/')
        self.assertEqual(r.status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_cajero_y_admin_no_son_afectados(self):
        c = self.client
        c.force_login(self.cajero)
        self.assertNotEqual(c.get('/ticket/panel/').get('Location'), '/convenio/')
        c.force_login(self.admin)
        self.assertEqual(c.get('/ticket/api/panel/').status_code, 200)
        # La página del convenio no es para ellos
        self.assertRedirects(c.get('/convenio/'), '/', fetch_redirect_response=False)
        self.assertEqual(self.api(self.admin).post(MARK, {'ticket_id': self.ticket.id}, format='json').status_code, 403)
        self.assertEqual(self.api(self.cajero).post(MARK, {'ticket_id': self.ticket.id}, format='json').status_code, 403)

    def test_anonimo_va_al_login(self):
        self.client.logout()
        r = self.client.get('/convenio/')
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r['Location'].startswith('/login'))
        self.assertIn(APIClient().post(MARK, {'ticket_id': self.ticket.id}, format='json').status_code, (401, 403))


class MarcarTest(Base):
    def test_marcar_y_deshacer(self):
        t = self.abierto()
        r = self.api().post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.premarked_discount, self.convenio1)
        self.assertEqual(t.premarked_by, self.conv)
        self.assertTrue(r.json()['ticket']['puede_deshacer'])
        self.assertTrue(AuditLog.objects.filter(user=self.conv, reason__icontains='pre-marcado').exists())

        r = self.api().post(UNMARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertIsNone(t.premarked_discount)
        self.assertTrue(AuditLog.objects.filter(user=self.conv, reason__icontains='quitó').exists())

    def test_marcar_dos_veces_es_idempotente(self):
        t = self.abierto()
        self.api().post(MARK, {'ticket_id': t.id}, format='json')
        r = self.api().post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 200)

    def test_rechaza_ticket_no_abierto(self):
        cerrado = self.abierto(status='CLOSED', exit_time=now())
        anulado = self.abierto(patente='ZZ1', status='ANULADO', exit_time=now())
        for t in (cerrado, anulado):
            r = self.api().post(MARK, {'ticket_id': t.id}, format='json')
            self.assertEqual(r.status_code, 400, t.status)
            t.refresh_from_db()
            self.assertIsNone(t.premarked_discount)

    def test_no_pisa_otro_descuento(self):
        t = self.abierto()
        premarcar_descuento(t, self.alas, self.admin)
        r = self.api().post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 409)
        self.assertIn('ALAS', r.json()['message'])
        t.refresh_from_db()
        self.assertEqual(t.premarked_discount, self.alas)
        # Tampoco lo puede quitar
        r = self.api().post(UNMARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 409)
        t.refresh_from_db()
        self.assertEqual(t.premarked_discount, self.alas)

    def test_no_deshace_si_ya_se_cerro(self):
        t = self.abierto()
        self.api().post(MARK, {'ticket_id': t.id}, format='json')
        Ticket.objects.filter(pk=t.pk).update(status='CLOSED', exit_time=now())
        r = self.api().post(UNMARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 400)
        t.refresh_from_db()
        self.assertEqual(t.premarked_discount, self.convenio1)

    def test_otro_usuario_del_mismo_convenio_puede_deshacer(self):
        otro = crear_convenio('convenio12', self.convenio1)
        t = self.abierto()
        self.api().post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(self.api(otro).post(UNMARK, {'ticket_id': t.id}, format='json').status_code, 200)

    def test_sin_descuento_asignado_error_claro(self):
        sin = crear_convenio('sindesc', None)
        t = self.abierto()
        r = self.api(sin).post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('no tiene un descuento de convenio asignado', r.json()['message'])
        c = self.client
        c.force_login(sin)
        r = c.get('/convenio/')
        self.assertContains(r, 'no tiene un descuento de convenio asignado')
        self.assertNotContains(r, 'convenio-form')

    def test_descuento_inactivo(self):
        Discount.objects.filter(pk=self.convenio1.pk).update(is_active=False)
        r = self.api().post(MARK, {'ticket_id': self.abierto().id}, format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('desactivado', r.json()['message'])

    def test_ticket_inexistente_y_pedido_mal_armado(self):
        self.assertEqual(self.api().post(MARK, {'ticket_id': 999999}, format='json').status_code, 404)
        self.assertEqual(self.api().post(MARK, {}, format='json').status_code, 400)
        self.assertEqual(self.api().post(MARK, {'ticket_id': 'abc'}, format='json').status_code, 400)

    def test_exige_csrf(self):
        t = self.abierto()
        c = APIClient(enforce_csrf_checks=True)
        c.force_login(self.conv)
        r = c.post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 403)
        t.refresh_from_db()
        self.assertIsNone(t.premarked_discount)

    def test_solo_post(self):
        self.assertEqual(self.api().get(MARK).status_code, 405)


class BusquedaTest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.conv)

    def buscar(self, q):
        return self.client.get('/convenio/buscar/', {'q': q})

    def test_numero_completo_y_qr(self):
        t = self.abierto()
        for q in (t.ticket_number, t.ticket_number.lower(), f'  {t.ticket_number} ', f'xx{t.ticket_number}yy'):
            r = self.buscar(q).json()
            self.assertEqual([x['id'] for x in r['results']], [t.id], q)
        datos = self.buscar(t.ticket_number).json()['results'][0]
        self.assertEqual(datos['license_plate'], 'AB123CD')
        self.assertTrue(datos['puede_marcar'])
        self.assertNotIn('total_amount', datos)

    def test_ultimos_digitos_de_hoy(self):
        tickets = [self.abierto(patente=f'P{i}') for i in range(3)]
        t = tickets[1]
        seq = int(t.ticket_number[7:])
        r = self.buscar(str(seq)).json()
        self.assertEqual(r['results'][0]['id'], t.id)
        r = self.buscar(t.ticket_number[1:]).json()  # 10 dígitos sin la T
        self.assertEqual([x['id'] for x in r['results']], [t.id])

    def test_ambiguedad_muestra_opciones(self):
        for i in range(12):
            self.abierto(patente=f'Q{i}')
        # Hay tickets ...0001 y ...0011 (y ...0021 si hubiera): "1" coincide con varios.
        r = self.buscar('1').json()
        self.assertGreater(len(r['results']), 1)
        self.assertTrue(r['results'][0]['ticket_number'].endswith('0001'))
        self.assertLessEqual(len(r['results']), 10)

    def test_ticket_de_ayer_por_digitos_no_aparece(self):
        ayer = Ticket.objects.create(license_plate='AY1', vehicle_type=self.vt,
                                     entry_time=now() - timedelta(days=1, hours=1))
        seq = ayer.ticket_number[7:]
        ids = [x['id'] for x in self.buscar(seq).json()['results']]
        self.assertNotIn(ayer.id, ids)
        # Con el número completo sí aparece (pero no se puede marcar si no está abierto)
        self.assertEqual(self.buscar(ayer.ticket_number).json()['results'][0]['id'], ayer.id)

    def test_invalido_y_vacio(self):
        self.assertEqual(self.buscar('').status_code, 400)
        self.assertEqual(self.buscar('ABC').status_code, 400)
        r = self.buscar('T9901019999').json()
        self.assertEqual(r['results'], [])
        self.assertIn('No se encontró', r['message'])

    def test_muestra_otro_descuento_y_cerrado(self):
        t = self.abierto()
        premarcar_descuento(t, self.alas, self.admin)
        d = self.buscar(t.ticket_number).json()['results'][0]
        self.assertEqual(d['premarked_label'], 'ALAS')
        self.assertFalse(d['premarked_es_mio'])
        self.assertFalse(d['puede_marcar'])
        self.assertFalse(d['puede_deshacer'])

    def test_marcados_hoy(self):
        a, b, c = self.abierto(patente='A1'), self.abierto(patente='B1'), self.abierto(patente='C1')
        self.api().post(MARK, {'ticket_id': a.id}, format='json')
        self.api().post(MARK, {'ticket_id': b.id}, format='json')
        premarcar_descuento(c, self.convenio1, self.admin)  # marcado por otro usuario
        Ticket.objects.filter(pk=b.pk).update(status='CLOSED', exit_time=now())
        r = self.client.get('/convenio/marcados/').json()['results']
        self.assertEqual({x['id'] for x in r}, {a.id, b.id})
        por_id = {x['id']: x for x in r}
        self.assertTrue(por_id[a.id]['puede_deshacer'])
        self.assertFalse(por_id[b.id]['puede_deshacer'])

    def test_pagina_escapa_y_usa_rutas_relativas(self):
        Discount.objects.filter(pk=self.convenio1.pk).update(label='<b>Convenio</b>')
        r = self.client.get('/convenio/')
        self.assertEqual(r.status_code, 200)
        html = r.content.decode()
        self.assertNotIn('<b>Convenio</b>', html)
        self.assertNotIn('http://', html.split('<body>', 1)[1].split('fonts.googleapis')[0])
        self.assertIn('vendors/jsqr/jsQR.js', html)
        self.assertIn('capture="environment"', html)
        self.assertIn('"mark": "/api/ticket/convenio/mark/"', html)


class UsuariosConvenioTest(Base):
    """Alta y edición en Configuración → Usuarios."""

    def datos(self, username, **profile):
        return {
            'username': username, 'email': f'{username}@x.com', 'first_name': 'N', 'last_name': 'A',
            'password': 'Clave-segura-123', 'password_confirm': 'Clave-segura-123',
            'profile': dict({'role': 'CONVENIO', 'is_active': True}, **profile),
        }

    def test_alta_convenio_exige_descuento(self):
        c = self.api(self.admin)
        r = c.post('/settings/api/users/create/', self.datos('conv1'), format='json')
        self.assertEqual(r.status_code, 400)
        self.assertIn('convenio_discount', r.json()['errors'])
        self.assertFalse(User.objects.filter(username='conv1').exists())

    def test_alta_convenio_con_descuento(self):
        c = self.api(self.admin)
        r = c.post('/settings/api/users/create/',
                   self.datos('conv2', convenio_discount=self.convenio1.id, can_void_tickets=True,
                              can_general_control=True), format='json')
        self.assertEqual(r.status_code, 201, r.content)
        u = User.objects.get(username='conv2')
        self.assertEqual(u.profile.role, 'CONVENIO')
        self.assertEqual(u.profile.convenio_discount, self.convenio1)
        self.assertFalse(u.profile.can_void_tickets)
        self.assertFalse(u.profile.can_general_control)
        self.assertEqual(list(u.groups.values_list('name', flat=True)), ['Convenio'])

    def test_alta_con_descuento_inactivo(self):
        Discount.objects.filter(pk=self.alas.pk).update(is_active=False)
        r = self.api(self.admin).post('/settings/api/users/create/',
                                      self.datos('conv3', convenio_discount=self.alas.id), format='json')
        self.assertEqual(r.status_code, 400)

    def test_editar_cajero_a_convenio_y_volver(self):
        c = self.api(self.admin)
        url = f'/settings/api/users/{self.cajero.id}/update/'
        r = c.put(url, {'profile': {'role': 'CONVENIO'}}, format='json')
        self.assertEqual(r.status_code, 400)
        r = c.put(url, {'profile': {'role': 'CONVENIO', 'convenio_discount': self.convenio1.id}}, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        p = UserProfile.objects.get(user=self.cajero)
        self.assertEqual((p.role, p.convenio_discount_id, p.can_void_tickets), ('CONVENIO', self.convenio1.id, False))
        detalle = c.get(f'/settings/api/users/{self.cajero.id}/').json()
        self.assertEqual(detalle['profile']['convenio_discount'], self.convenio1.id)

        r = c.put(url, {'profile': {'role': 'CAJERO', 'can_void_tickets': True, 'convenio_discount': None}},
                  format='json')
        self.assertEqual(r.status_code, 200, r.content)
        p.refresh_from_db()
        self.assertEqual((p.role, p.convenio_discount_id, p.can_void_tickets), ('CAJERO', None, True))
        self.assertEqual(list(self.cajero.groups.values_list('name', flat=True)), ['Cajero'])

    def test_editar_convenio_sin_tocar_descuento_inactivo(self):
        # Si su descuento se desactivó después, editar otros datos no falla.
        Discount.objects.filter(pk=self.convenio1.pk).update(is_active=False)
        r = self.api(self.admin).put(f'/settings/api/users/{self.conv.id}/update/',
                                     {'first_name': 'Nuevo', 'profile': {'role': 'CONVENIO'}}, format='json')
        self.assertEqual(r.status_code, 200, r.content)

    def test_pantalla_usuarios_ofrece_convenio(self):
        self.client.force_login(self.admin)
        Discount.objects.filter(pk=self.alas.pk).update(is_active=False)
        r = self.client.get('/settings/users/')
        self.assertContains(r, 'value="CONVENIO"', count=2)
        self.assertContains(r, f'value="{self.convenio1.id}"', count=2)
        self.assertNotContains(r, f'value="{self.alas.id}">ALAS')
