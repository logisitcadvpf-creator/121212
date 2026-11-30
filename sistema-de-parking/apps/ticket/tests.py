import sys
from unittest.mock import MagicMock

# El script pedestal_frecuentes.py importa psycopg2 en el top level
# pero el venv de Django no lo tiene (usa otro driver).
# Lo mockeamos antes de importar el módulo del pedestal.
if 'psycopg2' not in sys.modules:
    sys.modules['psycopg2'] = MagicMock()

from django.test import TransactionTestCase

from apps.ticket.models import FrequentClientEvent


def _load_pedestal_class():
    """
    Importa PedestalFrecuentes con las dependencias de sistema mockeadas.
    Se cachea en sys.modules para no reimportar en cada test.
    """
    module_name = '_pedestal_test_module'
    if module_name in sys.modules:
        return sys.modules[module_name].PedestalFrecuentes

    import importlib.util, os

    path = os.path.normpath(
        os.path.join(os.path.dirname(__file__), '..', '..', 'pedestal_frecuentes.py')
    )
    spec = importlib.util.spec_from_file_location(module_name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules[module_name] = mod
    return mod.PedestalFrecuentes


class SaveEventToDbNoSubscriberTest(TransactionTestCase):
    """
    Verifica que save_event_to_db NO guarda en DB los eventos
    ENTRY_NO_SUBSCRIBER (lecturas OCR de entrada sin coincidencia).

    Regresión: antes del fix se guardaban igual, generando miles de registros
    inútiles (5946 en producción). El fix agrega un early-return tras determinar
    el event_type, antes del event.save().
    """

    def setUp(self):
        PedestalClass = _load_pedestal_class()
        self.pedestal = PedestalClass.__new__(PedestalClass)
        # redis_client=None desactiva la publicación SSE en _publish_event_to_redis
        self.pedestal.redis_client = None

    def _call_save_event(self, **kwargs):
        """Llama a save_event_to_db directamente (TransactionTestCase no usa bloque atómico)."""
        self.pedestal.save_event_to_db(**kwargs)

    # ------------------------------------------------------------------
    # NO_SUBSCRIBER → NO se guarda
    # ------------------------------------------------------------------

    def test_entry_no_subscriber_no_se_guarda_en_db(self):
        """Lectura OCR de entrada sin abonado → no debe crear ningún registro."""
        before = FrequentClientEvent.objects.count()

        self._call_save_event(
            license_plate='ABC123',
            camera_name='Entrada abonado',
            subscriber_data=None,
            is_success=False,
        )

        self.assertEqual(
            FrequentClientEvent.objects.count(), before,
            "ENTRY_NO_SUBSCRIBER no debe guardarse en la base de datos",
        )

    # ------------------------------------------------------------------
    # Eventos válidos → SÍ se guardan
    # ------------------------------------------------------------------

    def _subscriber_data(self, plate='TST001'):
        """Datos mínimos de abonado (id=9999 no existe en DB → subscriber=None en el evento)."""
        return {
            'id': 9999,
            'full_name': 'Test Abonado',
            'license_plate': plate,
            'subscription_end': None,
            'subscription_status': 'valid',
        }

    def test_entry_success_se_guarda_en_db(self):
        """Entrada exitosa de abonado válido → crea registro ENTRY_SUCCESS."""
        before = FrequentClientEvent.objects.count()

        self._call_save_event(
            license_plate='TST001',
            camera_name='Entrada abonado',
            subscriber_data=self._subscriber_data('TST001'),
            is_success=True,
        )

        self.assertEqual(FrequentClientEvent.objects.count(), before + 1)
        evento = FrequentClientEvent.objects.latest('created_at')
        self.assertEqual(evento.event_type, 'ENTRY_SUCCESS')

    def test_entry_denied_se_guarda_en_db(self):
        """Entrada denegada de abonado (ej: vencido) → crea registro ENTRY_DENIED."""
        before = FrequentClientEvent.objects.count()

        self._call_save_event(
            license_plate='TST002',
            camera_name='Entrada abonado',
            subscriber_data=self._subscriber_data('TST002'),
            is_success=False,
        )

        self.assertEqual(FrequentClientEvent.objects.count(), before + 1)
        evento = FrequentClientEvent.objects.latest('created_at')
        self.assertEqual(evento.event_type, 'ENTRY_DENIED')
