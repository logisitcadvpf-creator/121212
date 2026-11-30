"""Los archivos de pantalla llevan versión en la dirección, para que el navegador no use uno viejo."""
import os
import shutil
import tempfile
import time

from django.test import SimpleTestCase, override_settings

from core.storage import VersionedStaticFilesStorage


class VersionDeArchivosTest(SimpleTestCase):
    def setUp(self):
        self.raiz = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.raiz, ignore_errors=True)
        os.makedirs(os.path.join(self.raiz, 'build/js'))
        self.archivo = os.path.join(self.raiz, 'build/js/panel.js')
        with open(self.archivo, 'w') as f:
            f.write('viejo')

    def url(self):
        with override_settings(STATIC_ROOT=self.raiz, STATIC_URL='/static/'):
            return VersionedStaticFilesStorage().url('build/js/panel.js')

    def test_lleva_version(self):
        self.assertRegex(self.url(), r'^/static/build/js/panel\.js\?v=\d+$')

    def test_si_el_archivo_cambia_cambia_la_direccion(self):
        antes = self.url()
        with open(self.archivo, 'w') as f:
            f.write('nuevo')
        nuevo = time.time() + 60
        os.utime(self.archivo, (nuevo, nuevo))
        self.assertNotEqual(self.url(), antes)

    def test_si_no_cambia_la_direccion_es_la_misma(self):
        self.assertEqual(self.url(), self.url())

    def test_sin_el_archivo_queda_sin_version(self):
        with override_settings(STATIC_ROOT=self.raiz, STATIC_URL='/static/'):
            self.assertEqual(VersionedStaticFilesStorage().url('no/existe.js'), '/static/no/existe.js')
