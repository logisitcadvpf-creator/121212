"""Limpieza automática de fotos (#12): entrada, categoría y salida, con la misma retención."""
import os
import shutil
import tempfile
from datetime import timedelta
from io import StringIO

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils.timezone import now

from apps.settings.models import ImageCleanupSettings
from apps.ticket.models import Ticket, VehicleType
from apps.ticket.tasks import cleanup_old_ticket_images

CAMPOS = ('entry_image', 'entry_image_category', 'gate_exit_image')


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.vt = VehicleType.objects.create(code='AUTO_S', label='Auto')

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        ajuste = override_settings(MEDIA_ROOT=self.media)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        cfg = ImageCleanupSettings.load()
        cfg.is_enabled = True
        cfg.retention_days = 30
        cfg.last_cleanup_count = 0
        cfg.total_cleaned = 0
        cfg.save()

    def ticket(self, dias_atras, status='CLOSED', fotos=CAMPOS, patente='AB123CD'):
        t = Ticket.objects.create(license_plate=patente, vehicle_type=self.vt, status=status,
                                  total_amount=1000, payment_method='CASH', exit_time=now())
        for campo in fotos:
            getattr(t, campo).save(f'{campo}.jpg', ContentFile(b'\xff\xd8 foto'), save=False)
        t.save()
        cuando = now() - timedelta(days=dias_atras)
        Ticket.objects.filter(pk=t.pk).update(exit_time=cuando, gate_exit_time=cuando)
        t.refresh_from_db()
        return t

    def rutas(self, t):
        return [getattr(t, c).path for c in CAMPOS if getattr(t, c)]


class TareaTest(Base):
    def test_ticket_viejo_queda_sin_las_tres_fotos_y_se_borran_los_archivos(self):
        t = self.ticket(dias_atras=40)
        rutas = self.rutas(t)
        self.assertEqual(len(rutas), 3)
        self.assertTrue(all(os.path.exists(r) for r in rutas))
        datos_antes = Ticket.objects.filter(pk=t.pk).values(
            'ticket_number', 'status', 'total_amount', 'exit_time', 'gate_exit_time', 'license_plate').get()

        r = cleanup_old_ticket_images()

        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)
        self.assertFalse(any(os.path.exists(x) for x in rutas))
        # El resto del ticket no se toca.
        datos_despues = Ticket.objects.filter(pk=t.pk).values(*datos_antes.keys()).get()
        self.assertEqual(datos_antes, datos_despues)
        self.assertEqual(r['images_deleted'], 3)
        self.assertEqual(r['images_deleted_by_type'],
                         {'entry_image': 1, 'entry_image_category': 1, 'gate_exit_image': 1})
        self.assertEqual(r['tickets_processed'], 1)
        cfg = ImageCleanupSettings.load()
        self.assertEqual(cfg.last_cleanup_count, 3)
        self.assertEqual(cfg.total_cleaned, 3)

    def test_ticket_reciente_conserva_las_tres(self):
        t = self.ticket(dias_atras=5)
        rutas = self.rutas(t)
        r = cleanup_old_ticket_images()
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertTrue(getattr(t, campo), campo)
        self.assertTrue(all(os.path.exists(x) for x in rutas))
        self.assertEqual(r['images_deleted'], 0)

    def test_retencion_de_7_dias(self):
        cfg = ImageCleanupSettings.load()
        cfg.retention_days = 7
        cfg.save()
        viejo = self.ticket(dias_atras=10)
        nuevo = self.ticket(dias_atras=3, patente='CD456EF')
        cleanup_old_ticket_images()
        viejo.refresh_from_db()
        nuevo.refresh_from_db()
        self.assertFalse(viejo.gate_exit_image)
        self.assertTrue(nuevo.gate_exit_image)

    def test_archivo_que_falta_no_rompe_y_limpia_el_campo(self):
        t = self.ticket(dias_atras=40)
        os.remove(t.entry_image_category.path)
        otro = self.ticket(dias_atras=40, patente='CD456EF')
        r = cleanup_old_ticket_images()
        self.assertEqual(r['status'], 'success')
        self.assertEqual(r['failed_deletions'], 0)
        t.refresh_from_db()
        otro.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)
            self.assertFalse(getattr(otro, campo), campo)

    def test_ticket_con_solo_foto_de_salida_o_de_categoria(self):
        solo_salida = self.ticket(dias_atras=40, fotos=('gate_exit_image',))
        solo_categoria = self.ticket(dias_atras=40, fotos=('entry_image_category',), patente='CD456EF')
        r = cleanup_old_ticket_images()
        solo_salida.refresh_from_db()
        solo_categoria.refresh_from_db()
        self.assertFalse(solo_salida.gate_exit_image)
        self.assertFalse(solo_categoria.entry_image_category)
        self.assertEqual(r['images_deleted_by_type'],
                         {'entry_image': 0, 'entry_image_category': 1, 'gate_exit_image': 1})

    def test_anulado_se_limpia_igual_que_cerrado(self):
        t = self.ticket(dias_atras=40, status='ANULADO')
        cleanup_old_ticket_images()
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)

    def test_ticket_abierto_no_se_toca(self):
        t = self.ticket(dias_atras=40, status='OPEN')
        cleanup_old_ticket_images()
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertTrue(getattr(t, campo), campo)

    def test_deshabilitada_no_borra(self):
        cfg = ImageCleanupSettings.load()
        cfg.is_enabled = False
        cfg.save()
        t = self.ticket(dias_atras=40)
        r = cleanup_old_ticket_images()
        self.assertEqual(r['status'], 'skipped')
        t.refresh_from_db()
        self.assertTrue(t.gate_exit_image)


class ComandoTest(Base):
    def test_comando_borra_las_tres_e_informa_por_tipo(self):
        t = self.ticket(dias_atras=40)
        rutas = self.rutas(t)
        out = StringIO()
        call_command('cleanup_ticket_images', stdout=out)
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)
        self.assertFalse(any(os.path.exists(x) for x in rutas))
        texto = out.getvalue()
        self.assertIn('Imágenes eliminadas: 3', texto)
        self.assertIn('Foto de categoría: 1', texto)
        self.assertIn('Foto de salida: 1', texto)

    def test_dry_run_no_borra_nada(self):
        t = self.ticket(dias_atras=40)
        rutas = self.rutas(t)
        out = StringIO()
        call_command('cleanup_ticket_images', '--dry-run', stdout=out)
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertTrue(getattr(t, campo), campo)
        self.assertTrue(all(os.path.exists(x) for x in rutas))
        self.assertIn('Se eliminarían 3 imágenes', out.getvalue())

    def test_comando_con_archivo_faltante(self):
        t = self.ticket(dias_atras=40)
        os.remove(t.gate_exit_image.path)
        out = StringIO()
        call_command('cleanup_ticket_images', '--verbose', stdout=out)
        t.refresh_from_db()
        self.assertFalse(t.gate_exit_image)
        self.assertNotIn('Fallos', out.getvalue())
