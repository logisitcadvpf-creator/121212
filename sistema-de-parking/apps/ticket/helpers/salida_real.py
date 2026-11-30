"""Salida física del auto: hora y foto de cuando se abrió la barrera con ese ticket.

No es exit_time, que es la hora en que se cobró. Un ticket re-entrante puede salir varias
veces: queda la última. La foto se pide aparte para no demorar nunca la barrera, y si la
cámara no responde queda la hora sola.
"""
import base64
import json
import logging
import threading
import time
import uuid

from django.core.files.base import ContentFile
from django.db import connections, transaction
from django.utils.timezone import localtime, now

from core.redis_pool import get_redis

from ..models import Ticket

logger = logging.getLogger("apps")

ESPERA_FOTO_SEGUNDOS = 3.0  # Igual que la foto de los abonados en pedestal_frecuentes.
CAMARA_POR_DEFECTO = "Salida"


def camara_de_salida():
    from apps.settings.models import Pedestal

    try:
        pedestal = Pedestal.resolve(kind=Pedestal.KIND_SALIDA_HORA)
        return (getattr(pedestal, "camera_patente", "") or "").strip() or CAMARA_POR_DEFECTO
    except Exception as e:
        logger.warning("No se pudo resolver la cámara de salida: %s", e)
        return CAMARA_POR_DEFECTO


def registrar_salida(ticket_id, camara=None):
    """Anota la hora y pide la foto. Nunca lanza una excepción: la barrera ya se abrió."""
    try:
        Ticket.objects.filter(pk=ticket_id).update(gate_exit_time=now())
        camara = camara or camara_de_salida()
        transaction.on_commit(
            lambda: threading.Thread(target=guardar_foto, args=(ticket_id, camara), daemon=True).start()
        )
    except Exception as e:
        logger.error("No se pudo registrar la salida del ticket %s: %s", ticket_id, e, exc_info=True)


def pedir_foto(camara):
    """Le pide el cuadro actual al OCR por Redis. Devuelve los bytes de la imagen, o None."""
    redis = get_redis()
    pedido = str(uuid.uuid4())
    canal = redis.pubsub()
    try:
        canal.subscribe("ocr:frame:response")
        redis.publish("ocr:frame:request", json.dumps({
            "camera_name": camara, "request_id": pedido, "timestamp": now().isoformat(),
        }))
        inicio = time.time()
        while time.time() - inicio < ESPERA_FOTO_SEGUNDOS:
            mensaje = canal.get_message(timeout=0.5)
            if not mensaje or mensaje["type"] != "message":
                continue
            try:
                respuesta = json.loads(mensaje["data"])
            except (TypeError, ValueError):
                continue
            if respuesta.get("request_id") != pedido:
                continue
            if not respuesta.get("success"):
                logger.warning("La cámara %s no tiene foto: %s", camara, respuesta.get("error"))
                return None
            # El OCR (ocr_frame_server.py) manda la foto en "image".
            return base64.b64decode(respuesta.get("image") or "") or None
        logger.warning("La cámara %s no respondió a tiempo con la foto de salida", camara)
        return None
    finally:
        canal.close()


def guardar_foto(ticket_id, camara):
    """Reemplaza la foto de la salida anterior, si la había."""
    try:
        imagen = pedir_foto(camara)
        ticket = Ticket.objects.filter(pk=ticket_id).first()
        if not imagen or ticket is None:
            return
        anterior = ticket.gate_exit_image.name if ticket.gate_exit_image else None
        nombre = f"salida_{ticket.ticket_number or ticket.id}_{localtime(now()):%H%M%S}.jpg"
        ticket.gate_exit_image.save(nombre, ContentFile(imagen), save=False)
        Ticket.objects.filter(pk=ticket_id).update(gate_exit_image=ticket.gate_exit_image.name)
        if anterior and anterior != ticket.gate_exit_image.name:
            ticket.gate_exit_image.storage.delete(anterior)
    except Exception as e:
        logger.error("No se pudo guardar la foto de salida del ticket %s: %s", ticket_id, e, exc_info=True)
    finally:
        connections.close_all()
