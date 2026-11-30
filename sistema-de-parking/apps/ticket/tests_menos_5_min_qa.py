"""QA del #21: bordes de los 5 minutos y comparación con el cálculo anterior."""
import importlib.util
import subprocess
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.utils.timezone import now

from apps.ticket.helpers.pricing import calcular_precio, estadia_sin_cargo, precio_con_descuento
from apps.ticket.tests_descuento_premarcado import Base


# Commit de la rama de desarrollo justo antes del merge del #21 (b4cade3). Tiene que ser
# un commit fijo: una rama como origin/la rama de desarrollo avanza y, una vez mergeado
# el #21, el test compararía pricing.py consigo mismo.
COMMIT_ANTES_DEL_21 = '7b9b0e2'


def _pricing_viejo(test):
    """pricing.py de antes del #21 (commit fijo), cargado aparte.

    Si el clon no tiene ese commit (o no hay git), saltea el test en vez de fallar.
    """
    try:
        res = subprocess.run(['git', 'show', f'{COMMIT_ANTES_DEL_21}:apps/ticket/helpers/pricing.py'],
                             cwd=settings.BASE_DIR, capture_output=True)
    except OSError as exc:
        test.skipTest(f'No se pudo ejecutar git para leer el pricing.py anterior al #21: {exc}')
    if res.returncode != 0:
        test.skipTest(f'El clon no tiene el commit {COMMIT_ANTES_DEL_21} (anterior al #21): '
                      f'{res.stderr.decode(errors="replace").strip()}')
    src = res.stdout
    destino = Path(settings.BASE_DIR) / 'apps/ticket/helpers/_qa_pricing_viejo.py'
    destino.write_bytes(src)
    try:
        spec = importlib.util.spec_from_file_location('apps.ticket.helpers._qa_pricing_viejo', destino)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        destino.unlink()
    return mod


class BordesQATest(Base):
    BORDES = [(timedelta(minutes=4, seconds=59), True),
              (timedelta(minutes=4, seconds=59, microseconds=999000), True),
              (timedelta(minutes=5), False),
              (timedelta(minutes=5, seconds=1), False)]

    def test_misma_regla_en_estadia_sin_cargo_calculate_total_y_precio(self):
        for delta, gratis in self.BORDES:
            for adj in (None, self.pct, self.fijo, self.total100):
                with self.subTest(estadia=str(delta), ajuste=adj and adj.label):
                    t = self.abierto(minutos=10)
                    momento = t.entry_time + delta
                    self.assertEqual(estadia_sin_cargo(t, momento), gratis)
                    self.assertEqual(t.calculate_total(checkout_time=momento) == 0, gratis)
                    total = precio_con_descuento(t, adj, momento)
                    if gratis:
                        self.assertEqual(total, 0)
                    elif adj is self.fijo:
                        self.assertEqual(total, Decimal('13000'))
                    else:
                        self.assertGreater(total if adj is not self.total100 else 1, 0)

    def test_close_free_borde_con_premarcado(self):
        c = self.caja()
        t = self.premarcado(self.fijo, minutos=0, patente='BRD001')
        type(t).objects.filter(pk=t.pk).update(entry_time=now() - timedelta(minutes=4, seconds=55))
        self.assertEqual(c.put(f'/api/ticket/{t.pk}/close-free/', {}, format='json').status_code, 200)
        t2 = self.premarcado(self.fijo, minutos=0, patente='BRD002')
        type(t2).objects.filter(pk=t2.pk).update(entry_time=now() - timedelta(minutes=5))
        self.assertEqual(c.put(f'/api/ticket/{t2.pk}/close-free/', {}, format='json').status_code, 400)
        t2.refresh_from_db()
        self.assertEqual(t2.status, 'OPEN')


class ComparacionConAnteriorQATest(Base):
    ESTADIAS = [0, 1, 3, 4.99, 5, 5.01, 6, 30, 61, 95, 199, 200, 400, 719, 720, 1439, 1440, 1441, 2000, 4400]

    def test_solo_cambia_fijo_con_menos_de_5_minutos(self):
        viejo = _pricing_viejo(self)
        cambios = []
        for minutos in self.ESTADIAS:
            for adj in (None, self.pct, self.pct10, self.fijo, self.total100):
                t = self.abierto(minutos=10)
                momento = t.entry_time + timedelta(minutes=minutos)
                antes = viejo.calcular_precio(t, adj, momento)
                ahora = calcular_precio(t, adj, momento)
                if minutos >= 5:
                    with self.subTest(minutos=minutos, ajuste=adj and adj.label):
                        self.assertEqual(ahora, antes)
                elif ahora['total'] != antes['total']:
                    cambios.append((minutos, adj.label, antes['total'], ahora['total']))
        # Con menos de 5 minutos el único total que cambia es el de la tarifa fija.
        self.assertEqual({(c[1], c[3]) for c in cambios}, {('EVENTO', Decimal('0'))})
        self.assertEqual({c[0] for c in cambios}, {0, 1, 3, 4.99})


class CajaHoraCongeladaQATest(Base):
    """Lo que manda finish.js en cada camino, contra /close/ real (#21, re-test 9c13d43)."""

    def cerrar(self, t, congelada, adjustment_id):
        return self.caja().put(f'/api/ticket/{t.pk}/close/', {
            'payment_method': 'CASH', 'vehicle_type_id': self.vt.id,
            'checkout_time': congelada.isoformat(), 'amount_override': None,
            'adjustment_id': adjustment_id}, format='json')

    def test_pantalla_a_las_4_30_clic_a_las_5_30_queda_en_cero(self):
        from apps.billing.models import Factura
        for adj, patente in ((self.fijo, 'QF001'), (self.pct, 'QP001'), (self.total100, 'QT001')):
            with self.subTest(ajuste=adj.label):
                t = self.premarcado(adj, minutos=0, patente=patente)
                type(t).objects.filter(pk=t.pk).update(entry_time=now() - timedelta(minutes=5, seconds=30))
                t.refresh_from_db()
                congelada = t.entry_time + timedelta(minutes=4, seconds=30)
                self.assertEqual(precio_con_descuento(t, adj, congelada), 0)  # lo que muestra la pantalla
                r = self.cerrar(t, congelada, None)  # premarkedSinCargo() => adjustment_id null
                self.assertEqual(r.status_code, 200, r.content)
                t.refresh_from_db()
                self.assertEqual((t.status, t.total_amount), ('CLOSED', 0))
                self.assertIsNone(t.discount)
                self.assertEqual(t.premarked_discount, adj)
                self.assertFalse(Factura.objects.filter(ticket=t).exists())

    def test_5_minutos_o_mas_con_premarcado_cobra_con_descuento(self):
        for adj, minutos, patente in ((self.fijo, 6, 'QF002'), (self.pct, 30, 'QP002'), (self.fijo, 400, 'QF003')):
            with self.subTest(ajuste=adj.label, minutos=minutos):
                t = self.premarcado(adj, minutos=minutos, patente=patente)
                congelada = now()
                esperado = precio_con_descuento(t, adj, congelada)
                self.assertGreater(esperado, 0)
                r = self.cerrar(t, congelada, adj.id)  # premarkedSinCargo() false => se manda
                self.assertEqual(r.status_code, 200, r.content)
                t.refresh_from_db()
                self.assertEqual(t.total_amount, esperado)
                self.assertEqual(t.discount, adj)

    def test_ajuste_a_mano_con_menos_de_5_minutos_se_cobra(self):
        t = self.abierto(minutos=3, patente='QM001')  # sin pre-marcado: el cajero elige el fijo
        r = self.cerrar(t, now(), self.fijo.id)
        self.assertEqual(r.status_code, 200, r.content)
        t.refresh_from_db()
        self.assertEqual(t.total_amount, Decimal('13000'))
        self.assertEqual(t.discount, self.fijo)
