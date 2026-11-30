"""
Enriquecimiento de tickets vía OCR — capa de desacople.

La creación de un ticket (pedestal de entrada por hora, caja, etc.) NO depende
del OCR: primero se crea el ticket y se abre la barrera, y recién después —de
forma opcional y en segundo plano— este módulo intenta completar patente, tipo
de vehículo e imágenes con lo que el OCR haya detectado.

Todo lo específico del OCR vive acá y en ningún otro lado:
  - qué cámaras se consultan   → settings.OCR_CAMERA_*
  - cómo se mapea el tipo de    → settings.OCR_VEHICLE_TYPE_MAP
    vehículo del OCR a VehicleType
  - el protocolo Redis          → apps.ticket.ocr_redis_client.OCRRedisClient

Si settings.OCR_ENRICHMENT_ENABLED es False, el enriquecimiento es no-op: el
ticket queda tal cual se creó (con su patente provisoria) y solo se publica el
SSE para que aparezca en el panel. Así el sistema de tickets funciona aunque no
haya OCR instalado o configurado.
"""

import json
import logging
import threading
import time

from django.conf import settings

from core.redis_pool import get_redis

logger = logging.getLogger('apps')

# Roles del flujo del parking (deben coincidir con apps.settings.models.OCRCameraRole).
ROLE_ENTRY_PLATE = 'ENTRY_PLATE'
ROLE_ENTRY_CATEGORY = 'ENTRY_CATEGORY'
ROLE_SUBSCRIBER_ENTRY = 'SUBSCRIBER_ENTRY'
ROLE_SUBSCRIBER_EXIT = 'SUBSCRIBER_EXIT'


def resolve_camera(role, fallback=None):
    """Nombre de la cámara asignada a un rol del parking.

    Precedencia: cámara asignada en el panel (BD) → default de settings → fallback.
    Es robusto: si la tabla no existe (sin migrar) o falla la BD, no rompe; usa el
    fallback. Lo consumen el enriquecimiento de tickets y el flujo de abonados.
    """
    try:
        from apps.settings.models import OCRCamera
        name = OCRCamera.get_camera(role)
        if name:
            return name
    except Exception:
        pass
    return fallback


# Última patente usada para crear un ticket desde el pedestal. Si el OCR devuelve
# la misma patente consecutivamente, se descarta para evitar tickets duplicados.
_last_entry_plate = None
_last_entry_plate_lock = threading.Lock()


def _vehicle_type_map():
    return getattr(settings, 'OCR_VEHICLE_TYPE_MAP', {}) or {}


def _publish_ticket_created_sse(ticket):
    """Publica el evento SSE para que el panel muestre el ticket en la tabla."""
    try:
        get_redis().publish('tickets:events', json.dumps({
            'event': 'ticket_created',
            'ticket_id': ticket.id,
            'ticket_number': ticket.ticket_number,
            'license_plate': ticket.license_plate,
            'vehicle_type': ticket.vehicle_type.label if ticket.vehicle_type else None,
            'entry_time': ticket.entry_time.isoformat(),
            'status': ticket.status,
            'timestamp': ticket.entry_time.isoformat(),
            'source': 'pedestal',
        }))
        logger.info(f"[OCR ENRICH] SSE ticket_created publicado: {ticket.ticket_number} | {ticket.license_plate}")
    except Exception as e:
        logger.warning(f"[OCR ENRICH] Error publicando SSE: {e}")


def _pedestal_cameras(pedestal_slug):
    """(cam_patente, cam_categoria) del Pedestal por slug, o (None, None).

    Permite que cada pedestal (ej: entrada-1, entrada-2) enriquezca con SU cámara,
    en vez del rol global único. Robusto: si no hay slug/pedestal/cámara, devuelve
    None y el caller cae al rol global.
    """
    if not pedestal_slug:
        return None, None
    try:
        from apps.settings.models import Pedestal
        ped = Pedestal.resolve(slug=pedestal_slug)
        if ped:
            return (ped.camera_patente or None), (ped.camera_categoria or None)
    except Exception:
        pass
    return None, None


def enrich_entry_ticket_async(ticket_id, pedestal_slug=None):
    """Lanza en segundo plano el enriquecimiento OCR de un ticket de entrada.

    Nunca bloquea ni propaga errores al llamador (la creación del ticket / el
    pedestal ya respondieron). Es seguro llamarlo siempre: si el OCR está
    deshabilitado, igual publica el SSE y registra auditoría.

    `pedestal_slug` permite resolver las cámaras del pedestal concreto (entrada-1 /
    entrada-2). Si es None, se usan las cámaras de los roles globales (compat master).
    """
    threading.Thread(target=_enrich_entry_ticket, args=(ticket_id, pedestal_slug), daemon=True).start()


def _enrich_entry_ticket(ticket_id, pedestal_slug=None):
    import django.db
    try:
        from apps.ticket.models import Ticket
        ticket = Ticket.objects.get(id=ticket_id)

        if getattr(settings, 'OCR_ENRICHMENT_ENABLED', True):
            _apply_ocr_to_entry_ticket(ticket, pedestal_slug=pedestal_slug)
        else:
            # OCR desacoplado/apagado: el ticket queda como se creó.
            _publish_ticket_created_sse(ticket)

        _audit_pedestal_creation(ticket)

    except Exception as e:
        logger.error(f"[OCR ENRICH] Error enriqueciendo ticket {ticket_id}: {e}", exc_info=True)
    finally:
        django.db.close_old_connections()


def _apply_ocr_to_entry_ticket(ticket, pedestal_slug=None):
    """Consulta el OCR (patente + categorización en paralelo) y actualiza el ticket.

    Replica el comportamiento histórico del pedestal de entrada, pero leyendo los
    nombres de cámara desde el Pedestal (por slug) → settings → fallback. Así cada
    entrada usa su propia cámara sin nada hardcodeado.
    """
    from apps.ticket.models import VehicleType
    from apps.ticket.ocr_redis_client import get_ocr_client
    from django.core.files.base import ContentFile
    from django.utils.timezone import now

    ped_plate, ped_category = _pedestal_cameras(pedestal_slug)
    cam_plate = ped_plate or resolve_camera(ROLE_ENTRY_PLATE, getattr(settings, 'OCR_CAMERA_ENTRY_PLATE', 'ocr 1'))
    cam_category = ped_category or resolve_camera(ROLE_ENTRY_CATEGORY, getattr(settings, 'OCR_CAMERA_ENTRY_CATEGORY', 'Categorizacion'))

    ocr_client = get_ocr_client()
    frame_plate = frame_category = None

    def _fetch_plate():
        nonlocal frame_plate
        frame_plate = ocr_client.request_current_frame(camera_name=cam_plate)

    def _fetch_category():
        nonlocal frame_category
        frame_category = ocr_client.request_current_frame(camera_name=cam_category)

    t_ocr = time.perf_counter()
    t1 = threading.Thread(target=_fetch_plate, daemon=True)
    t2 = threading.Thread(target=_fetch_category, daemon=True)
    t1.start(); t2.start()
    t1.join(); t2.join()
    logger.info(f"[OCR ENRICH] OCR respondió en {(time.perf_counter() - t_ocr) * 1000:.0f} ms")

    fields_to_update = []

    if frame_plate:
        metadata = frame_plate.get('metadata', {})
        image_data = frame_plate.get('image_data')
        cam = metadata.get('camera_name')
        license_plate = metadata.get('license_plate') if cam == cam_plate else None
        ocr_vehicle_type = metadata.get('vehicle_type')

        if license_plate:
            license_plate = license_plate.replace(' ', '').upper().strip()
            global _last_entry_plate
            with _last_entry_plate_lock:
                if license_plate == _last_entry_plate:
                    logger.warning(f"[OCR ENRICH] Patente duplicada '{license_plate}', ignorada")
                    license_plate = None
                else:
                    _last_entry_plate = license_plate
            if license_plate:
                ticket.license_plate = license_plate
                fields_to_update.append('license_plate')
                logger.info(f"[OCR ENRICH] Patente detectada: {license_plate}")

        if ocr_vehicle_type:
            code = _vehicle_type_map().get(ocr_vehicle_type)
            if code:
                try:
                    ticket.vehicle_type = VehicleType.objects.get(code=code)
                    fields_to_update.append('vehicle_type')
                except VehicleType.DoesNotExist:
                    pass

        if fields_to_update:
            ticket.save(update_fields=fields_to_update)

        # Publicar SSE ahora que la patente está actualizada → la tabla muestra el dato real
        _publish_ticket_created_sse(ticket)

        if image_data:
            try:
                filename = f"pedestal_{ticket.id}_{now().strftime('%Y%m%d_%H%M%S')}.jpg"
                ticket.entry_image.save(filename, ContentFile(image_data), save=True)
                logger.info(f"[OCR ENRICH] Imagen patente guardada: {filename}")
            except Exception as e:
                logger.error(f"[OCR ENRICH] Error guardando imagen patente: {e}")

        try:
            if ocr_client.send_clear_detection_command(cam_plate):
                logger.info(f"[OCR ENRICH] clear_detection enviado a {cam_plate}")
            else:
                logger.warning(f"[OCR ENRICH] No se pudo enviar clear_detection a {cam_plate}")
        except Exception as e:
            logger.warning(f"[OCR ENRICH] Error enviando clear_detection a {cam_plate}: {e}")
    else:
        logger.warning("[OCR ENRICH] OCR sin respuesta (timeout)")
        # Publicar SSE igualmente para que el ticket aparezca en la tabla
        _publish_ticket_created_sse(ticket)

    if frame_category:
        image_data_cat = frame_category.get('image_data')
        if image_data_cat:
            try:
                filename = f"pedestal_cat_{ticket.id}_{now().strftime('%Y%m%d_%H%M%S')}.jpg"
                ticket.entry_image_category.save(filename, ContentFile(image_data_cat), save=True)
                logger.info(f"[OCR ENRICH] Imagen categorización guardada: {filename}")
            except Exception as e:
                logger.error(f"[OCR ENRICH] Error guardando imagen categorización: {e}")
    else:
        logger.warning("[OCR ENRICH] Cámara de categorización sin respuesta (timeout)")


def _audit_pedestal_creation(ticket):
    try:
        from django.contrib.auth.models import User
        from apps.audit.models import AuditLog
        sistema_user = User.objects.get(username='sistema_pedestal')
        AuditLog.log_change(
            instance=ticket,
            user=sistema_user,
            action='CREATE',
            changes={},
            reason='Ticket creado desde pedestal de bienvenida',
            request=None,
        )
    except Exception as e:
        logger.warning(f"[OCR ENRICH] Error registrando auditoría: {e}")
