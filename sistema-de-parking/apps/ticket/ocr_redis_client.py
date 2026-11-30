"""
Cliente Redis para comunicación en tiempo real con el sistema OCR.

Maneja:
- Solicitud de frames actuales al OCR
- Recepción de imágenes capturadas
- Almacenamiento temporal de frames
"""

import redis
import json
import base64
import time
import uuid
import threading
import logging
from typing import Optional, Dict
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.cache import cache

logger = logging.getLogger(__name__)


class OCRRedisClient:
    """Cliente para comunicación Redis con sistema OCR.

    Resiliencia: incluye un circuit breaker para que, cuando el OCR está caído o
    lento, las solicitudes fallen de inmediato en vez de bloquear un thread de
    Waitress hasta RESPONSE_TIMEOUT en cada llamada (lo que agota el pool de
    threads y "tira la web").
    """

    # Canales Redis (contrato con el proyecto OCR — NO renombrar)
    CHANNEL_FRAME_REQUEST = "ocr:frame:request"
    CHANNEL_FRAME_RESPONSE = "ocr:frame:response"
    CHANNEL_OCR_STATUS = "hardware:heartbeat"

    # Timeout para esperar respuesta del OCR (segundos). Configurable por settings.
    RESPONSE_TIMEOUT = getattr(settings, 'OCR_RESPONSE_TIMEOUT', 2)

    # Circuit breaker: tras FAILURE_THRESHOLD fallos consecutivos, el circuito se
    # "abre" y las solicitudes retornan None de inmediato durante CIRCUIT_COOLDOWN
    # segundos, sin esperar a Redis ni al OCR.
    FAILURE_THRESHOLD = getattr(settings, 'OCR_CIRCUIT_FAILURE_THRESHOLD', 3)
    CIRCUIT_COOLDOWN = getattr(settings, 'OCR_CIRCUIT_COOLDOWN', 10)

    def __init__(self):
        """Inicializa conexión Redis con timeouts de socket para no bloquear
        indefinidamente si Redis (Memurai) está caído."""
        self.redis_client = redis.Redis(
            host=getattr(settings, 'REDIS_HOST', 'localhost'),
            port=getattr(settings, 'REDIS_PORT', 6379),
            db=getattr(settings, 'REDIS_DB', 0),
            password=getattr(settings, 'REDIS_PASSWORD', None),
            decode_responses=False,  # Mantener bytes para imágenes
            socket_timeout=self.RESPONSE_TIMEOUT + 1,
            socket_connect_timeout=2,
            health_check_interval=30,
        )
        # Estado del circuit breaker (compartido entre threads de Waitress → lock)
        self._cb_lock = threading.Lock()
        self._cb_failures = 0
        self._cb_open_until = 0.0

    def _circuit_open(self) -> bool:
        """True si el circuito está abierto (OCR considerado caído ahora mismo)."""
        with self._cb_lock:
            return time.time() < self._cb_open_until

    def _record_success(self):
        """Resetea el contador de fallos tras una respuesta válida del OCR."""
        with self._cb_lock:
            if self._cb_failures or self._cb_open_until:
                logger.info("OCR respondió correctamente; circuit breaker reseteado")
            self._cb_failures = 0
            self._cb_open_until = 0.0

    def _record_failure(self):
        """Cuenta un fallo y abre el circuito si se supera el umbral."""
        with self._cb_lock:
            self._cb_failures += 1
            if self._cb_failures >= self.FAILURE_THRESHOLD and not (time.time() < self._cb_open_until):
                self._cb_open_until = time.time() + self.CIRCUIT_COOLDOWN
                logger.warning(
                    f"OCR circuit breaker ABIERTO tras {self._cb_failures} fallos "
                    f"consecutivos; solicitudes en pausa {self.CIRCUIT_COOLDOWN}s"
                )

    def is_ocr_online(self) -> bool:
        """
        Verifica si el sistema OCR está en línea

        Returns:
            bool: True si OCR está conectado
        """
        try:
            from apps.settings.models import OCRSystemStatus
            ocr_status = OCRSystemStatus.get_status()
            return ocr_status.is_alive(timeout_seconds=10)
        except Exception as e:
            logger.error(f"Error checking OCR status: {e}")
            return False

    def request_current_frame(self, camera_name: Optional[str] = None) -> Optional[Dict]:
        """
        Solicita el frame actual al OCR y espera respuesta

        Args:
            camera_name: Nombre de cámara específica (opcional)

        Returns:
            Dict con 'image_data' (bytes) y 'metadata' o None si falla
        """
        # Circuit breaker abierto → fallar rápido, no bloquear el thread de Waitress
        if self._circuit_open():
            logger.debug("OCR circuit breaker abierto; se omite la solicitud de frame")
            return None

        # Comentado: Verificar si OCR está online puede bloquear solicitudes válidas
        # El OCR puede responder aunque el heartbeat no esté actualizado
        # if not self.is_ocr_online():
        #     return None

        # Generar ID único para esta solicitud
        request_id = str(uuid.uuid4())

        # Preparar mensaje de solicitud
        request_message = {
            'request_id': request_id,
            'camera_name': camera_name or 'any',  # 'any' = cualquier cámara disponible
            'timestamp': time.time()
        }

        pubsub = None
        try:
            # Suscribirse al canal de respuesta antes de publicar solicitud
            pubsub = self.redis_client.pubsub()
            pubsub.subscribe(self.CHANNEL_FRAME_RESPONSE)

            # Publicar solicitud de frame
            self.redis_client.publish(
                self.CHANNEL_FRAME_REQUEST,
                json.dumps(request_message)
            )

            # Esperar respuesta con timeout
            start_time = time.time()
            while (time.time() - start_time) < self.RESPONSE_TIMEOUT:
                message = pubsub.get_message(timeout=0.5)

                if message and message['type'] == 'message':
                    try:
                        # Intentar decodificar respuesta
                        response_data = json.loads(message['data'].decode('utf-8'))

                        # Verificar que sea respuesta a nuestra solicitud
                        if response_data.get('request_id') == request_id:
                            # Decodificar imagen base64
                            image_b64 = response_data.get('image')

                            if image_b64:
                                image_data = base64.b64decode(image_b64)

                                metadata = {
                                    'camera_name': response_data.get('camera_name'),
                                    'timestamp': response_data.get('timestamp'),
                                    'license_plate': response_data.get('license_plate'),
                                    'confidence': response_data.get('confidence', 0.0),
                                    'vehicle_type': response_data.get('vehicle_type')
                                }

                                self._record_success()
                                return {
                                    'image_data': image_data,
                                    'metadata': metadata
                                }
                    except Exception:
                        continue

            # Timeout alcanzado: el OCR no respondió a tiempo
            self._record_failure()
            return None

        except Exception as e:
            logger.warning(f"Error solicitando frame al OCR: {e}")
            self._record_failure()
            return None
        finally:
            # SIEMPRE cerrar pubsub para evitar conexiones zombie
            if pubsub:
                try:
                    pubsub.unsubscribe()
                    pubsub.close()
                except:
                    pass

    def save_frame_to_temp(self, frame_data: Dict, session_key: str) -> Optional[str]:
        """
        Guarda frame temporal en cache para usar al crear ticket

        Args:
            frame_data: Datos del frame con 'image_data' y 'metadata'
            session_key: Clave de sesión del usuario

        Returns:
            str: Clave del cache donde se guardó o None si falla
        """
        try:
            cache_key = f"ocr_frame:{session_key}"

            # Codificar imagen a base64 para guardar en cache
            image_b64 = base64.b64encode(frame_data['image_data']).decode('utf-8')

            cache_data = {
                'image_b64': image_b64,
                'metadata': frame_data.get('metadata', {}),
                'timestamp': time.time()
            }

            # Guardar en cache por 10 minutos
            cache.set(cache_key, cache_data, timeout=600)

            return cache_key

        except Exception as e:
            logger.error(f"Error saving frame to cache: {e}")
            return None

    def get_frame_from_temp(self, session_key: str) -> Optional[Dict]:
        """
        Recupera frame temporal del cache

        Args:
            session_key: Clave de sesión del usuario

        Returns:
            Dict con 'image_data' (bytes) y 'metadata' o None
        """
        try:
            cache_key = f"ocr_frame:{session_key}"
            cache_data = cache.get(cache_key)

            if not cache_data:
                return None

            # Decodificar imagen de base64
            image_data = base64.b64decode(cache_data['image_b64'])

            return {
                'image_data': image_data,
                'metadata': cache_data.get('metadata', {})
            }

        except Exception as e:
            logger.error(f"Error getting frame from cache: {e}")
            return None

    def clear_temp_frame(self, session_key: str):
        """Elimina frame temporal del cache"""
        cache_key = f"ocr_frame:{session_key}"
        cache.delete(cache_key)

    def send_clear_detection_command(self, camera_name: str) -> bool:
        """
        Envía comando al OCR para limpiar la última detección de una cámara
        (previene duplicados después de crear ticket)

        Args:
            camera_name: Nombre de la cámara (ej: 'ocr 1')

        Returns:
            bool: True si se envió exitosamente
        """
        try:
            command_message = {
                'camera_name': camera_name,
                'action': 'clear_detection',
                'timestamp': time.time()
            }

            # Publicar comando (bytes porque decode_responses=False)
            self.redis_client.publish(
                'ocr:commands',
                json.dumps(command_message).encode('utf-8')
            )
            return True

        except Exception as e:
            logger.error(f"Error sending clear detection command: {e}")
            return False


# Instancia singleton
_ocr_client = None

def get_ocr_client() -> OCRRedisClient:
    """Obtiene instancia singleton del cliente OCR"""
    global _ocr_client
    if _ocr_client is None:
        _ocr_client = OCRRedisClient()
    return _ocr_client
