"""Limpieza de fotos de tickets viejos (tarea de Celery y comando manual).

Se borran las tres fotos que guarda un ticket:
- entry_image: foto del OCR en la entrada.
- entry_image_category: foto de la cámara de categoría en la entrada.
- gate_exit_image: foto de la salida por la barrera (helpers/salida_real.py).

Solo se borran el archivo del disco y la referencia en el campo. El ticket y el
resto de sus datos no se tocan. Si el archivo ya no existe, se vacía el campo
igual y se sigue con el siguiente.
"""
import logging
import os

from django.db.models import Q
from django.utils import timezone

from apps.ticket.models import Ticket

logger = logging.getLogger(__name__)

# Campo del modelo -> nombre para el resumen.
CAMPOS_FOTO = (
    ('entry_image', 'Foto de entrada (OCR)'),
    ('entry_image_category', 'Foto de categoría'),
    ('gate_exit_image', 'Foto de salida'),
)

# Un anulado (#4) se limpia igual que un cerrado.
ESTADOS_A_LIMPIAR = ('CLOSED', 'ANULADO')


def fecha_de_corte(retention_days):
    return timezone.now() - timezone.timedelta(days=retention_days)


def tickets_con_fotos_viejas(cutoff_date):
    """Tickets cerrados o anulados antes del corte que tienen al menos una foto."""
    con_alguna_foto = Q()
    for campo, _ in CAMPOS_FOTO:
        con_alguna_foto |= Q(**{f'{campo}__isnull': False}) & ~Q(**{campo: ''})
    return Ticket.objects.filter(
        con_alguna_foto,
        status__in=ESTADOS_A_LIMPIAR,
        exit_time__isnull=False,
        exit_time__lt=cutoff_date,
    ).order_by('pk')


def _tamano(archivo):
    """Tamaño en bytes del archivo, o 0 si no está en el disco."""
    try:
        ruta = archivo.path
        return os.path.getsize(ruta) if os.path.exists(ruta) else 0
    except Exception:
        return 0


def resumen_vacio():
    return {
        'por_tipo': {campo: 0 for campo, _ in CAMPOS_FOTO},
        'total': 0,
        'bytes': 0,
        'tickets': 0,
        'fallos': [],
    }


def limpiar_fotos_ticket(ticket, resumen, dry_run=False):
    """Borra las fotos de un ticket y suma al resumen.

    Cada foto se trata por separado: si una falla, las otras se borran igual.
    En dry_run solo cuenta lo que se borraría.
    """
    vaciados = []
    for campo, _ in CAMPOS_FOTO:
        archivo = getattr(ticket, campo)
        if not archivo:
            continue
        tamano = _tamano(archivo)
        if not dry_run:
            try:
                # FileSystemStorage.delete no falla si el archivo ya no existe.
                archivo.storage.delete(archivo.name)
            except Exception as e:
                resumen['fallos'].append({'ticket': ticket.ticket_number, 'campo': campo, 'error': str(e)})
                logger.warning(f"No se pudo borrar {campo} del ticket {ticket.ticket_number}: {e}")
                continue
            vaciados.append(campo)
        resumen['por_tipo'][campo] += 1
        resumen['total'] += 1
        resumen['bytes'] += tamano
        logger.debug(f"{campo} borrada: ticket {ticket.ticket_number} ({tamano / 1024:.2f} KB)")

    if vaciados:
        # update() directo: vacía solo esos campos, sin pasar por save() ni tocar el resto.
        Ticket.objects.filter(pk=ticket.pk).update(**{campo: None for campo in vaciados})
        for campo in vaciados:
            setattr(ticket, campo, None)
    resumen['tickets'] += 1
    return resumen


def limpiar_fotos_viejas(retention_days, dry_run=False, al_procesar=None):
    """Recorre los tickets viejos y borra sus fotos. Devuelve el resumen.

    al_procesar(ticket, antes, despues) se llama después de cada ticket (para el
    modo detallado del comando manual).
    """
    cutoff_date = fecha_de_corte(retention_days)
    resumen = resumen_vacio()
    resumen['cutoff_date'] = cutoff_date
    for ticket in tickets_con_fotos_viejas(cutoff_date):
        antes = dict(resumen['por_tipo'])
        limpiar_fotos_ticket(ticket, resumen, dry_run=dry_run)
        if al_procesar:
            al_procesar(ticket, antes, resumen)
    return resumen


def texto_por_tipo(resumen):
    """'Foto de entrada (OCR): 3, Foto de categoría: 2, Foto de salida: 1'."""
    return ', '.join(f"{nombre}: {resumen['por_tipo'][campo]}" for campo, nombre in CAMPOS_FOTO)
