"""
Cliente Redis para comunicación del pedestal de bienvenida.

Maneja:
- Reporte de estado del pedestal (online/offline)
- Verificación de estado de impresora antes de crear tickets
- Comunicación con el servidor principal
"""

import redis
import json
import time
import logging
from typing import Optional, Dict
from django.conf import settings
from core.redis_pool import get_redis

# Logger para pedestal
logger = logging.getLogger('apps.home.pedestal')


class PedestalRedisClient:
    """Cliente para comunicación del pedestal vía Redis"""

    # Canales Redis para pedestal
    CHANNEL_PEDESTAL_STATUS = "pedestal:status"
    CHANNEL_PEDESTAL_HEARTBEAT = "pedestal:heartbeat"
    CHANNEL_PRINTER_STATUS = "printer:status"

    # Timeout para verificar estado de impresora (segundos)
    PRINTER_CHECK_TIMEOUT = 2

    # TTL para estado de pedestal en Redis (segundos)
    STATUS_TTL = 60

    def __init__(self, pedestal_id: Optional[str] = None):
        """
        Inicializa conexión Redis

        Args:
            pedestal_id: ID único del pedestal (opcional, usa IP si no se proporciona)
        """
        self.redis_client = get_redis()

        # ID del pedestal (por defecto usa la IP o un identificador único)
        self.pedestal_id = pedestal_id or 'pedestal_default'

    def report_online(self, metadata: Optional[Dict] = None) -> bool:
        """
        Reporta que el pedestal está online

        Args:
            metadata: Información adicional del pedestal (IP, versión, etc.)

        Returns:
            bool: True si se reportó exitosamente
        """
        try:
            status_data = {
                'pedestal_id': self.pedestal_id,
                'status': 'online',
                'timestamp': time.time(),
                'metadata': metadata or {}
            }

            # Guardar estado en Redis con TTL
            key = f"pedestal:status:{self.pedestal_id}"
            self.redis_client.setex(
                key,
                self.STATUS_TTL,
                json.dumps(status_data)
            )

            # Publicar evento de heartbeat
            self.redis_client.publish(
                self.CHANNEL_PEDESTAL_HEARTBEAT,
                json.dumps(status_data)
            )

            return True

        except Exception as e:
            logger.warning(f"Error reportando estado del pedestal: {e}", exc_info=True)
            return False

    def report_offline(self) -> bool:
        """
        Reporta que el pedestal está offline

        Returns:
            bool: True si se reportó exitosamente
        """
        try:
            status_data = {
                'pedestal_id': self.pedestal_id,
                'status': 'offline',
                'timestamp': time.time()
            }

            # Eliminar estado de Redis
            key = f"pedestal:status:{self.pedestal_id}"
            self.redis_client.delete(key)

            # Publicar evento
            self.redis_client.publish(
                self.CHANNEL_PEDESTAL_STATUS,
                json.dumps(status_data)
            )

            return True

        except Exception as e:
            logger.warning(f"Error reportando offline del pedestal: {e}", exc_info=True)
            return False

    def is_printer_online(self, station_id: Optional[str] = None) -> bool:
        """
        Verifica si hay al menos una impresora online

        Args:
            station_id: ID de estación específica (opcional)

        Returns:
            bool: True si hay impresora(s) online
        """
        try:
            if station_id:
                # Verificar estación específica
                key = f"printer:status:{station_id}"
                status = self.redis_client.get(key)
                if status:
                    status_data = json.loads(status)
                    return status_data.get('status') == 'online'
                return False
            else:
                # Buscar cualquier impresora online
                pattern = "printer:status:*"
                keys = self.redis_client.keys(pattern)

                for key in keys:
                    status = self.redis_client.get(key)
                    if status:
                        status_data = json.loads(status)
                        if status_data.get('status') == 'online':
                            return True

                return False

        except Exception as e:
            logger.warning(f"Error verificando estado de impresora: {e}", exc_info=True)
            return False

    def get_printer_info(self, station_id: Optional[str] = None) -> Optional[Dict]:
        """
        Obtiene información de la(s) impresora(s)

        Args:
            station_id: ID de estación específica (opcional)

        Returns:
            Dict con información de la impresora o None si no está disponible
        """
        try:
            if station_id:
                key = f"printer:status:{station_id}"
                status = self.redis_client.get(key)
                if status:
                    return json.loads(status)
                return None
            else:
                # Obtener todas las impresoras online
                pattern = "printer:status:*"
                keys = self.redis_client.keys(pattern)
                printers = []

                for key in keys:
                    status = self.redis_client.get(key)
                    if status:
                        printer_data = json.loads(status)
                        if printer_data.get('status') == 'online':
                            printers.append(printer_data)

                return printers if printers else None

        except Exception as e:
            logger.warning(f"Error obteniendo info de impresora: {e}", exc_info=True)
            return None

    def get_pedestal_status(self, pedestal_id: Optional[str] = None) -> Optional[Dict]:
        """
        Obtiene el estado de un pedestal específico o el actual

        Args:
            pedestal_id: ID del pedestal a consultar (opcional, usa el actual si no se especifica)

        Returns:
            Dict con estado del pedestal o None si no existe
        """
        try:
            pid = pedestal_id or self.pedestal_id
            key = f"pedestal:status:{pid}"
            status = self.redis_client.get(key)

            if status:
                return json.loads(status)
            return None

        except Exception as e:
            logger.warning(f"Error obteniendo estado del pedestal: {e}", exc_info=True)
            return None

    def is_online(self) -> bool:
        """
        Verifica si el pedestal actual está reportado como online

        Returns:
            bool: True si está online
        """
        status = self.get_pedestal_status()
        return status is not None and status.get('status') == 'online'


# Instancia global del cliente (singleton)
_pedestal_client = None


def get_pedestal_client(pedestal_id: Optional[str] = None) -> PedestalRedisClient:
    """
    Obtiene instancia del cliente de pedestal (singleton)

    Args:
        pedestal_id: ID del pedestal (opcional)

    Returns:
        PedestalRedisClient: Instancia del cliente
    """
    global _pedestal_client

    if _pedestal_client is None:
        _pedestal_client = PedestalRedisClient(pedestal_id=pedestal_id)

    return _pedestal_client
