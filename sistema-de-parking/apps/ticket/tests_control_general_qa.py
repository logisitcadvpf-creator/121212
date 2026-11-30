"""QA del control general (#6): permisos por rol, ids manipulados, admin y concurrencia."""
import json
import threading
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils.timezone import now

from apps.audit.models import AuditLog
from apps.settings.models import UserProfile
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.helpers.control_general import hacer_control_general
from apps.ticket.models import ControlGeneral, Ticket, VehicleType
from apps.ticket.tests_control_general import Base


class PermisosPorRolQATest(Base):
    def test_convenio_no_entra_al_control(self):
        # El usuario del convenio (ej. una universidad) solo pre-marca descuentos: no puede anular la playa.
        convenio = User.objects.create_user('convenio1', password='x')
        UserProfile.objects.update_or_create(user=convenio, defaults={'role': 'CONVENIO'})
        convenio = User.objects.get(pk=convenio.pk)
        a = self.abierto()
        self.client.force_login(convenio)
        # El middleware de aislamiento del convenio (#11) manda las páginas a /convenio/.
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.url, reverse('convenio'))
        # Y el permiso de la vista también lo niega (#18), sin depender del middleware.
        from apps.settings.models import puede_anular, puede_control_general
        self.assertFalse(puede_control_general(convenio))
        self.assertFalse(puede_anular(convenio))
        r = self.post(convenio, [a.pk], [])
        self.assertEqual(r.status_code, 403)
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')

    def test_anonimo_post_no_anula(self):
        a = self.abierto()
        r = self.client.post(self.url, data=json.dumps({'mostrados': [a.pk], 'presentes': []}),
                             content_type='application/json')
        self.assertEqual(r.status_code, 302)
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')
        self.assertFalse(ControlGeneral.objects.exists())

    def test_cajero_con_tilde_apagado_post_403_y_sin_boton(self):
        cajero2 = User.objects.create_user('cajero2', password='x')
        UserProfile.objects.update_or_create(user=cajero2, defaults={'role': 'CAJERO', 'can_general_control': False})
        cajero2 = User.objects.get(pk=cajero2.pk)
        a = self.abierto()
        self.assertEqual(self.post(cajero2, [a.pk], []).status_code, 403)
        html = self.client.get(reverse('ticket.panel')).content.decode()
        self.assertNotIn(self.url, html)
        self.assertIn('const CAN_CONTROL                     = false', html)


class IdsManipuladosQATest(Base):
    def test_ids_repetidos_anulan_una_sola_vez(self):
        a = self.abierto('REP111')
        r = self.post(self.cajero, [a.pk, a.pk, str(a.pk)], [])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['anulados'], [a.ticket_number])
        self.assertEqual(AuditLog.objects.filter(object_id=a.pk, reason__startswith='Anulación').count(), 1)
        c = ControlGeneral.objects.get()
        self.assertEqual((c.total_abiertos, c.presentes, c.anulados), (1, 0, 1))

    def test_ids_inexistentes_no_rompen_ni_cuentan(self):
        a = self.abierto('INX111')
        r = self.post(self.cajero, [a.pk, 99999999, -5], [])
        self.assertEqual(r.status_code, 200, r.content)
        # Los ids que no existen no se cuentan como "se cobraron o anularon".
        self.assertEqual(r.json()['ya_cerrados'], 0)
        self.assertEqual(r.json()['inexistentes'], 2)
        c = ControlGeneral.objects.get()
        self.assertEqual((c.total_abiertos, c.presentes, c.anulados), (1, 0, 1))

    def test_ids_de_otros_estados_quedan_intactos(self):
        cerrado = self.abierto('CER111')
        Ticket.objects.filter(pk=cerrado.pk).update(status='CLOSED', total_amount=Decimal('1500'),
                                                    payment_method='CASH', exit_time=now())
        anulado = self.abierto('ANU222')
        ActionsTicket.anular_ticket(anulado, self.admin, 'DUPLICADO')
        antes_anulado = Ticket.objects.values('void_reason', 'voided_by', 'voided_at').get(pk=anulado.pk)
        abierto = self.abierto('OPN333')

        r = self.post(self.cajero, [cerrado.pk, anulado.pk, abierto.pk], [])
        self.assertEqual(r.status_code, 200)
        cerrado.refresh_from_db()
        self.assertEqual((cerrado.status, cerrado.total_amount, cerrado.payment_method),
                         ('CLOSED', Decimal('1500'), 'CASH'))
        self.assertEqual(Ticket.objects.values('void_reason', 'voided_by', 'voided_at').get(pk=anulado.pk),
                         antes_anulado)
        abierto.refresh_from_db()
        self.assertEqual(abierto.status, 'ANULADO')
        self.assertEqual(r.json()['anulados'], [abierto.ticket_number])

    def test_abierto_no_mostrado_no_se_toca_aunque_otros_si(self):
        mostrado = self.abierto('MOS111')
        no_mostrado = self.abierto('NOM222')
        self.post(self.cajero, [mostrado.pk], [no_mostrado.pk])
        no_mostrado.refresh_from_db()
        self.assertEqual(no_mostrado.status, 'OPEN')
        self.assertEqual(ControlGeneral.objects.get().presentes, 0)

    def test_tipos_raros_400_sin_anular(self):
        a = self.abierto()
        self.client.force_login(self.cajero)
        for cuerpo in ({'mostrados': [True]}, {'mostrados': [[a.pk]]}, {'mostrados': {'a': a.pk}},
                       {'mostrados': [a.pk], 'presentes': 'todos'}, {'mostrados': [a.pk], 'presentes': [None]},
                       {'mostrados': None}):
            r = self.client.post(self.url, data=json.dumps(cuerpo), content_type='application/json')
            self.assertEqual(r.status_code, 400, cuerpo)
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')
        self.assertFalse(ControlGeneral.objects.exists())

    def test_get_no_anula(self):
        a = self.abierto()
        self.client.force_login(self.cajero)
        self.client.get(self.url, {'mostrados': a.pk})
        a.refresh_from_db()
        self.assertEqual(a.status, 'OPEN')


class AdminSoloLecturaQATest(Base):
    def setUp(self):
        super().setUp()
        self.ticket = self.abierto('ADM999')
        self.post(self.cajero, [self.ticket.pk], [])
        self.control = ControlGeneral.objects.get()
        self.client.force_login(self.admin)

    def test_no_se_puede_agregar(self):
        r = self.client.get(reverse('admin:ticket_controlgeneral_add'))
        self.assertEqual(r.status_code, 403)

    def test_editar_no_cambia_los_conteos(self):
        url = reverse('admin:ticket_controlgeneral_change', args=[self.control.pk])
        self.client.post(url, {'total_abiertos': 50, 'presentes': 40, 'anulados': 10,
                               'tickets_anulados-TOTAL_FORMS': 0, 'tickets_anulados-INITIAL_FORMS': 0})
        self.control.refresh_from_db()
        self.assertEqual((self.control.total_abiertos, self.control.presentes, self.control.anulados), (1, 0, 1))

    def test_no_se_puede_borrar(self):
        # Borrar el control deja los tickets anulados sin su control (SET_NULL): se pierde la trazabilidad.
        url = reverse('admin:ticket_controlgeneral_delete', args=[self.control.pk])
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.post(url, {'post': 'yes'})
        self.assertTrue(ControlGeneral.objects.filter(pk=self.control.pk).exists())

    def test_sin_accion_masiva_de_borrar(self):
        r = self.client.get(reverse('admin:ticket_controlgeneral_changelist'))
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('delete_selected', r.context['action_form'].fields['action'].choices.__str__()
                         if r.context.get('action_form') else '')
        self.client.post(reverse('admin:ticket_controlgeneral_changelist'),
                         {'action': 'delete_selected', '_selected_action': [self.control.pk], 'post': 'yes'})
        self.assertTrue(ControlGeneral.objects.filter(pk=self.control.pk).exists())


class ConcurrenciaQATest(TransactionTestCase):
    """Dos controles a la vez (o un control y una anulación del panel) sobre los mismos tickets."""

    def setUp(self):
        redis = MagicMock()
        redis.lrange.return_value = []
        p = patch('apps.ticket.helpers.self_checkout_payments._redis', return_value=redis)
        p.start()
        self.addCleanup(p.stop)
        vt = VehicleType.objects.create(code='AUTO_Q', label='Auto')
        self.u1 = User.objects.create_user('playero1', password='x')
        self.u2 = User.objects.create_user('playero2', password='x')
        self.tickets = [Ticket.objects.create(license_plate=f'CC{i}11', vehicle_type=vt,
                                              entry_time=now() - timedelta(hours=1)) for i in range(4)]
        self.ids = [t.pk for t in self.tickets]

        original = ActionsTicket.anular_ticket

        def lento(*args, **kwargs):
            time.sleep(0.15)  # que el primero tenga los bloqueos mientras el segundo llega
            return original(*args, **kwargs)
        p2 = patch.object(ActionsTicket, 'anular_ticket', side_effect=lento)
        p2.start()
        self.addCleanup(p2.stop)

    def _correr(self, funciones):
        barrera = threading.Barrier(len(funciones))
        resultados, errores = [None] * len(funciones), []

        def hilo(i, f):
            try:
                barrera.wait()
                resultados[i] = f()
            except Exception as e:  # pragma: no cover - se reporta abajo
                errores.append(repr(e))
            finally:
                connection.close()

        hilos = [threading.Thread(target=hilo, args=(i, f)) for i, f in enumerate(funciones)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(30)
        return resultados, errores

    def test_dos_controles_a_la_vez_no_anulan_dos_veces(self):
        res, errores = self._correr([
            lambda: hacer_control_general(self.u1, self.ids, [self.ids[0]]),
            lambda: hacer_control_general(self.u2, self.ids, [self.ids[1]]),
        ])
        self.assertEqual(errores, [])
        anulados_total = sum(len(r['anulados']) for r in res)
        # Uno anula 3 (todos menos el que tildó); el otro solo puede anular lo que quedó abierto.
        self.assertEqual(Ticket.objects.filter(status='ANULADO').count(), anulados_total)
        self.assertEqual(Ticket.objects.filter(pk__in=self.ids, status='OPEN').count(), 4 - anulados_total)
        for t in Ticket.objects.filter(status='ANULADO'):
            self.assertEqual(AuditLog.objects.filter(object_id=t.pk, reason__startswith='Anulación').count(), 1)
            self.assertIsNotNone(t.void_control_id)
        self.assertEqual(sum(c.anulados for c in ControlGeneral.objects.all()), anulados_total)
        for c in ControlGeneral.objects.all():
            self.assertEqual(c.anulados, Ticket.objects.filter(void_control=c).count())
            self.assertEqual(c.total_abiertos, c.presentes + c.anulados)
        # Con los dos controles, ninguno de los 4 queda OPEN salvo que lo hayan tildado en el segundo
        # en ejecutarse; el primero en ejecutarse anuló 3.
        self.assertIn(3, [len(r['anulados']) for r in res])

    def test_control_y_anulacion_del_panel_a_la_vez(self):
        admin = User.objects.create_superuser('adminq', password='x')
        res, errores = self._correr([
            lambda: hacer_control_general(self.u1, self.ids, []),
            lambda: ActionsTicket.anular_ticket(Ticket.objects.get(pk=self.ids[2]), admin, 'OTRO', note='panel'),
        ])
        self.assertEqual(errores, [])
        self.assertEqual(Ticket.objects.filter(pk__in=self.ids, status='ANULADO').count(), 4)
        t = Ticket.objects.get(pk=self.ids[2])
        self.assertEqual(AuditLog.objects.filter(object_id=t.pk, reason__startswith='Anulación').count(), 1)
        control = ControlGeneral.objects.get()
        self.assertEqual(control.anulados, Ticket.objects.filter(void_control=control).count())
