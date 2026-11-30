"""QA #12: el criterio de selección no cambia, no se dispara save()/señales y el comando respeta la configuración."""
import os
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.files.storage import FileSystemStorage
from django.core.management import call_command
from django.db.models.signals import post_save, pre_save
from django.utils.timezone import now

from apps.settings.models import ImageCleanupSettings
from apps.ticket.models import Ticket
from apps.ticket.tasks import cleanup_old_ticket_images
from apps.ticket.tests_limpieza_imagenes import CAMPOS, Base


class CriterioIgualAlAnteriorTest(Base):
    """Antes: status in (CLOSED, ANULADO), exit_time no nulo y exit_time < corte. Debe seguir igual."""

    def test_se_mide_por_exit_time_y_no_por_entry_time(self):
        # Entró hace 60 días pero se cobró hace 2: no se toca.
        t = self.ticket(dias_atras=2)
        Ticket.objects.filter(pk=t.pk).update(entry_time=now() - timedelta(days=60))
        cleanup_old_ticket_images()
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertTrue(getattr(t, campo), campo)

    def test_cerrado_sin_exit_time_no_se_toca(self):
        t = self.ticket(dias_atras=40)
        Ticket.objects.filter(pk=t.pk).update(exit_time=None, entry_time=now() - timedelta(days=60))
        cleanup_old_ticket_images()
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertTrue(getattr(t, campo), campo)

    def test_abierto_viejo_con_exit_time_no_se_toca(self):
        # OPEN con exit_time viejo (p. ej. recalculado) sigue excluido como antes.
        t = self.ticket(dias_atras=40, status='OPEN')
        self.assertIsNotNone(t.exit_time)
        cleanup_old_ticket_images()
        t.refresh_from_db()
        self.assertTrue(t.entry_image)


class SinSaveNiSenalesTest(Base):
    def test_no_dispara_save_ni_senales_de_ticket(self):
        t = self.ticket(dias_atras=40)
        recibidas = []

        def receptor(sender, **kw):
            recibidas.append(sender)

        pre_save.connect(receptor, sender=Ticket)
        post_save.connect(receptor, sender=Ticket)
        self.addCleanup(pre_save.disconnect, receptor, sender=Ticket)
        self.addCleanup(post_save.disconnect, receptor, sender=Ticket)
        with mock.patch.object(Ticket, 'save', autospec=True) as save:
            cleanup_old_ticket_images()
        save.assert_not_called()
        self.assertEqual(recibidas, [])
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)

    def test_solo_cambian_los_campos_de_foto(self):
        t = self.ticket(dias_atras=40)
        campos = [f.attname for f in Ticket._meta.concrete_fields if f.attname not in CAMPOS]
        antes = Ticket.objects.filter(pk=t.pk).values(*campos).get()
        cleanup_old_ticket_images()
        despues = Ticket.objects.filter(pk=t.pk).values(*campos).get()
        self.assertEqual(antes, despues)


class FalloParcialTest(Base):
    def test_si_una_foto_no_se_puede_borrar_las_otras_si_y_el_campo_queda(self):
        t = self.ticket(dias_atras=40)
        rutas = {c: getattr(t, c).path for c in CAMPOS}
        original = FileSystemStorage.delete

        def delete(storage, name):
            if 'exit_images' in name:
                raise PermissionError('archivo en uso')
            return original(storage, name)

        with mock.patch.object(FileSystemStorage, 'delete', delete):
            r = cleanup_old_ticket_images()
        t.refresh_from_db()
        self.assertFalse(t.entry_image)
        self.assertFalse(t.entry_image_category)
        self.assertTrue(t.gate_exit_image)
        self.assertTrue(os.path.exists(rutas['gate_exit_image']))
        self.assertEqual(r['failed_deletions'], 1)
        self.assertEqual(r['images_deleted'], 2)
        self.assertEqual(r['images_deleted_by_type']['gate_exit_image'], 0)


class ComandoConfiguracionTest(Base):
    def test_comando_deshabilitado_no_borra(self):
        cfg = ImageCleanupSettings.load()
        cfg.is_enabled = False
        cfg.save()
        t = self.ticket(dias_atras=40)
        out = StringIO()
        call_command('cleanup_ticket_images', stdout=out)
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertTrue(getattr(t, campo), campo)
        self.assertIn('deshabilitada', out.getvalue())

    def test_force_days_sobrescribe_la_retencion(self):
        # Retención configurada 30 días; ticket de 10 días; --force-days=5 lo limpia.
        t = self.ticket(dias_atras=10)
        call_command('cleanup_ticket_images', '--force-days=5', stdout=StringIO())
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)

    def test_comando_limpia_anulado(self):
        t = self.ticket(dias_atras=40, status='ANULADO')
        out = StringIO()
        call_command('cleanup_ticket_images', stdout=out)
        t.refresh_from_db()
        for campo in CAMPOS:
            self.assertFalse(getattr(t, campo), campo)
        self.assertIn('Foto de entrada (OCR): 1', out.getvalue())
