"""La columna "Ticket asociado" y que toda renovación de abono deje registro."""
import io
import json
from decimal import Decimal

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.utils.timezone import localdate, now

from apps.billing.conceptos import asociacion
from apps.billing.models import Factura, FiscalConfig
from apps.cashier.models import CashMovement, Shift, WorkDay
from apps.ticket.models import FrequentClient, Ticket, VehicleType


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_superuser('admin', password='x')
        cls.vt = VehicleType.objects.create(code='AUTO_T', label='Auto')
        cls.abonado = FrequentClient.objects.create(
            full_name='JUAN PEREZ', license_plate='AA111AA', vehicle_type=cls.vt,
            monthly_amount=Decimal('50000'), is_active=True, cuit='20-12345678-9',
        )
        cfg = FiscalConfig.load()
        cfg.mock_mode = True
        cfg.punto_venta = 5
        cfg.cuit = '20000000001'
        cfg.save()

    def setUp(self):
        self.client.force_login(self.user)

    def turno(self):
        dia, _ = WorkDay.objects.get_or_create(date=localdate(), defaults={'opened_by': self.user})
        return Shift.objects.create(cashier=self.user, workday=dia, shift_type='FULL')

    def factura(self, descripcion='HORAS', numero=1, **extra):
        return Factura.objects.create(
            historico=True, pv=5, number=numero, total=Decimal('1000'), imp_neto=Decimal('1000'), cashier=self.user, cae='1',
            items=[{'description': descripcion, 'amount': '1000'}], **extra,
        )

    def emitir(self, **extra):
        cuerpo = {
            'cbte_tipo': 6, 'doc_tipo': 99, 'doc_nro': '0', 'customer_name': 'OTRO NOMBRE',
            'items': [{'description': 'Lo que escribió el cajero', 'amount': '50000.00'}],
            'total': '50000.00', 'imp_neto': '50000.00', 'imp_iva': '0.00', 'payment_method': 'EFECTIVO',
            'skip_print': True, **extra,
        }
        return self.client.post('/api/billing/', json.dumps(cuerpo), content_type='application/json')

    def renovar(self, **extra):
        cuerpo = {'month': 12, 'year': 2026, 'payment_method': 'CASH', **extra}
        return self.client.post(f'/ticket/client/{self.abonado.id}/quick-renew/', json.dumps(cuerpo),
                                content_type='application/json')


class ColumnaTest(Base):
    def filas(self):
        r = self.client.get('/billing/api/datatables/')
        self.assertEqual(r.status_code, 200)
        return {f['number']: f for f in r.json()['data']}

    def test_cada_comprobante_dice_lo_que_corresponde(self):
        ticket = Ticket.objects.create(license_plate='CC333CC', vehicle_type=self.vt, ticket_number='T0001')
        pase = Ticket.objects.create(license_plate='DD444DD', vehicle_type=self.vt, ticket_number='T0002',
                                     reentry_until=now())
        self.factura(numero=1, ticket=ticket)
        self.factura(numero=2, ticket=pase)
        self.factura('Abono Noviembre', numero=3)
        self.factura('Lo que sea', numero=4, abono_de='JUAN PEREZ (AA111AA)')
        self.factura('Abono Noviembre', numero=5, cbte_tipo=8)
        self.factura(numero=6, doc_nro='20123456789')
        self.factura(numero=7)
        filas = self.filas()

        def fila(n):
            return filas[f'00005-{n:08d}']

        self.assertEqual((fila(1)['ticket'], fila(1)['ticket_tipo'], fila(1)['ticket_reentrante']),
                         ('T0001', 'ticket', False))
        self.assertTrue(fila(2)['ticket_reentrante'])
        self.assertEqual(fila(3)['ticket'], 'Renovación de abono')
        self.assertEqual(fila(4)['ticket'], 'Renovación de abono')
        self.assertEqual(fila(5)['ticket'], 'NC de renovación de abono')
        self.assertEqual(fila(6)['ticket'], 'Mensualizado')
        self.assertEqual(fila(7)['ticket'], 'Sin ticket asociado')

    def test_la_palabra_abono_cuenta_en_cualquier_lugar_del_item(self):
        for texto in ('ABONO OCTUBRE', 'Pago abono', 'Mensualidad octubre'):
            self.assertEqual(asociacion(self.factura(texto))[0], 'abono', texto)

    def test_buscar_por_numero_de_ticket(self):
        ticket = Ticket.objects.create(license_plate='CC333CC', vehicle_type=self.vt, ticket_number='T0099')
        self.factura(numero=1, ticket=ticket)
        self.factura(numero=2)
        r = self.client.get('/billing/api/datatables/', {'search[value]': 'T0099'}).json()
        self.assertEqual([f['number'] for f in r['data']], ['00005-00000001'])


class RenovacionTest(Base):
    def test_con_factura_queda_marcada_aunque_el_cajero_cambie_el_item(self):
        self.turno()
        r = self.emitir(frequent_client_id=self.abonado.id)
        self.assertEqual(r.status_code, 201, r.content)
        f = Factura.objects.get()
        self.assertEqual(f.abono_de, 'JUAN PEREZ (AA111AA)')
        self.assertEqual(r.json()['ticket_asociado'], 'Renovación de abono')

    def test_sin_turno_no_se_emite_la_factura(self):
        r = self.emitir(frequent_client_id=self.abonado.id)
        self.assertEqual(r.status_code, 400)
        self.assertIn('turno abierto', r.json()['error'])
        self.assertFalse(Factura.objects.exists())

    def test_cliente_inexistente_no_se_emite(self):
        self.turno()
        self.assertEqual(self.emitir(frequent_client_id=999999).status_code, 400)
        self.assertFalse(Factura.objects.exists())

    def test_factura_comun_no_pide_turno_ni_queda_marcada(self):
        r = self.emitir()
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(Factura.objects.get().abono_de, '')

    def test_la_nota_de_credito_hereda_la_marca(self):
        self.turno()
        self.emitir(frequent_client_id=self.abonado.id)
        original = Factura.objects.get()
        r = self.client.post(f'/api/billing/{original.id}/nota-credito/', '{}', content_type='application/json')
        self.assertLess(r.status_code, 300, r.content)
        nc = Factura.objects.exclude(id=original.id).get()
        self.assertEqual(nc.abono_de, original.abono_de)
        self.assertEqual(asociacion(nc)[1], 'NC de renovación de abono')

    def test_sin_turno_la_renovacion_rapida_se_rechaza_y_no_toca_el_cliente(self):
        fin = self.abonado.subscription_end
        for metodo in ('CASH', 'GRATIFICATION', 'CORTESIA'):
            r = self.renovar(payment_method=metodo)
            self.assertEqual(r.status_code, 400, metodo)
        self.abonado.refresh_from_db()
        self.assertEqual(self.abonado.subscription_end, fin)
        self.assertFalse(CashMovement.objects.exists())

    def test_cada_metodo_sin_factura_deja_movimiento(self):
        self.turno()
        for metodo in ('CASH', 'GRATIFICATION', 'CORTESIA'):
            self.assertEqual(self.renovar(payment_method=metodo).status_code, 200, metodo)
        self.assertEqual(CashMovement.objects.filter(description__startswith='Renovación suscripción').count(), 3)

    def test_con_factura_no_duplica_movimiento(self):
        self.turno()
        self.assertEqual(self.renovar(emitir_comprobante=True).status_code, 200)
        self.assertFalse(CashMovement.objects.exists())

    def test_ficha_del_cliente_sin_factura_deja_movimiento(self):
        self.turno()
        r = self.client.post(
            f'/ticket/client/{self.abonado.id}/renew/',
            json.dumps({'subscription_end': '2099-01-10', 'amount': '50000', 'payment_method': 'GRATIFICATION'}),
            content_type='application/json',
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(CashMovement.objects.filter(description__startswith='Renovación suscripción').exists())


class ExcelTest(Base):
    def libro(self):
        r = self.client.get('/dashboard/api/export-month/')
        self.assertEqual(r.status_code, 200)
        return openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)

    def test_la_hoja_abonos_usa_el_criterio_y_facturas_no_cambia(self):
        ticket = Ticket.objects.create(license_plate='CC333CC', vehicle_type=self.vt, ticket_number='T0001')
        self.factura(numero=1, ticket=ticket, customer_name='A')
        self.factura('Otro texto', numero=2, customer_name='B', abono_de='JUAN PEREZ (AA111AA)')
        self.factura(numero=3, customer_name='C')
        libro = self.libro()
        # La hoja Facturas queda como siempre, sin la columna de ticket asociado.
        encabezado = next(f for f in libro['Facturas'].iter_rows(values_only=True) if f[0] == 'Fecha')
        self.assertEqual(encabezado[:7], ('Fecha', 'Tipo', 'Número', 'Cliente', 'Neto', 'IVA', 'Total'))
        filas = {f[3]: f for f in libro['Facturas'].iter_rows(values_only=True) if f[3] in ('A', 'B', 'C')}
        self.assertEqual(set(filas), {'A', 'B', 'C'})
        self.assertEqual(filas['B'][6], 1000)

        abonos = [f for f in libro['Abonos'].iter_rows(values_only=True)]
        renovacion = [f for f in abonos if f[1] == 'JUAN PEREZ (AA111AA)']
        self.assertEqual(len(renovacion), 1)
        self.assertEqual(renovacion[0][2], 'Otro texto')
        self.assertFalse([f for f in abonos if f[1] in ('A', 'C')])


class RenovacionesAnterioresTest(Base):
    """Facturas emitidas antes de la marca: se reconocen por lo que realmente escribían los cajeros."""

    def tipo(self, descripcion='HORAS', total='1000', **extra):
        f = self.factura(descripcion, **extra)
        f.total = Decimal(total)
        f.save()
        return asociacion(f)

    def test_el_mes_escrito_de_cualquier_forma(self):
        for texto in ('Septiembre 2026', 'SEPTIEMBRE', 'septiembre 2026', 'agosto', 'Agosto y Septiembre',
                      'COCHERA MENSUAL'):
            self.assertEqual(self.tipo(texto)[0], 'abono', texto)

    def test_lo_que_no_es_un_mes_no_cuenta(self):
        for texto in ('HORAS', 'ESTADIA', 'ABC123', 'moto', 'ab123cd', 'SUV TAOS'):
            self.assertEqual(self.tipo(texto)[0], 'sin_ticket', texto)

    def test_cuit_de_abonado_con_su_importe_justo(self):
        self.assertEqual(self.tipo(total='50000', doc_nro='20123456789')[0], 'abono')

    def test_nombre_de_abonado_con_su_importe_justo(self):
        self.assertEqual(self.tipo(total='50000', customer_name='juan perez')[0], 'abono')

    def test_abonado_con_otro_importe_no_es_renovacion(self):
        self.assertEqual(self.tipo(total='35000', doc_nro='20123456789')[1], 'Mensualizado')
        self.assertEqual(self.tipo(total='35000', customer_name='JUAN PEREZ')[0], 'sin_ticket')

    def test_el_importe_solo_no_alcanza(self):
        self.assertEqual(self.tipo(total='50000', customer_name='NADIE')[0], 'sin_ticket')

    def test_abonado_sin_importe_cargado(self):
        FrequentClient.objects.filter(id=self.abonado.id).update(monthly_amount=None)
        self.assertEqual(self.tipo(total='50000', customer_name='JUAN PEREZ')[0], 'sin_ticket')

    def test_con_ticket_manda_el_ticket(self):
        ticket = Ticket.objects.create(license_plate='CC333CC', vehicle_type=self.vt, ticket_number='T0005')
        self.assertEqual(self.tipo('Septiembre 2026', ticket=ticket), ('ticket', 'T0005'))


class FacturaPorAfueraTest(Base):
    """Por afuera siempre es "Sin ticket asociado", salvo que se tilde la casilla."""

    def test_no_se_deduce_nada_aunque_parezca_un_abono(self):
        for extra in ({'items': [{'description': 'Septiembre 2026', 'amount': '50000.00'}]},
                      {'items': [{'description': 'Abono Octubre', 'amount': '50000.00'}]},
                      {'doc_tipo': 80, 'doc_nro': '20123456789'},
                      {'customer_name': 'JUAN PEREZ'}):
            r = self.emitir(**extra)
            self.assertEqual(r.status_code, 201, r.content)
            self.assertEqual(r.json()['ticket_asociado'], 'Sin ticket asociado', extra)

    def test_no_entra_en_la_hoja_abonos(self):
        self.emitir(items=[{'description': 'Septiembre 2026', 'amount': '50000.00'}], customer_name='NUEVA')
        r = self.client.get('/dashboard/api/export-month/')
        libro = openpyxl.load_workbook(io.BytesIO(r.content), data_only=True)
        self.assertFalse([f for f in libro['Abonos'].iter_rows(values_only=True) if 'NUEVA' in f])

    def test_con_casilla_sin_extender_no_toca_el_vencimiento(self):
        self.turno()
        fin = self.abonado.subscription_end
        r = self.emitir(frequent_client_id=self.abonado.id, items=[{'description': 'HORAS', 'amount': '50000.00'}])
        self.assertEqual(r.json()['ticket_asociado'], 'Renovación de abono')
        self.abonado.refresh_from_db()
        self.assertEqual(self.abonado.subscription_end, fin)

    def test_con_casilla_y_extender_cambia_el_vencimiento_sin_movimiento(self):
        self.turno()
        r = self.emitir(frequent_client_id=self.abonado.id, extender_hasta='2099-03-10')
        self.assertEqual(r.status_code, 201, r.content)
        self.abonado.refresh_from_db()
        self.assertEqual(self.abonado.subscription_end.astimezone().strftime('%Y-%m-%d'), '2099-03-10')
        self.assertTrue(self.abonado.is_active)
        self.assertFalse(CashMovement.objects.exists())

    def test_fecha_pasada_no_emite_ni_cambia_nada(self):
        self.turno()
        fin = self.abonado.subscription_end
        r = self.emitir(frequent_client_id=self.abonado.id, extender_hasta='2020-01-01')
        self.assertEqual(r.status_code, 400)
        self.assertFalse(Factura.objects.exists())
        self.abonado.refresh_from_db()
        self.assertEqual(self.abonado.subscription_end, fin)

    def test_extender_sin_abonado_no_emite(self):
        self.assertEqual(self.emitir(extender_hasta='2099-03-10').status_code, 400)
        self.assertFalse(Factura.objects.exists())

    def test_la_migracion_deja_lo_anterior_como_historico(self):
        from importlib import import_module
        migracion = import_module('apps.billing.migrations.0007_factura_abono')
        vieja = Factura.objects.create(pv=5, number=1, total=Decimal('1000'), imp_neto=Decimal('1000'),
                                       cashier=self.user, items=[{'description': 'Septiembre 2026', 'amount': '1000'}])
        self.assertEqual(asociacion(vieja)[0], 'sin_ticket')
        from django.apps import apps as registro
        migracion.marcar_historicos(registro, None)
        vieja.refresh_from_db()
        self.assertEqual(asociacion(vieja)[0], 'abono')


class RelacionConElAbonadoTest(Base):
    def renovacion(self):
        self.turno()
        r = self.emitir(frequent_client_id=self.abonado.id)
        self.assertEqual(r.status_code, 201, r.content)
        return Factura.objects.get()

    def test_la_factura_queda_unida_al_abonado(self):
        f = self.renovacion()
        self.assertEqual(f.abonado, self.abonado)
        self.assertEqual(list(self.abonado.facturas_abono.all()), [f])

    def test_la_nota_de_credito_queda_unida_al_mismo_abonado(self):
        f = self.renovacion()
        r = self.client.post(f'/api/billing/{f.id}/nota-credito/', '{}', content_type='application/json')
        self.assertLess(r.status_code, 300, r.content)
        nc = Factura.objects.exclude(id=f.id).get()
        self.assertEqual(nc.abonado, self.abonado)

    def test_factura_por_afuera_sin_casilla_no_tiene_abonado(self):
        self.emitir(customer_name='JUAN PEREZ')
        self.assertIsNone(Factura.objects.get().abonado)

    def test_borrar_el_cliente_no_borra_la_factura_ni_la_etiqueta(self):
        f = self.renovacion()
        self.abonado.delete()
        f.refresh_from_db()
        self.assertIsNone(f.abonado)
        self.assertEqual(f.abono_de, 'JUAN PEREZ (AA111AA)')
        self.assertEqual(asociacion(f)[1], 'Renovación de abono')
