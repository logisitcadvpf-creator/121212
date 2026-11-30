"""
Módulo para publicar el estado del sistema OCR a Redis
Este módulo se importa en la aplicación PyQt5 del OCR

Uso en tu script PyQt5:
    from ocr_redis_publisher import OCRRedisPublisher

    # Al iniciar el sistema
    publisher = OCRRedisPublisher()
    publisher.start()

    # Actualizar estado de cámaras
    publisher.update_camera_status('Entrada', connected=True)
    publisher.update_camera_status('Salida', connected=False, error='Connection timeout')

    # Al detener el sistema
    publisher.stop()
"""

import redis
import json
import logging
import threading
import time
from datetime import datetime

import lpr_sombra

logger = logging.getLogger('ocr')


class OCRRedisPublisher:
    """
    Publicador de estado de dispositivos de hardware a Redis
    Soporta OCR, pedestales, impresoras, etc.
    """

    def __init__(self, device_id, redis_host='localhost', redis_port=6379, redis_db=0, redis_password=None):
        """
        Inicializa la conexión a Redis

        Args:
            device_id: Identificador único del dispositivo (ej: 'ocr_entrada_01', 'pedestal_piso1')
            redis_host: Host de Redis (default: localhost)
            redis_port: Puerto de Redis (default: 6379)
            redis_db: Número de base de datos Redis (default: 0)
            redis_password: Contraseña de Redis (default: None)
        """
        self.device_id = device_id
        # En modo sombra (LPR_SOMBRA=1) el destino es SIEMPRE el Redis de esta máquina.
        self.redis_host = lpr_sombra.host_redis(redis_host)
        self.redis_port = redis_port
        self.redis_db = redis_db
        self.redis_password = redis_password

        self.redis_client = None
        self.cameras_status = {}
        self.device_data = {}  # Datos específicos del dispositivo
        self.is_running = False
        self.heartbeat_thread = None
        self.heartbeat_interval = 5  # segundos

        self._connect()

    def _connect(self):
        """Establece la conexión con Redis"""
        try:
            self.redis_client = redis.Redis(
                host=self.redis_host,
                port=self.redis_port,
                db=self.redis_db,
                password=self.redis_password,
                decode_responses=True
            )
            lpr_sombra.verificar_cliente_redis(self.redis_client)
            # Test de conexión
            self.redis_client.ping()
            logger.info("Conectado a Redis en %s:%s", self.redis_host, self.redis_port, extra={'is_startup': True})
        except redis.ConnectionError as e:
            logger.error("Error al conectar a Redis: %s", e)
            self.redis_client = None
        except Exception as e:
            logger.error("Error inesperado al conectar a Redis: %s", e)
            self.redis_client = None

    def start(self):
        """
        Inicia el envío periódico de heartbeat a Redis
        """
        if not self.redis_client:
            logger.warning("No hay conexión a Redis. Reintentando...")
            self._connect()
            if not self.redis_client:
                logger.error("No se pudo conectar a Redis. Publisher deshabilitado.")
                return

        self.is_running = True
        self._publish_status('started')

        # Iniciar thread de heartbeat
        self.heartbeat_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self.heartbeat_thread.start()
        logger.info("Sistema de heartbeat iniciado", extra={'is_startup': True})

    def stop(self):
        """
        Detiene el envío de heartbeat
        """
        self.is_running = False
        self._publish_status('stopped')

        if self.heartbeat_thread and self.heartbeat_thread.is_alive():
            self.heartbeat_thread.join(timeout=2)

        logger.info("Sistema de heartbeat detenido", extra={'is_startup': True})

    def update_camera_status(self, camera_name, connected=True, error=None, role=None):
        """
        Actualiza el estado de una cámara

        Args:
            camera_name: Nombre de la cámara
            connected: Si está conectada (default: True)
            error: Mensaje de error si hay alguno (default: None)
            role: Rol del flujo (key alineada con OCRRole de Django). El heartbeat
                  lo publica para que el panel pueda autodescubrir/sincronizar la
                  asignación rol→cámara sin tipear nombres a mano. (default: None)
        """
        status = {
            'connected': connected,
            'error': error,
            'last_update': datetime.now().isoformat()
        }
        # Preservar el rol previo si esta llamada no lo trae (ej. marcado de
        # desconexión durante el stop, que no conoce la config de la cámara).
        if role is None:
            role = self.cameras_status.get(camera_name, {}).get('role', '')
        status['role'] = role or ''
        self.cameras_status[camera_name] = status

    def update_device_data(self, key, value):
        """
        Actualiza un dato específico del dispositivo

        Args:
            key: Clave del dato
            value: Valor del dato
        """
        self.device_data[key] = value

    def _publish_status(self, action='heartbeat'):
        """
        Publica el estado actual a Redis

        Args:
            action: Tipo de acción ('started', 'stopped', 'heartbeat')
        """
        if not self.redis_client:
            return

        try:
            # Construir datos del dispositivo (combina cameras y device_data)
            device_info = {
                'cameras': self.cameras_status,
                **self.device_data  # Incluye datos adicionales del dispositivo
            }

            data = {
                'device_id': self.device_id,  # ← Identificador único
                'action': action,
                'status': 'running' if self.is_running else 'stopped',
                'timestamp': datetime.now().isoformat(),
                'device_data': device_info
            }

            # Publicar al canal de Redis (canal genérico para todos los dispositivos)
            self.redis_client.publish(lpr_sombra.canal('hardware:heartbeat'), json.dumps(data))

            # También guardar en una key específica para este dispositivo
            self.redis_client.setex(
                lpr_sombra.canal(f'hardware:status:{self.device_id}'),
                15,  # Expira en 15 segundos
                json.dumps(data)
            )

        except redis.ConnectionError:
            logger.warning("Perdida la conexión con Redis. Reintentando...")
            self._connect()
        except Exception as e:
            logger.warning("Error al publicar a Redis: %s", e)

    def _heartbeat_loop(self):
        """
        Loop que envía heartbeat periódicamente
        """
        while self.is_running:
            self._publish_status('heartbeat')
            time.sleep(self.heartbeat_interval)


# Ejemplo de uso (para testing)
if __name__ == "__main__":
    # Crear publisher con device_id único
    publisher = OCRRedisPublisher(device_id='ocr_entrada_01')

    # Iniciar
    publisher.start()

    # Simular actualizaciones de cámaras (para OCR)
    publisher.update_camera_status('Entrada', connected=True)
    publisher.update_camera_status('Salida', connected=True)

    # Agregar datos adicionales del dispositivo
    publisher.update_device_data('model', 'EasyOCR v1.0')
    publisher.update_device_data('gpu_available', False)

    try:
        print(f"Enviando heartbeats para device_id: {publisher.device_id}")
        print("Presiona Ctrl+C para detener")
        time.sleep(30)
    except KeyboardInterrupt:
        print("\nDeteniendo...")
    finally:
        publisher.stop()
