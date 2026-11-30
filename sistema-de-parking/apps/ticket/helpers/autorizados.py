"""
Regla de acceso automático (barrera) de los clientes frecuentes por perfil.

La usan los tres caminos que abren solos:
  - entrada por patente: pedestal_frecuentes.py (proceso aparte, datos en un dict
    armado con SQL crudo);
  - salida por patente: auto_exit_barrier.get_active_subscribers;
  - tarjeta: validate_rfid.

Reglas (issue #7):
  - PROPIETARIO o AUTORIZADO desactivado (is_active=False): no abre.
  - AUTORIZADO con subscription_end anterior a ahora: no abre (vencido).
  - AUTORIZADO sin fecha límite (NULL, altas viejas): abre como siempre.
  - FRECUENTE: no cambia nada (esta regla nunca lo frena).

Son funciones puras: no tocan la base ni Redis, para poder testearlas y usarlas
desde el proceso del pedestal sin efectos.
"""
import logging
from datetime import date, datetime, time, timezone

logger = logging.getLogger(__name__)

PERFIL_PROPIETARIO = 'PROPIETARIO'
PERFIL_AUTORIZADO = 'AUTORIZADO'

# Perfiles que, desactivados, no abren la barrera automáticamente.
PERFILES_BLOQUEO_INACTIVO = frozenset({PERFIL_PROPIETARIO, PERFIL_AUTORIZADO})

ACCESO_OK = 'ok'
ACCESO_INACTIVO = 'inactivo'
ACCESO_VENCIDO = 'vencido'


def _como_datetime_aware(valor):
    """Normaliza la fecha límite a datetime con zona (UTC si viene sin zona)."""
    if isinstance(valor, datetime):
        return valor if valor.tzinfo is not None else valor.replace(tzinfo=timezone.utc)
    if isinstance(valor, date):
        # Una fecha sola vale hasta el final de ese día.
        return datetime.combine(valor, time(23, 59, 59), tzinfo=timezone.utc)
    raise TypeError(f'Fecha límite con tipo inesperado: {type(valor).__name__}')


def autorizado_vencido(profile_type, subscription_end, ahora=None):
    """True si es un AUTORIZADO con fecha límite ya pasada.

    Sin fecha límite (None) nunca está vencido. Puede lanzar excepción si la fecha
    viene con un tipo raro: `estado_acceso` la atrapa.
    """
    if profile_type != PERFIL_AUTORIZADO or subscription_end is None:
        return False
    ahora = ahora or datetime.now(timezone.utc)
    return _como_datetime_aware(subscription_end) < ahora


def estado_acceso(profile_type, is_active, subscription_end, ahora=None):
    """Devuelve ACCESO_OK, ACCESO_INACTIVO o ACCESO_VENCIDO.

    El desactivado se resuelve primero y fuera de cualquier try: un desactivado
    nunca abre. Si falla solo la lectura de la fecha, se registra el error y se
    deja el comportamiento anterior (abre), para no dejar a nadie encerrado.
    """
    if profile_type in PERFILES_BLOQUEO_INACTIVO and not is_active:
        return ACCESO_INACTIVO
    try:
        if autorizado_vencido(profile_type, subscription_end, ahora):
            return ACCESO_VENCIDO
    except Exception:
        logger.exception(
            'No se pudo leer la fecha límite (%r) de un %s: se deja pasar como antes',
            subscription_end, profile_type,
        )
    return ACCESO_OK


def puede_abrir(profile_type, is_active, subscription_end, ahora=None):
    """Atajo: True si la regla de perfil deja abrir la barrera."""
    return estado_acceso(profile_type, is_active, subscription_end, ahora) == ACCESO_OK


MENSAJE_FECHA_OBLIGATORIA = 'La fecha límite es obligatoria para los autorizados.'


def error_fecha_limite(profile_type, subscription_end):
    """Validación del alta/edición: el AUTORIZADO necesita fecha límite.

    Devuelve el mensaje de error en español, o None si está bien.
    """
    if profile_type == PERFIL_AUTORIZADO and not subscription_end:
        return MENSAJE_FECHA_OBLIGATORIA
    return None
