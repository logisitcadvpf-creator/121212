"""Menos de 5 minutos es gratis aunque el ticket tenga descuento pre-marcado (#21)."""
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.utils.timezone import now

from apps.ticket.helpers import self_checkout_payments as payments
from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.helpers.premarcado import premarcar_descuento
from apps.ticket.helpers.pricing import (
    MINUTOS_SIN_CARGO, aplicar_ajuste, calcular_precio, estadia_sin_cargo, precio_con_descuento,
)
from apps.ticket.models import Ticket
from apps.ticket.tests_descuento_premarcado import Base


class PrecioMenos5MinTest(Base):
    def test_misma_regla_que_calculate_total(self):
        self.assertEqual(MINUTOS_SIN_CARGO, 5)
        t = self.abierto(minutos=4)
        momento = now()
        self.assertTrue(estadia_sin_cargo(t, momento))
        self.assertEqual(t.calculate_total(checkout_time=momento), 0)
        self.assertFalse(estadia_sin_cargo(t, t.entry_time + timedelta(minutes=5)))

    def test_menos_de_5_min_total_cero_con_cualquier_descuento(self):
        for minutos in (0, 1, 3, 4.9):
            for adj in (self.pct, self.pct10, self.fijo, self.total100):
                with self.subTest(minutos=minutos, ajuste=adj.label):
                    t = self.abierto(minutos)
                    momento = now()
                    precio = calcular_precio(t, adj, momento)
                    self.assertEqual(precio['total'], 0)
                    self.assertEqual(precio['base'], 0)
                    # Igual que sin descuento: no se muestra ni se registra el descuento.
                    self.assertIsNone(precio['discount'])
                    self.assertIsNone(precio['percent'])
                    self.assertEqual(precio_con_descuento(t, adj, momento), 0)

    def test_5_minutos_o_mas_igual_que_antes(self):
        for minutos in (5, 5.5, 30, 400, 1500):
            for adj in (self.pct, self.pct10, self.fijo, self.total100):
                with self.subTest(minutos=minutos, ajuste=adj.label):
                    t = self.abierto(minutos)
                    momento = now()
                    base = t.calculate_total(checkout_time=momento)
                    esperado, pct = aplicar_ajuste(t, base, adj.kind, adj.percent, adj.amount, momento)
                    precio = calcular_precio(t, adj, momento)
                    self.assertEqual(precio['total'], esperado)
                    self.assertEqual(precio['discount'], adj)
                    self.assertEqual(precio['percent'], pct)

    def test_fijo_a_los_5_minutos_cobra_el_fijo(self):
        t = self.abierto(minutos=5)
        self.assertEqual(precio_con_descuento(t, self.fijo, t.entry_time + timedelta(minutes=5)), Decimal('13000'))

    def test_sin_descuento_no_cambia(self):
        for minutos in (2, 30, 400):
            with self.subTest(minutos=minutos):
                t = self.abierto(minutos)
                momento = now()
                self.assertEqual(precio_con_descuento(t, None, momento), t.calculate_total(checkout_time=momento))

    def test_premarcar_no_cambia_la_entrada(self):
        # Marcar el ticket no renueva ni extiende ningún tiempo.
        t = self.abierto(minutos=3)
        entrada = t.entry_time
        self.assertTrue(premarcar_descuento(t, self.fijo, self.admin)['success'])
        t.refresh_from_db()
        self.assertEqual(t.entry_time, entrada)
        self.assertIsNone(t.exit_time)
        self.assertTrue(estadia_sin_cargo(t, now()))


class AutocobroMenos5MinTest(Base):
    def _sin_premarcado(self, minutos):
        t = self.abierto(minutos, patente='SINDTO1')
        return self.buscar(t.ticket_number)['ticket']

    def test_busqueda_igual_que_sin_premarcado(self):
        ref = self._sin_premarcado(3)
        for adj in (self.pct, self.fijo, self.total100):
            with self.subTest(ajuste=adj.label):
                Ticket.objects.filter(status='OPEN', license_plate='AB123CD').delete()
                t = self.premarcado(adj, minutos=3)
                d = self.buscar(t.ticket_number)['ticket']
                self.assertEqual(d['total_amount'], 0)
                self.assertEqual(d['total_amount'], ref['total_amount'])
                self.assertEqual(d['base_amount'], ref['base_amount'])
                self.assertIsNone(d['discount'])

    def test_preferencia_va_a_la_caja_sin_qr(self):
        for adj in (self.pct, self.fijo):
            with self.subTest(ajuste=adj.label):
                t = self.premarcado(adj, minutos=3, patente=f'P{adj.id}AAA')
                r = self.preferencia(t)
                self.assertEqual(r.status_code, 400)
                self.assertIn('caja', r.json()['error'])
                self.assertEqual(payments.get_qrs(t.id), [])
                t.refresh_from_db()
                self.assertEqual(t.status, 'OPEN')

    def test_mas_de_5_minutos_con_fijo_genera_qr_con_el_fijo(self):
        t = self.premarcado(self.fijo, minutos=30)
        r = self.preferencia(t)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()['amount'], 13000)
        qrs = payments.get_qrs(t.id)
        self.assertEqual(len(qrs), 1)
        self.assertEqual(qrs[0]['discount_id'], self.fijo.id)


class CajaMenos5MinTest(Base):
    def test_close_free_con_premarcado(self):
        for adj in (self.pct, self.fijo):
            with self.subTest(ajuste=adj.label):
                t = self.premarcado(adj, minutos=3, patente=f'C{adj.id}AAA')
                r = self.caja().put(f'/api/ticket/{t.pk}/close-free/', {}, format='json')
                self.assertEqual(r.status_code, 200, r.content)
                t.refresh_from_db()
                self.assertEqual(t.status, 'CLOSED')
                self.assertEqual(t.total_amount, 0)
                self.assertIsNone(t.discount)

    def test_busqueda_de_caja_muestra_cero(self):
        t = self.premarcado(self.fijo, minutos=3)
        self.client.force_login(self.admin)
        d = self.client.get('/ticket/api/search-by-plate/', {'license_plate': t.license_plate}).json()['ticket']
        self.assertEqual(Decimal(str(d['total_amount'])), 0)

    def test_ajuste_elegido_a_mano_sigue_igual(self):
        # El cajero elige a mano una tarifa fija en un ticket de 3 minutos: se cobra
        # el fijo, como antes (cerrar_ticket no cambia).
        t = self.abierto(minutos=3)
        res = ActionsTicket.cerrar_ticket(t.id, payment_method='CASH', user=self.cajero,
                                          checkout_time=now(), adjustment_id=self.fijo.id)
        self.assertTrue(res['success'], res)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, Decimal('13000'))
        self.assertEqual(t.discount, self.fijo)

    def test_finish_js_no_saltea_el_cierre_gratis_por_el_premarcado(self):
        # finish.js: solo un ajuste elegido a mano saltea el cierre gratis.
        src = (Path(settings.BASE_DIR) / 'src/js/views/ticket/ticket/finish.js').read_text(encoding='utf-8')
        self.assertIn('const hasAdjustment = !!selectedAdjustment && !isPremarkedSelected();', src)
        self.assertIn('if (premarkedSinCargo()) return 0;', src)
        self.assertIn('premarkedAdjustment = readPremarkedAdjustment();', src)

    def test_close_con_hora_congelada_sin_ajuste_cierra_en_cero(self):
        # Corrección QA: la caja abre la pantalla a los 4:30 (hora congelada) y el
        # cajero confirma después de los 5 minutos. finish.js no manda el ajuste
        # pre-marcado y /close/ calcula con checkout_time congelado => $0, sin
        # descuento y sin factura (lo mismo que mostraba la pantalla).
        t = self.premarcado(self.fijo, minutos=6)
        congelada = t.entry_time + timedelta(minutes=4, seconds=30)
        r = self.caja().put(f'/api/ticket/{t.pk}/close/', {
            'payment_method': 'CASH', 'vehicle_type_id': self.vt.id,
            'checkout_time': congelada.isoformat(), 'amount_override': None, 'adjustment_id': None,
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.status, 'CLOSED')
        self.assertEqual(t.total_amount, 0)
        self.assertIsNone(t.discount)
        self.assertEqual(t.premarked_discount, self.fijo)

    def test_close_con_hora_congelada_y_el_fijo_cobra_el_fijo(self):
        # Contraste: si se mandara el FIXED (lo que hacía finish.js antes), cobraría
        # 13000 aunque la pantalla mostrara $0. Por eso el JS no lo manda.
        t = self.premarcado(self.fijo, minutos=6)
        congelada = t.entry_time + timedelta(minutes=4, seconds=30)
        r = self.caja().put(f'/api/ticket/{t.pk}/close/', {
            'payment_method': 'CASH', 'vehicle_type_id': self.vt.id,
            'checkout_time': congelada.isoformat(), 'amount_override': None, 'adjustment_id': self.fijo.id,
        }, format='json')
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, Decimal('13000'))

    def test_finish_js_no_manda_el_premarcado_sin_cargo(self):
        # performCloseTicket usa la misma hora congelada que la pantalla: con el
        # pre-marcado sin cargo no manda adjustment_id (un ajuste a mano, sí).
        src = (Path(settings.BASE_DIR) / 'src/js/views/ticket/ticket/finish.js').read_text(encoding='utf-8')
        inicio = src.index('const performCloseTicket = async')
        cuerpo = src[inicio:src.index('const handleCloseTicket', inicio)]
        self.assertIn('const adjustmentId = (selectedAdjustment && !premarkedSinCargo()) ? selectedAdjustment.id : null;',
                      cuerpo)
        self.assertIn('checkout_time: checkoutTime,', cuerpo)
        self.assertIn('adjustment_id: adjustmentId,', cuerpo)
        # premarkedSinCargo usa stayMinutes, calculado con la hora congelada.
        self.assertIn('stayMinutes = totalMinutes;', src)
        self.assertIn('const calculationTime = fixedCheckoutTime || new Date();', src)
