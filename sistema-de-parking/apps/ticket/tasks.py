"""
Tareas asíncronas de Celery para la aplicación de tickets.

Este módulo contiene las tareas que Celery ejecuta de forma asíncrona o programada,
como la limpieza automática de imágenes de tickets cerrados antiguos.
"""

import os
import logging
from celery import shared_task
from django.utils import timezone
from .models import Ticket
from apps.settings.models import ImageCleanupSettings
from .helpers.limpieza_imagenes import limpiar_fotos_viejas, texto_por_tipo

logger = logging.getLogger(__name__)


@shared_task(
    name='apps.ticket.tasks.cleanup_old_ticket_images',
    bind=True,
    max_retries=3,
    default_retry_delay=300  # 5 minutos
)
def cleanup_old_ticket_images(self):
    """
    Tarea programada que limpia las fotos de tickets cerrados o anulados antiguos.

    Esta tarea se ejecuta automáticamente según el schedule configurado en
    CELERY_BEAT_SCHEDULE (por defecto: domingos a las 3:00 AM).

    Lee la configuración de ImageCleanupSettings para determinar:
    - Si la limpieza está habilitada (is_enabled)
    - Cuántos días de retención usar (retention_days)

    Borra las tres fotos del ticket (entrada OCR, categoría y salida por barrera),
    NO los registros de tickets. La lógica está en helpers/limpieza_imagenes.py.
    Actualiza las estadísticas en ImageCleanupSettings después de ejecutarse.

    Returns:
        dict: Resultado de la ejecución con estadísticas
    """
    try:
        logger.info("Iniciando tarea de limpieza de imágenes de tickets cerrados")

        # Cargar configuración
        cleanup_settings = ImageCleanupSettings.load()

        # Verificar si la limpieza está habilitada
        if not cleanup_settings.is_enabled:
            logger.info("Limpieza de imágenes deshabilitada en la configuración")
            return {
                'status': 'skipped',
                'reason': 'Limpieza deshabilitada en configuración',
                'images_deleted': 0
            }

        retention_days = cleanup_settings.retention_days
        logger.info(f"Configuración: retención de {retention_days} días")

        resumen = limpiar_fotos_viejas(retention_days)
        cutoff_date = resumen['cutoff_date']

        if resumen['tickets'] == 0:
            logger.info("No se encontraron imágenes antiguas para eliminar")
            return {
                'status': 'success',
                'images_deleted': 0,
                'images_deleted_by_type': resumen['por_tipo'],
                'message': 'No se encontraron imágenes antiguas'
            }

        deleted_images = resumen['total']

        # Actualizar estadísticas en la configuración
        cleanup_settings.last_cleanup = timezone.now()
        cleanup_settings.last_cleanup_count = deleted_images
        cleanup_settings.total_cleaned += deleted_images
        cleanup_settings.save()

        result = {
            'status': 'success',
            'images_deleted': deleted_images,
            'images_deleted_by_type': resumen['por_tipo'],
            'freed_space_mb': round(resumen['bytes'] / (1024 * 1024), 2),
            'tickets_processed': resumen['tickets'],
            'failed_deletions': len(resumen['fallos']),
            'retention_days': retention_days,
            'cutoff_date': cutoff_date.isoformat()
        }

        logger.info(
            f"Limpieza completada: {deleted_images} imágenes eliminadas "
            f"({texto_por_tipo(resumen)}), {result['freed_space_mb']} MB liberados"
        )

        if resumen['fallos']:
            logger.warning(f"Hubo {len(resumen['fallos'])} fallos durante la limpieza")
            result['failed_deletions_detail'] = resumen['fallos'][:5]  # Solo primeros 5

        return result

    except Exception as exc:
        logger.error(f"Error en tarea de limpieza: {str(exc)}", exc_info=True)
        # Reintentar la tarea en caso de error
        raise self.retry(exc=exc)




@shared_task(
    name='apps.ticket.tasks.cleanup_pedestal_captures',
    bind=True,
    max_retries=3,
    default_retry_delay=300
)
def cleanup_pedestal_captures(self, retention_days=30):
    """
    Tarea programada que limpia imagenes de capturas del pedestal de abonados.

    Esta tarea elimina archivos .jpg del directorio captures/ que sean mas antiguos
    que retention_days dias. Por defecto elimina capturas de mas de 30 dias.

    Args:
        retention_days (int): Dias de retencion (default: 30)

    Returns:
        dict: Resultado de la ejecucion con estadisticas
    """
    try:
        import glob
        from pathlib import Path
        from datetime import datetime, timedelta

        logger.info("Iniciando limpieza de capturas del pedestal de abonados")

        # 1. Limpiar FrequentClientEvent antiguos (con sus imágenes en media/)
        try:
            from apps.ticket.models import FrequentClientEvent
            deleted_events = FrequentClientEvent.cleanup_old_events(days=retention_days)
            logger.info(f"FrequentClientEvent: {deleted_events} eventos eliminados (>{retention_days} días)")
        except Exception as e:
            logger.warning(f"Error limpiando FrequentClientEvent: {e}")

        # Directorio de capturas (relativo a la raiz del proyecto)
        captures_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'captures')

        if not os.path.exists(captures_dir):
            logger.warning(f"Directorio de capturas no existe: {captures_dir}")
            return {
                'status': 'skipped',
                'reason': 'Directorio de capturas no existe',
                'files_deleted': 0
            }

        # Calcular fecha de corte
        cutoff_date = datetime.now() - timedelta(days=retention_days)
        logger.info(f"Eliminando capturas anteriores a: {cutoff_date}")

        # Buscar archivos .jpg en el directorio
        pattern = os.path.join(captures_dir, '*.jpg')
        all_files = glob.glob(pattern)

        if not all_files:
            logger.info("No hay capturas para procesar")
            return {
                'status': 'success',
                'files_deleted': 0,
                'message': 'No hay capturas en el directorio'
            }

        # Filtrar archivos antiguos
        deleted_files = 0
        freed_space = 0
        failed_deletions = []

        for file_path in all_files:
            try:
                # Obtener fecha de modificacion del archivo
                file_mtime = datetime.fromtimestamp(os.path.getmtime(file_path))

                if file_mtime < cutoff_date:
                    # Obtener tamanio antes de eliminar
                    file_size = os.path.getsize(file_path)

                    # Eliminar archivo
                    os.remove(file_path)
                    deleted_files += 1
                    freed_space += file_size

                    logger.debug(f"Captura eliminada: {os.path.basename(file_path)} ({file_size / 1024:.2f} KB)")

            except Exception as e:
                failed_deletions.append({
                    'file': os.path.basename(file_path),
                    'error': str(e)
                })
                logger.warning(f"Error al eliminar {file_path}: {str(e)}")

        result = {
            'status': 'success',
            'files_deleted': deleted_files,
            'freed_space_mb': round(freed_space / (1024 * 1024), 2),
            'total_files': len(all_files),
            'failed_deletions': len(failed_deletions),
            'retention_days': retention_days,
            'cutoff_date': cutoff_date.isoformat()
        }

        logger.info(
            f"Limpieza de capturas completada: {deleted_files} archivos eliminados, "
            f"{result['freed_space_mb']} MB liberados"
        )

        if failed_deletions:
            logger.warning(f"Hubo {len(failed_deletions)} fallos durante la limpieza")
            result['failed_deletions_detail'] = failed_deletions[:5]

        return result

    except Exception as exc:
        logger.error(f"Error en tarea de limpieza de capturas: {str(exc)}", exc_info=True)
        raise self.retry(exc=exc)

@shared_task(name='apps.ticket.tasks.test_celery')
def test_celery():
    """
    Tarea de prueba para verificar que Celery funciona correctamente.

    Uso:
        from apps.ticket.tasks import test_celery
        test_celery.delay()
    """
    logger.info("Tarea de prueba ejecutada exitosamente")
    return {
        'status': 'success',
        'message': 'Celery está funcionando correctamente',
        'timestamp': timezone.now().isoformat()
    }


@shared_task(name='apps.ticket.tasks.reconcile_self_checkout_payments')
def reconcile_self_checkout_payments():
    """
    Cada 2 minutos (CELERY_BEAT_SCHEDULE): cierra los tickets que se pagaron por
    Mercado Pago en el autocobro pero que el kiosco no llegó a confirmar (el
    cliente canceló, la pantalla se reinició o se cortó internet). Sin esto,
    el ticket pagado quedaría abierto y en caja se le cobraría de nuevo.
    """
    from .helpers.self_checkout_payments import reconcile_pending_payments
    stats = reconcile_pending_payments()
    if stats.get('closed') or stats.get('errors') or stats.get('avisos'):
        logger.info(f"[AUTOCOBRO] Conciliación: {stats}")
    return stats
