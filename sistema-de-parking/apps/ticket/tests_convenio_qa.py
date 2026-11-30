"""QA del convenio Convenio (#11, incluye #18): el middleware no toca a nadie más.

Complementa tests_convenio.py:
- Recorre TODAS las URL del proyecto y verifica que ConvenioAislamientoMiddleware
  deja pasar sin cambios a anónimos, cajeros, admins y superusuario (incluidos
  pedestales, autocobro, SSE, heartbeat, OCR, login/logout, admin, estáticos).
- Lo único que un usuario CONVENIO alcanza es /convenio/, sus 2 APIs, login,
  logout y estáticos.
- Cuántas consultas agrega el middleware.
- Endpoints de pedestal/autocobro reales: misma respuesta con y sin el middleware.
- Sesión, #18 por rol y alta de usuarios: casos que no estaban cubiertos.
"""
import re
from unittest import mock

from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.http import HttpResponse
from django.test import RequestFactory, modify_settings, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import URLPattern, URLResolver, get_resolver

from apps.settings.convenio import ConvenioAislamientoMiddleware, NoEsUsuarioConvenio
from apps.settings.models import UserProfile, puede_anular, puede_control_general
from apps.ticket.tests_convenio import MARK, UNMARK, Base, crear_convenio

MIDDLEWARE = 'apps.settings.convenio.ConvenioAislamientoMiddleware'

# Valores de ejemplo para armar una URL concreta de cada patrón.
_EJEMPLOS = {'int': '1', 'slug': 'x', 'str': 'x', 'path': 'x/y', 'uuid': '12345678-1234-5678-1234-567812345678'}


def _ruta_de_ejemplo(pattern):
    """Convierte un patrón de URL (path o regex) en una ruta concreta."""
    texto = str(pattern)
    if hasattr(pattern, 'converters') and not texto.startswith('^'):
        return re.sub(r'<(?:(\w+):)?\w+>', lambda m: _EJEMPLOS.get(m.group(1) or 'str', 'x'), texto)
    texto = texto.lstrip('^').rstrip('$').replace('\\Z', '')
    texto = re.sub(r'\(\?P<\w+>[^)]*\)', '1', texto)
    texto = re.sub(r'\[[^\]]*\][+*]?', 'x', texto)
    return texto.replace('\\.', '.').replace('?', '')


def todas_las_rutas():
    """Una ruta concreta por cada URL del proyecto (incluye admin y DRF)."""
    rutas = set()

    def recorrer(patrones, prefijo):
        for p in patrones:
            parte = _ruta_de_ejemplo(p.pattern)
            if isinstance(p, URLResolver):
                recorrer(p.url_patterns, prefijo + parte)
            elif isinstance(p, URLPattern):
                rutas.add('/' + (prefijo + parte).lstrip('/'))

    recorrer(get_resolver().url_patterns, '')
    return sorted(rutas)


# Rutas de pedestales / autocobro / integraciones que corren sin usuario (AllowAny + IP).
RUTAS_KIOSCO = [
    '/entrada-por-hora', '/entrada-por-hora/x', '/entrada', '/entrada/x', '/abonados',
    '/salida-por-hora', '/salida-por-hora/x',
    '/api/entrada-abonados/latest-plate/', '/api/salida-abonados/latest-plate/',
    '/api/salida-abonados/barrier-event/', '/api/abonados/events/', '/api/pedestal/x/events/',
    '/api/pedestal/heartbeat/', '/api/token/', '/api/token/refresh/', '/api/logout/',
    '/api/ticket/ocr-detection/', '/api/ticket/pedestal/create/', '/api/ticket/vehicle-types/',
    '/api/ticket/rfid/subscriber-entry/', '/api/ticket/rfid/subscriber-exit/', '/api/ticket/rfid/validate/',
    '/api/ticket/qr/exit/', '/api/ticket/qr/reentry/', '/api/ticket/open-exit-barrier/',
    '/ticket/self-checkout/', '/ticket/api/self-checkout/search/', '/ticket/api/self-checkout/reprint/',
    '/ticket/api/ticket/1/self-checkout/paid-print/',
    '/login', '/logout/', '/admin/', '/admin/login/', '/static/build/js/index.js', '/media/x.jpg',
]


class MiddlewareTransparenteTest(Base):
    """Para cualquier usuario que no sea CONVENIO, el middleware devuelve la respuesta de la vista tal cual."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin_rol = User.objects.create_user('admin_rol', password='x')
        UserProfile.objects.filter(user=cls.admin_rol).update(role='ADMIN')
        cls.sin_perfil = User.objects.create_user('sin_perfil', password='x')
        UserProfile.objects.filter(user=cls.sin_perfil).delete()

    def usuarios_no_convenio(self):
        return {
            'anonimo': AnonymousUser(),
            'cajero': User.objects.get(pk=self.cajero.pk),
            'admin_rol': User.objects.get(pk=self.admin_rol.pk),
            'superusuario': User.objects.get(pk=self.admin.pk),
            'sin_perfil': User.objects.get(pk=self.sin_perfil.pk),
        }

    def test_recorre_todas_las_urls_sin_cambios(self):
        rutas = todas_las_rutas()
        self.assertGreater(len(rutas), 100)
        for k in RUTAS_KIOSCO:
            if not k.startswith(('/static/', '/media/')):
                self.assertIn(k, rutas, f'falta {k} en el recorrido')
        rutas += ['/static/build/js/index.js', '/media/x.jpg', '/no-existe/']
        centinela = HttpResponse('vista')
        mw = ConvenioAislamientoMiddleware(lambda request: centinela)
        rf = RequestFactory()
        for nombre, user in self.usuarios_no_convenio().items():
            for ruta in rutas:
                for metodo in ('get', 'post'):
                    req = getattr(rf, metodo)(ruta, HTTP_ACCEPT='application/json')
                    req.user = user
                    self.assertIs(mw(req), centinela, f'{nombre} {metodo.upper()} {ruta}')

    def test_consultas_extra(self):
        mw = ConvenioAislamientoMiddleware(lambda request: HttpResponse('ok'))
        rf = RequestFactory()
        # Anónimo (pedestales, autocobro): ninguna consulta.
        req = rf.post('/api/ticket/qr/exit/')
        req.user = AnonymousUser()
        with CaptureQueriesContext(connection) as q:
            mw(req)
        self.assertEqual(len(q.captured_queries), 0)
        # Superusuario: ninguna (corta antes de leer el perfil).
        req = rf.get('/ticket/panel/')
        req.user = User.objects.get(pk=self.admin.pk)
        with CaptureQueriesContext(connection) as q:
            mw(req)
        self.assertEqual(len(q.captured_queries), 0)
        # Cajero: a lo sumo 1 (el perfil), y queda cacheado en el objeto user del request.
        req = rf.get('/ticket/panel/')
        req.user = User.objects.get(pk=self.cajero.pk)
        with CaptureQueriesContext(connection) as q:
            mw(req)
            req.user.profile.role  # la vista que lo use después no repite la consulta
        self.assertLessEqual(len(q.captured_queries), 1)

    def test_permiso_drf_por_defecto_no_niega_a_nadie_mas(self):
        rf = RequestFactory()
        for nombre, user in self.usuarios_no_convenio().items():
            req = rf.get('/api/ticket/')
            req.user = user
            self.assertTrue(NoEsUsuarioConvenio().has_permission(req, None), nombre)


class ConvenioSoloAlcanzaSuPaginaTest(Base):
    def test_lista_blanca_exacta_sobre_todas_las_urls(self):
        user = User.objects.get(pk=self.conv.pk)
        mw = ConvenioAislamientoMiddleware(lambda request: HttpResponse('vista'))
        rf = RequestFactory()
        alcanzadas = set()
        for ruta in todas_las_rutas() + ['/static/build/js/index.js', '/media/x.jpg']:
            for metodo in ('get', 'post'):
                req = getattr(rf, metodo)(ruta)
                req.user = user
                r = mw(req)
                if r.content == b'vista':
                    alcanzadas.add(ruta)
                elif metodo == 'post' or '/api/' in ruta or ruta.startswith('/api'):
                    self.assertEqual(r.status_code, 403, f'{metodo} {ruta}')
                else:
                    self.assertEqual((r.status_code, r['Location']), (302, '/convenio/'), f'{metodo} {ruta}')
        self.assertEqual(alcanzadas, {
            '/convenio/', '/convenio/buscar/', '/convenio/marcados/', MARK, UNMARK,
            '/login', '/logout/', '/static/build/js/index.js',
        })

    def test_pedestales_y_autocobro_bloqueados_sin_efectos(self):
        """Con la sesión del convenio no se abre ninguna barrera ni se publica nada en Redis."""
        t = self.abierto()
        self.client.force_login(self.conv)
        r_mock = mock.MagicMock()
        with mock.patch('core.redis_pool.get_redis', return_value=r_mock), \
                mock.patch('redis.Redis', return_value=r_mock), \
                mock.patch('redis.StrictRedis', return_value=r_mock):
            for ruta, body in [
                ('/api/ticket/qr/exit/', {'ticket_number': t.ticket_number}),
                ('/api/ticket/qr/reentry/', {'ticket_number': t.ticket_number}),
                ('/api/ticket/open-exit-barrier/', {}),
                ('/api/ticket/force-open-barrier/', {}),
                ('/api/ticket/rfid/validate/', {'card': '123'}),
                ('/api/ticket/pedestal/create/', {}),
                ('/ticket/api/self-checkout/reprint/', {'ticket_id': t.id}),
                ('/api/token/', {'username': 'convenio1', 'password': 'clave-x-123'}),
            ]:
                r = self.client.post(ruta, body, content_type='application/json')
                self.assertEqual(r.status_code, 403, ruta)
        self.assertEqual(r_mock.method_calls, [])
        t.refresh_from_db()
        self.assertEqual(t.status, 'OPEN')
        self.assertIsNone(t.premarked_discount)


@override_settings(PEDESTAL_ALLOWED_IPS='*')
class KioscoIgualQueAntesTest(Base):
    """Pedidos reales a pedestales/autocobro como anónimo y como cajero: misma
    respuesta con el middleware que sin él (lo que había en la rama de desarrollo)."""

    RUTAS_GET = [
        '/entrada-por-hora', '/salida-por-hora', '/abonados', '/ticket/self-checkout/',
        '/ticket/api/self-checkout/search/?license_plate=NOEXISTE', '/api/ticket/vehicle-types/',
        '/login', '/admin/', '/no-existe/',
    ]
    RUTAS_POST = [
        ('/api/ticket/qr/exit/', {'ticket_number': 'T0000000000'}),
        ('/api/ticket/rfid/validate/', {}),
        ('/api/pedestal/heartbeat/', {}),
    ]

    def correr(self, client):
        res = []
        r_mock = mock.MagicMock()
        r_mock.get.return_value = None
        with mock.patch('core.redis_pool.get_redis', return_value=r_mock):
            for ruta in self.RUTAS_GET:
                r = client.get(ruta)
                res.append((ruta, r.status_code, r.get('Location'), r.get('Content-Type')))
            for ruta, body in self.RUTAS_POST:
                r = client.post(ruta, body, content_type='application/json')
                cuerpo = r.content if r.get('Content-Type', '').startswith('application/json') else b''
                cuerpo = re.sub(rb'"timestamp": "[^"]*"', b'', cuerpo)  # la hora cambia entre corridas
                res.append((ruta, r.status_code, r.get('Location'), cuerpo))
        return res

    def comparar(self, login=None):
        if login:
            self.client.force_login(login)
        con = self.correr(self.client)
        with modify_settings(MIDDLEWARE={'remove': [MIDDLEWARE]}):
            sin = self.correr(self.client)
        self.assertEqual(con, sin)
        for ruta, status, location, _ in con:
            self.assertNotEqual(location, '/convenio/', ruta)

    def test_anonimo(self):
        self.comparar()

    def test_cajero(self):
        self.comparar(self.cajero)

    def test_superusuario(self):
        self.comparar(self.admin)


class PermisosPorRolQATest(Base):
    """#18 con todos los roles."""

    def usuario_con_rol(self, username, rol, superuser=False):
        u = (User.objects.create_superuser if superuser else User.objects.create_user)(username, password='x')
        UserProfile.objects.filter(user=u).update(role=rol, can_void_tickets=True, can_general_control=True)
        return User.objects.get(pk=u.pk)

    def test_por_rol(self):
        casos = [
            (self.usuario_con_rol('r_admin', 'ADMIN'), True),
            (self.usuario_con_rol('r_cajero', 'CAJERO'), True),
            (self.usuario_con_rol('r_conv', 'CONVENIO'), False),
            (self.usuario_con_rol('r_vacio', ''), False),
            (self.usuario_con_rol('r_raro', 'OTRO'), False),
            (self.usuario_con_rol('r_super_conv', 'CONVENIO', superuser=True), True),
        ]
        for u, esperado in casos:
            self.assertEqual(puede_anular(u), esperado, u.username)
            self.assertEqual(puede_control_general(u), esperado, u.username)
        self.assertFalse(puede_anular(AnonymousUser()))

    def test_cajero_existente_sin_cambios(self):
        # Los tildes de un cajero siguen mandando (True y False).
        u = self.usuario_con_rol('c1', 'CAJERO')
        UserProfile.objects.filter(user=u).update(can_void_tickets=False)
        u = User.objects.get(pk=u.pk)
        self.assertFalse(puede_anular(u))
        self.assertTrue(puede_control_general(u))


class SesionQATest(Base):
    def test_settings_de_siempre_para_el_resto(self):
        from django.conf import settings
        # Valores por defecto sin .env (run_tests.sh no los pisa).
        self.assertTrue(settings.SESSION_EXPIRE_AT_BROWSER_CLOSE)
        self.assertEqual(settings.SESSION_COOKIE_AGE, 1800)
        self.assertEqual(settings.CONVENIO_SESSION_HORAS, 12)

    @override_settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True, SESSION_COOKIE_AGE=1800)
    def test_sesion_de_12_horas_se_mantiene_al_usar_la_pagina(self):
        self.client.post('/login', {'user': 'convenio1', 'password': 'clave-x-123'})
        for ruta in ('/convenio/', '/convenio/marcados/', '/convenio/buscar/?q=1'):
            r = self.client.get(ruta)
            self.assertEqual(r.cookies['sessionid']['max-age'], 12 * 3600, ruta)
        self.assertEqual(self.client.session.get_expiry_age(), 12 * 3600)
        self.assertFalse(self.client.session.get_expire_at_browser_close())

    @override_settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True, SESSION_COOKIE_AGE=1800)
    def test_cajero_que_entra_despues_en_el_mismo_celular_no_hereda_las_12_horas(self):
        self.client.post('/login', {'user': 'convenio1', 'password': 'clave-x-123'})
        r = self.client.post('/login', {'user': 'cajero', 'password': 'clave-x-123'})
        self.assertNotEqual(r['Location'], '/convenio/')
        s = self.client.session
        self.assertEqual(s.get_expiry_age(), 1800)
        self.assertTrue(s.get_expire_at_browser_close())

    @override_settings(SESSION_EXPIRE_AT_BROWSER_CLOSE=True, SESSION_COOKIE_AGE=1800)
    def test_login_mal_no_cambia_nada(self):
        r = self.client.post('/login', {'user': 'convenio1', 'password': 'mala'})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)


class MarcarQATest(Base):
    def test_marcado_por_caja_con_el_mismo_descuento(self):
        """Si la caja ya pre-marcó CONVENIO, el convenio ve 'ya estaba' y no cambia quién lo marcó."""
        from apps.ticket.helpers.premarcado import premarcar_descuento
        t = self.abierto()
        premarcar_descuento(t, self.convenio1, self.cajero)
        r = self.api().post(MARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.premarked_by, self.cajero)

    def test_otro_convenio_no_deshace_el_ajeno(self):
        otro = crear_convenio('alas_conv', self.alas)
        t = self.abierto()
        self.api().post(MARK, {'ticket_id': t.id}, format='json')
        r = self.api(otro).post(UNMARK, {'ticket_id': t.id}, format='json')
        self.assertEqual(r.status_code, 409)
        t.refresh_from_db()
        self.assertEqual(t.premarked_discount, self.convenio1)

    def test_anulado_no_se_deshace(self):
        t = self.abierto()
        self.api().post(MARK, {'ticket_id': t.id}, format='json')
        type(t).objects.filter(pk=t.pk).update(status='ANULADO')
        self.assertEqual(self.api().post(UNMARK, {'ticket_id': t.id}, format='json').status_code, 400)
        t.refresh_from_db()
        self.assertEqual(t.premarked_discount, self.convenio1)

    def test_no_cambia_plata_del_ticket(self):
        t = self.abierto()
        antes = {f: getattr(t, f) for f in ('status', 'discount_id', 'discount_percent', 'exit_time')}
        self.api().post(MARK, {'ticket_id': t.id}, format='json')
        t.refresh_from_db()
        self.assertEqual({f: getattr(t, f) for f in antes}, antes)


class UsuariosQATest(Base):
    def test_editar_convenio_con_tildes_quedan_en_false(self):
        r = self.api(self.admin).put(
            f'/settings/api/users/{self.conv.id}/update/',
            {'profile': {'role': 'CONVENIO', 'can_void_tickets': True, 'can_general_control': True}},
            format='json')
        self.assertEqual(r.status_code, 200, r.content)
        p = UserProfile.objects.get(user=self.conv)
        self.assertEqual((p.can_void_tickets, p.can_general_control), (False, False))

    def test_convenio_no_usa_la_api_de_usuarios(self):
        r = self.api().put(f'/settings/api/users/{self.conv.id}/update/',
                           {'profile': {'role': 'ADMIN'}}, format='json')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(UserProfile.objects.get(user=self.conv).role, 'CONVENIO')
