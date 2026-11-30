"""
Módulo para responder a solicitudes de frames en tiempo real vía Redis.

Este módulo se debe integrar en el script OCR existente (OCR.py)
para responder a solicitudes de frames desde Django.

Uso:
    1. Importar este módulo en OCR.py
    2. Inicializar FrameServer pasándole el redis_client
    3. Llamar start() en un thread separado
    4. Cuando se capture un frame, llamar update_current_frame()
"""

import json
import base64
import logging
import time
import threading
from typing import Optional
import cv2

import lpr_sombra

logger = logging.getLogger('ocr')


class OCRFrameServer:
    """Servidor que responde a solicitudes de frames vía Redis"""

    def __init__(self, redis_client, camera_readers: dict):
        """
        Args:
            redis_client: Cliente Redis inicializado
            camera_readers: Dict de VideoStreamReader por nombre de cámara
        """
        self.redis_client = redis_client
        self.camera_readers = camera_readers
        self.running = False
        self.thread = None

        # Canales
        # En modo sombra (LPR_SOMBRA=1) los canales llevan el prefijo "sombra:".
        self.CHANNEL_REQUEST = lpr_sombra.canal("ocr:frame:request")
        self.CHANNEL_RESPONSE = lpr_sombra.canal("ocr:frame:response")
        self.CHANNEL_COMMANDS = lpr_sombra.canal("ocr:commands")



    def register_camera(self, camera_name: str, reader):
        """Registra un VideoStreamReader para una cámara"""
        self.camera_readers[camera_name] = reader
        logger.info("Camera '%s' registrada en FrameServer", camera_name, extra={'is_startup': True})

    def unregister_camera(self, camera_name: str):
        """Desregistra una cámara"""
        if camera_name in self.camera_readers:
            del self.camera_readers[camera_name]
            logger.info("Camera '%s' desregistrada del FrameServer", camera_name)

    def start(self):
        """Inicia el servidor en un thread separado"""
        if self.running:
            logger.warning("Frame server ya está corriendo")
            return

        self.running = True
        self.thread = threading.Thread(target=self._listen_loop, daemon=True)
        self.thread.start()
        logger.info("OCR Frame Server iniciado - escuchando solicitudes de frames", extra={'is_startup': True})

    def stop(self):
        """Detiene el servidor"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        logger.info("OCR Frame Server detenido", extra={'is_startup': True})

    def _listen_loop(self):
        """Loop principal que escucha solicitudes y comandos"""
        pubsub = self.redis_client.pubsub()
        pubsub.subscribe(self.CHANNEL_REQUEST)
        pubsub.subscribe(self.CHANNEL_COMMANDS)

        logger.info("Escuchando canales: %s, %s", self.CHANNEL_REQUEST, self.CHANNEL_COMMANDS, extra={'is_startup': True})

        try:
            for message in pubsub.listen():
                if not self.running:
                    break

                if message['type'] == 'message':
                    try:
                        # Si data es string (decode_responses=True), parsearlo directamente
                        # Si es bytes, decodificarlo primero
                        data = message['data']
                        if isinstance(data, bytes):
                            data = data.decode('utf-8')
                        request_data = json.loads(data)

                        # Obtener channel (puede ser str o bytes dependiendo de decode_responses)
                        channel = message['channel']
                        if isinstance(channel, bytes):
                            channel = channel.decode('utf-8')

                        # Determinar si es un frame request o un comando
                        if channel == self.CHANNEL_REQUEST:
                            self._handle_frame_request(request_data)
                        elif channel == self.CHANNEL_COMMANDS:
                            self._handle_command(request_data)

                    except Exception as e:
                        logger.warning("Error procesando mensaje en FrameServer: %s", e)

        except Exception as e:
            logger.error("Error en loop de FrameServer: %s", e, exc_info=True)
        finally:
            pubsub.unsubscribe()
            pubsub.close()

    def _handle_frame_request(self, request_data: dict):
        """
        Maneja una solicitud de frame

        Args:
            request_data: Dict con 'request_id', 'camera_name', 'timestamp'
        """
        request_id = request_data.get('request_id')
        camera_name = request_data.get('camera_name', 'any')

        logger.info("Frame request: %s | camera: '%s'", request_id, camera_name)

        # Capturar frame actual
        frame_data = self._capture_current_frame(camera_name)

        if frame_data:
            # Preparar respuesta
            response = {
                'request_id': request_id,
                'success': True,
                'image': frame_data['image_b64'],
                'camera_name': frame_data['camera_name'],
                'timestamp': time.time(),
                'license_plate': frame_data.get('license_plate'),
                'confidence': frame_data.get('confidence', 0.0),
                'vehicle_type': frame_data.get('vehicle_type')
            }

            # Publicar respuesta
            self.redis_client.publish(
                self.CHANNEL_RESPONSE,
                json.dumps(response)
            )

            logger.info("Frame enviado | request: %s | camera: %s", request_id, frame_data['camera_name'])
        else:
            # Sin frame disponible
            response = {
                'request_id': request_id,
                'success': False,
                'error': 'No frame available'
            }

            self.redis_client.publish(
                self.CHANNEL_RESPONSE,
                json.dumps(response)
            )

            logger.warning("Sin frame disponible | request: %s | camera: '%s'", request_id, camera_name)

    def _handle_command(self, command_data: dict):
        """
        Maneja comandos recibidos desde Django

        Args:
            command_data: Dict con 'action', 'camera_name', etc.
        """
        action = command_data.get('action')
        camera_name = command_data.get('camera_name')

        logger.info("Comando recibido: %s | camera: '%s'", action, camera_name)

        if action == 'clear_detection':
            # Limpiar detección de la cámara especificada
            if camera_name and camera_name in self.camera_readers:
                reader = self.camera_readers[camera_name]
                reader.clear_detection()
                logger.info("Detección limpiada | camera: %s", camera_name)
            else:
                logger.warning("Camera '%s' no encontrada para clear_detection", camera_name)
        else:
            logger.warning("Comando desconocido: %s", action)

    def _capture_current_frame(self, camera_name: str) -> Optional[dict]:
        """
        Captura frame actual de la cámara especificada

        Args:
            camera_name: Nombre de cámara o 'any' para cualquiera

        Returns:
            Dict con 'image_b64', 'camera_name', etc. o None
        """
        try:
            # Si solicita cualquier cámara, usar la primera disponible
            if camera_name == 'any':
                if not self.camera_readers:
                    logger.warning("No hay cámaras disponibles en FrameServer")
                    return None
                camera_name = list(self.camera_readers.keys())[0]
                logger.debug("Usando primera cámara disponible: '%s'", camera_name)

            # Verificar que la cámara existe
            if camera_name not in self.camera_readers:
                logger.warning("Camera '%s' no encontrada. Disponibles: %s",
                               camera_name, list(self.camera_readers.keys()))
                return None

            reader = self.camera_readers[camera_name]

            # Capturar frame actual
            frame = reader.get_latest_frame()

            if frame is None:
                return None

            # Codificar frame a JPEG
            success, buffer = cv2.imencode('.jpg', frame)

            if not success:
                return None

            # Codificar a base64
            image_b64 = base64.b64encode(buffer).decode('utf-8')

            # Detección estricta por cámara: evita mezclar patentes entre cámaras.
            detection = reader.get_latest_detection(strict_camera=True)

            logger.info("Detection data | camera: '%s' | plate: %s | vehicle: %s | conf: %.2f",
                        camera_name, detection.get('license_plate'),
                        detection.get('vehicle_type'), detection.get('confidence', 0.0))

            return {
                'image_b64': image_b64,
                'camera_name': camera_name,
                'license_plate': detection.get('license_plate'),
                'confidence': detection.get('confidence', 0.0),
                'vehicle_type': detection.get('vehicle_type')
            }

        except Exception as e:
            logger.warning("Error capturando frame: %s", e)
            return None


# =========================
# Modificaciones necesarias en OCR.py
# =========================

"""
PASO 1: Agregar método get_latest_frame() a VideoStreamReader

class VideoStreamReader:
    def __init__(self, ...):
        ...
        self.latest_frame = None
        self.frame_lock = threading.Lock()

    def run(self):
        while self.running:
            frame, timestamp = self.stream.read()

            # Guardar frame actual para solicitudes en tiempo real
            with self.frame_lock:
                self.latest_frame = frame.copy() if frame is not None else None

            ... # resto del código

    def get_latest_frame(self):
        '''Obtiene el frame más reciente capturado'''
        with self.frame_lock:
            return self.latest_frame.copy() if self.latest_frame is not None else None


PASO 2: Inicializar Frame Server en la función main()

# En main(), después de iniciar los readers:
def main():
    ...
    # Iniciar readers
    for reader in readers:
        reader.start()

    # Iniciar Frame Server
    camera_readers_dict = {reader.camera_name: reader for reader in readers}
    frame_server = OCRFrameServer(redis_publisher.redis_client, camera_readers_dict)
    frame_server.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        frame_server.stop()
        ...
"""
