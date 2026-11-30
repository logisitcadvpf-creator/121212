"""QA del #5: casos de borde de la página "Tickets anulados" que no cubren
los tests del developer (paginación, Excel con permisos, ocultar gratificación,
usuario borrado, parámetros mal escritos, cantidad de consultas)."""
import io

import openpyxl
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.dashboard.tests_anulados import URL, Base
from apps.settings.models import UserProfile
from apps.ticket.models import Ticket


class AnuladosPermisosQATest(Base):
    def test_excel_cajero_403_y_anonimo_al_login(self):
        self.anulado(self.cajero)
        r = self.client.get(URL, {'format': 'xlsx'})
        self.assertEqual(r.status_code, 302)
        self.assertIn('login', r['Location'])
        self.client.force_login(self.cajero)
        r = self.client.get(URL, {'format': 'xlsx'})
        self.assertEqual(r.status_code, 403)
        self.assertNotIn('spreadsheet', r.get('Content-Type', ''))

    def test_cajero_con_permiso_de_anular_igual_no_ve_la_pagina(self):
        p = self.cajero.profile
        p.can_void_tickets = True
        p.save()
        self.client.force_login(self.cajero)
        self.assertEqual(self.client.get(URL).status_code, 403)


class AnuladosBordesQATest(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.staff)

    def test_paginacion_conserva_filtros(self):
        for i in range(101):
            self.anulado(self.cajero, 'DUPLICADO', patente=f'P{i:03d}')
        self.anulado(self.cajero2, 'DUPLICADO', patente='OTRO01')
        r = self.client.get(URL, {'usuario': self.cajero.id})
        self.assertEqual(r.context['total'], 101)
        self.assertEqual(len(r.context['tickets'].object_list), 100)
        self.assertEqual(r.context['tickets'].paginator.num_pages, 2)
        html = r.content.decode()
        self.assertIn(f'usuario={self.cajero.id}&amp;page=2', html)
        # El Excel de la página lleva los mismos filtros.
        self.assertIn(f'?usuario={self.cajero.id}&amp;format=xlsx', html)
        r2 = self.client.get(URL, {'usuario': self.cajero.id, 'page': 2})
        self.assertEqual(len(r2.context['tickets'].object_list), 1)
        # El conteo por usuario es del total filtrado, no de la página.
        self.assertEqual(r2.context['conteo_por_usuario'][0]['cantidad'], 101)
        # Página fuera de rango: la última, sin error.
        r3 = self.client.get(URL, {'usuario': self.cajero.id, 'page': 99})
        self.assertEqual(r3.status_code, 200)
        # La paginación no se arrastra al link de la página siguiente.
        self.assertNotIn('page=2&amp;page', r2.content.decode())

    def test_excel_trae_todos_no_solo_la_pagina(self):
        for i in range(105):
            self.anulado(self.cajero, 'DUPLICADO', patente=f'X{i:03d}')
        r = self.client.get(URL, {'format': 'xlsx', 'page': 2})
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.max_row - 1, 105)

    def test_parametros_mal_escritos_no_rompen(self):
        self.anulado(self.cajero)
        for params in ({'desde': '2026-13-45'}, {'hasta': 'ayer'}, {'usuario': 'abc'},
                       {'usuario': '-1'}, {'page': 'x'}, {'razon': '<script>'}):
            r = self.client.get(URL, params)
            self.assertEqual(r.status_code, 200, params)
        # El parámetro no vuelve a la página sin escapar (querystring de Excel/paginación).
        html = self.client.get(URL, {'razon': '"><script>alert(1)</script>'}).content.decode()
        self.assertNotIn('<script>alert(1)</script>', html)

    def test_usuario_borrado_aparece_con_guion(self):
        # Un usuario que anuló no se puede borrar (AuditLog.user es PROTECT), pero
        # voided_by es SET_NULL: se simula el NULL directo en la base.
        t = self.anulado(self.cajero, 'DUPLICADO', patente='DEL001')
        Ticket.objects.filter(pk=t.pk).update(voided_by=None)
        r = self.client.get(URL)
        self.assertEqual(r.status_code, 200)
        conteo = {f['nombre']: f['cantidad'] for f in r.context['conteo_por_usuario']}
        self.assertEqual(conteo, {'—': 1})
        self.assertContains(r, 'DEL001')
        r = self.client.get(URL, {'format': 'xlsx'})
        filas = list(openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        self.assertEqual(filas[1][0], t.ticket_number)
        self.assertEqual(filas[1][4], '—')

    def test_oculta_gratificacion_si_el_usuario_la_tiene_oculta(self):
        visible = self.anulado(self.cajero, 'DUPLICADO', patente='VIS001')
        oculto = self.anulado(self.cajero2, 'DUPLICADO', patente='GRA001')
        Ticket.objects.filter(pk=oculto.pk).update(payment_method='GRATIFICATION')
        UserProfile.objects.update_or_create(user=self.staff, defaults={'hide_gratification': True})
        self.client.force_login(User.objects.get(pk=self.staff.pk))
        r = self.client.get(URL)
        self.assertEqual({t.id for t in r.context['tickets']}, {visible.id})
        self.assertEqual(r.context['total'], 1)
        self.assertEqual([f['nombre'] for f in r.context['conteo_por_usuario']], ['cajero'])
        r = self.client.get(URL, {'format': 'xlsx'})
        filas = list(openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        self.assertEqual([f[1] for f in filas[1:]], ['VIS001'])

    def test_sin_n_mas_1(self):
        for i in range(3):
            self.anulado(self.cajero, 'DUPLICADO', patente=f'A{i}')
        with CaptureQueriesContext(connection) as pocos:
            self.client.get(URL)
        for i in range(15):
            self.anulado(self.cajero2 if i % 2 else self.staff, 'OTRO', nota='n', patente=f'B{i}')
        with CaptureQueriesContext(connection) as muchos:
            self.client.get(URL)
        self.assertEqual(len(pocos.captured_queries), len(muchos.captured_queries))
        with CaptureQueriesContext(connection) as x1:
            self.client.get(URL, {'format': 'xlsx'})
        self.anulado(self.cajero, 'DUPLICADO', patente='C1')
        with CaptureQueriesContext(connection) as x2:
            self.client.get(URL, {'format': 'xlsx'})
        self.assertEqual(len(x1.captured_queries), len(x2.captured_queries))

    def test_abiertos_y_cerrados_nunca_aparecen(self):
        self.abierto('ABI001')
        r = self.client.get(URL, {'desde': '', 'hasta': ''})
        self.assertEqual(r.context['total'], 0)
        self.assertContains(r, 'No hay tickets anulados con estos filtros.')
