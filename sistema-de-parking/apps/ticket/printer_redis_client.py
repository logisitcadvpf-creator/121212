"""
Cliente Redis para comunicación con impresoras locales en PCs de cajeros.

Maneja:
- Envío de comandos de impresión a clientes locales
- Soporte para múltiples estaciones de trabajo
- Confirmación de impresión exitosa
"""

import redis
import json
import base64
import time
import uuid
import logging
from typing import Optional, Dict
from django.conf import settings
from core.redis_pool import get_redis

logger = logging.getLogger(__name__)


class PrinterRedisClient:
    """Cliente para enviar comandos de impresión vía Redis"""

    # Canales Redis para impresión
    CHANNEL_PRINT_REQUEST = "printer:print:request"
    CHANNEL_PRINT_RESPONSE = "printer:print:response"
    # Status on-demand: request y response SEPARADOS. Si compartieran canal, el
    # printer_client recibiría su propia respuesta y entraría en loop infinito.
    CHANNEL_STATUS_REQUEST = "printer:status:request"
    CHANNEL_STATUS_RESPONSE = "printer:status:response"

    # Timeout para esperar confirmación de impresión (segundos)
    RESPONSE_TIMEOUT = 10

    def __init__(self):
        """Inicializa conexión Redis (vía fábrica central, bytes para PDFs)."""
        self.redis_client = get_redis(decode_responses=False)

    def send_print_job(
        self,
        pdf_data: bytes = None,
        escpos_data: bytes = None,
        printer_name: Optional[str] = None,
        station_id: Optional[str] = None,
        copies: int = 1,
        job_metadata: Optional[Dict] = None
    ) -> Dict:
        """
        Envía trabajo de impresión a una estación cliente

        Args:
            pdf_data: Datos del PDF en bytes (opcional si se usa escpos_data)
            escpos_data: Comandos ESC/POS en bytes (preferido para impresoras térmicas)
            printer_name: Nombre específico de impresora (opcional, usa default del cliente)
            station_id: ID de la estación específica (opcional, envía a todas si es None)
            copies: Número de copias a imprimir
            job_metadata: Metadatos adicionales del trabajo (ej: ticket_id, ticket_number)

        Returns:
            Dict con resultado:
            {
                'success': bool,
                'job_id': str,
                'message': str,
                'station_id': str (si se recibió confirmación)
            }
        """
        # Generar ID único para este trabajo de impresión
        job_id = str(uuid.uuid4())

        # Preparar mensaje de solicitud
        print_request = {
            'job_id': job_id,
            'printer_name': printer_name,
            'station_id': station_id,
            'copies': copies,
            'timestamp': time.time(),
            'metadata': job_metadata or {}
        }

        # Prioridad: ESC/POS > PDF
        if escpos_data:
            escpos_b64 = base64.b64encode(escpos_data).decode('utf-8')
            print_request['escpos_data'] = escpos_b64
            print_request['print_mode'] = 'escpos'
        elif pdf_data:
            pdf_b64 = base64.b64encode(pdf_data).decode('utf-8')
            print_request['pdf_data'] = pdf_b64
            print_request['print_mode'] = 'pdf'
        else:
            return {
                'success': False,
                'job_id': job_id,
                'message': 'Se requiere pdf_data o escpos_data'
            }

        try:
            # Determinar canal de publicación
            # Si se especifica station_id, usar canal específico
            # Si no, usar canal genérico (broadcast a todas las estaciones)
            if station_id:
                channel = f"{self.CHANNEL_PRINT_REQUEST}:{station_id}"
            else:
                channel = self.CHANNEL_PRINT_REQUEST

            # Publicar solicitud de impresión
            self.redis_client.publish(
                channel,
                json.dumps(print_request)
            )

            # Si no necesitamos confirmación, retornar inmediatamente
            if getattr(settings, 'PRINTER_WAIT_CONFIRMATION', False):
                return self._wait_for_confirmation(job_id)
            else:
                return {
                    'success': True,
                    'job_id': job_id,
                    'message': 'Trabajo de impresión enviado (sin esperar confirmación)',
                }

        except Exception as e:
            return {
                'success': False,
                'job_id': job_id,
                'message': f'Error enviando trabajo de impresión: {str(e)}'
            }

    def _wait_for_confirmation(self, job_id: str) -> Dict:
        """
        Espera confirmación de impresión exitosa

        Args:
            job_id: ID del trabajo de impresión

        Returns:
            Dict con resultado de confirmación
        """
        pubsub = None
        try:
            # Suscribirse al canal de respuesta
            pubsub = self.redis_client.pubsub()
            pubsub.subscribe(self.CHANNEL_PRINT_RESPONSE)

            # Esperar confirmación con timeout
            start_time = time.time()
            while (time.time() - start_time) < self.RESPONSE_TIMEOUT:
                message = pubsub.get_message(timeout=0.5)

                if message and message['type'] == 'message':
                    try:
                        response_data = json.loads(message['data'].decode('utf-8'))

                        # Verificar que sea respuesta a nuestro trabajo
                        if response_data.get('job_id') == job_id:
                            return {
                                'success': response_data.get('success', False),
                                'job_id': job_id,
                                'message': response_data.get('message', 'Impresión procesada'),
                                'station_id': response_data.get('station_id'),
                                'printer_name': response_data.get('printer_name'),
                            }

                    except Exception as e:
                        logger.error(f"Error decodificando respuesta de impresión: {e}")
                        continue

            # Timeout alcanzado
            return {
                'success': False,
                'job_id': job_id,
                'message': 'Timeout esperando confirmación de impresión'
            }

        except Exception as e:
            return {
                'success': False,
                'job_id': job_id,
                'message': f'Error esperando confirmación: {str(e)}'
            }
        finally:
            # SIEMPRE cerrar pubsub para evitar conexiones zombie
            if pubsub:
                try:
                    pubsub.unsubscribe()
                    pubsub.close()
                except:
                    pass

    def check_printer_status(self, station_id: Optional[str] = None) -> Dict:
        """
        Verifica estado de impresoras conectadas

        Args:
            station_id: ID de estación específica (opcional)

        Returns:
            Dict con estado de impresoras disponibles
        """
        pubsub = None
        try:
            # Generar ID único para solicitud de estado
            request_id = str(uuid.uuid4())

            status_request = {
                'request_id': request_id,
                'station_id': station_id,
                'timestamp': time.time()
            }

            # Suscribirse al canal de RESPUESTA (distinto al de request)
            pubsub = self.redis_client.pubsub()
            pubsub.subscribe(self.CHANNEL_STATUS_RESPONSE)

            # Publicar solicitud de estado en el canal de REQUEST
            self.redis_client.publish(
                self.CHANNEL_STATUS_REQUEST,
                json.dumps(status_request)
            )

            # Esperar respuesta (timeout corto)
            start_time = time.time()
            stations_status = []

            while (time.time() - start_time) < 3:  # 3 segundos timeout
                message = pubsub.get_message(timeout=0.5)

                if message and message['type'] == 'message':
                    try:
                        response_data = json.loads(message['data'].decode('utf-8'))

                        # Verificar que sea respuesta a nuestra solicitud
                        if response_data.get('request_id') == request_id:
                            stations_status.append({
                                'station_id': response_data.get('station_id'),
                                'online': response_data.get('online', False),
                                'printers': response_data.get('printers', []),
                                'default_printer': response_data.get('default_printer')
                            })

                    except Exception as e:
                        logger.error(f"Error decodificando estado de impresora: {e}")
                        continue

            return {
                'success': len(stations_status) > 0,
                'stations': stations_status,
                'total_online': len(stations_status)
            }

        except Exception as e:
            return {
                'success': False,
                'error': str(e),
                'stations': []
            }
        finally:
            # SIEMPRE cerrar pubsub para evitar conexiones zombie
            if pubsub:
                try:
                    pubsub.unsubscribe()
                    pubsub.close()
                except:
                    pass


# Instancia singleton
_printer_client = None


def get_printer_client() -> PrinterRedisClient:
    """Obtiene instancia singleton del cliente de impresión"""
    global _printer_client
    if _printer_client is None:
        _printer_client = PrinterRedisClient()
    return _printer_client
