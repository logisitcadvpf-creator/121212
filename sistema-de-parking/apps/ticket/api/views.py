from django.db.models import Case, When, Value, IntegerField
from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.filters import OrderingFilter, SearchFilter
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import AllowAny, DjangoModelPermissions, IsAuthenticated
from rest_framework.response import Response
from django.views.decorators.csrf import csrf_exempt
from django.utils.dateparse import parse_datetime
from django.conf import settings
from core.redis_pool import get_redis, get_ocr_redis
import logging
import threading
import json
import time

logger = logging.getLogger('apps')  # Usar logger apps que va a logs/<proceso>.app.log

# Cliente Redis reutilizado entre requests (vía fábrica central con pool compartido)
def _get_redis_client():
    return get_redis()

from django.utils.timezone import localtime
from apps.ticket.models import Ticket, FrequentClient, OCRDetectionImage, VehicleType, FrequentClientEvent, Discount
from apps.ticket.api.serializers import TicketSerializer, DiscountSerializer
from apps.audit.models import AuditLog
from ..helpers.actions_ticket import ActionsTicket


class DiscountViewSet(viewsets.ModelViewSet):
    """CRUD de presets de descuento.

    /api/ticket/discounts/        GET(list), POST(create)
    /api/ticket/discounts/{pk}/   GET, PUT/PATCH, DELETE

    Cualquier usuario autenticado (cajero) puede listar/crear descuentos, ya que
    se crean al vuelo desde la pantalla de cierre de ticket.
    """
    serializer_class = DiscountSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = None  # pocos registros; devolver siempre un array plano

    def get_queryset(self):
        qs = Discount.objects.all()
        # El select de cierre solo necesita los activos; el CRUD los quiere todos.
        if self.action == "list" and self.request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return qs


class TicketPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100


class TicketViewSet(viewsets.ModelViewSet):
    """
    /api/tickets/           GET(list), POST(create)
    /api/tickets/{pk}/      GET(retrieve), PUT/PATCH(update), DELETE(destroy)
    /api/tickets/{pk}/close/   PUT
    /api/tickets/{pk}/reopen/  PUT
    """
    serializer_class = TicketSerializer
    permission_classes = [DjangoModelPermissions]
    pagination_class = TicketPagination
    filter_backends = [SearchFilter, OrderingFilter]
    # Búsqueda rápida (DataTables-like)
    search_fields = ["ticket_number", "license_plate", "status", "vehicle_type__label"]
    # Campos de ordenación permitidos desde el cliente
    ordering_fields = ["entry_time", "exit_time", "total_amount", "status", "id"]
    # Orden por defecto: primero abiertos, luego cerrados; dentro de cada grupo por entry_time asc
    ordering = ["status_order", "entry_time"]

    def get_queryset(self):
        # Anotamos para forzar abiertos primero
        return (
            Ticket.objects
            .annotate(
                status_order=Case(
                    When(status="OPEN", then=Value(0)),
                    When(status="CLOSED", then=Value(1)),
                    When(status="ANULADO", then=Value(2)),
                    output_field=IntegerField(),
                )
            )
            .order_by(*self.ordering)
        )

    # --- create: conserva el payload que devolvías (ticket + cliente_frecuente) ---
    def create(self, request, *args, **kwargs):
        # Validar que el usuario tenga un turno abierto
        from apps.cashier.models import Shift
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return Response(
                {"error": "Debes tener un turno abierto para crear tickets."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Intentar recuperar frame capturado del cache de sesión
        from ..ocr_redis_client import get_ocr_client
        ocr_client = get_ocr_client()
        session_key = request.session.session_key
        frame_data = None

        if session_key:
            try:
                frame_data = ocr_client.get_frame_from_temp(session_key)
            except Exception as e:
                logger.warning(f"Error recuperando frame OCR del cache: {e}")

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        # NO asignar turno al crear - se asignará al cerrar
        ticket = serializer.save()

        # Guardar imagen OCR si se obtuvo del cache
        if frame_data:
            try:
                from django.core.files.base import ContentFile
                from django.utils.timezone import now
                filename = f"entry_{ticket.id:06d}_{ticket.entry_time.strftime('%Y%m%d%H%M%S')}.jpg"
                ticket.entry_image.save(filename, ContentFile(frame_data['image_data']), save=True)
                ocr_client.clear_temp_frame(session_key)
                logger.info(f"Imagen OCR guardada para ticket {ticket.ticket_number} (API)")
            except Exception as e:
                logger.warning(f"Error guardando imagen OCR: {e}")

        license_plate = serializer.validated_data.get("license_plate", "").upper()
        client_status = "no_es_cliente"
        try:
            client = FrequentClient.objects.get(license_plate=license_plate)
            client_status = "activo" if client.is_active_subscription() else "inactivo"
        except FrequentClient.DoesNotExist:
            pass

        headers = self.get_success_headers(serializer.data)
        return Response(
            {"ticket": serializer.data, "cliente_frecuente": client_status},
            status=status.HTTP_201_CREATED,
            headers=headers,
        )

    # --- acciones personalizadas equivalentes a CloseTicketAPIView y ReOpenTicketAPIView ---
    @action(detail=True, methods=["put"], url_path="close")
    def close(self, request, pk=None):
        # Obtener datos del request
        payment_method = request.data.get('payment_method', None)
        vehicle_type_id = request.data.get('vehicle_type_id', None)
        checkout_time = request.data.get('checkout_time', None)  # Timestamp congelado del frontend
        amount_override = request.data.get('amount_override', None)  # Monto redondeado por el cajero
        adjustment_id = request.data.get('adjustment_id', None)  # Preset (tarifa fija o descuento) elegido
        adjustment_kind = request.data.get('adjustment_kind', None)  # 'FIXED' o 'PERCENT' (tipeo nuevo)
        adjustment_label = request.data.get('adjustment_label', None)  # Identificador tipeado (crea preset)
        adjustment_value = request.data.get('adjustment_value', None)  # Monto ($) o porcentaje (%) del ajuste

        # Usa tu helper centralizado con checkout_time para cálculo justo
        result = ActionsTicket.cerrar_ticket(
            ticket_id=pk,
            payment_method=payment_method,
            user=request.user,
            vehicle_type_id=vehicle_type_id,
            checkout_time=checkout_time,
            amount_override=amount_override,
            adjustment_id=adjustment_id,
            adjustment_kind=adjustment_kind,
            adjustment_label=adjustment_label,
            adjustment_value=adjustment_value,
        )
        ticket = self.get_object()
        serializer = self.get_serializer(ticket)

        if not result.get("success"):
            return Response({"error": result.get("message")}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": result.get("message"), "ticket": serializer.data},
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["put"], url_path="close-free")
    def close_free(self, request, pk=None):
        """
        Cierra un ticket sin cobrar (menos de 5 minutos).
        No requiere método de pago ni tipo de vehículo.
        """
        from django.utils.timezone import now
        from apps.cashier.models import Shift

        try:
            ticket = self.get_object()

            # Verificar que el ticket esté abierto
            if ticket.status != "OPEN":
                return Response(
                    {"error": "El ticket ya está cerrado"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Verificar que el ticket tenga menos de 5 minutos (validación backend)
            minutes_elapsed = (now() - ticket.entry_time).total_seconds() / 60
            if minutes_elapsed >= 5:
                return Response(
                    {"error": f"El ticket lleva {int(minutes_elapsed)} minutos. Solo se puede cerrar sin cargo dentro de los 5 minutos de ingreso."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Verificar turno abierto
            current_shift = Shift.objects.filter(
                cashier=request.user,
                status='OPEN'
            ).first()

            if not current_shift:
                return Response(
                    {"error": "Debes tener un turno abierto para cerrar tickets."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Cerrar ticket sin cobrar
            ticket.status = "CLOSED"
            ticket.exit_time = now()
            ticket.total_amount = 0
            ticket.payment_method = None
            ticket.shift = current_shift
            ticket.save()

            serializer = self.get_serializer(ticket)
            return Response(
                {"message": "Ticket cerrado sin cargo", "ticket": serializer.data},
                status=status.HTTP_200_OK,
            )

        except Exception as e:
            logger.error(f"Error cerrando ticket sin cargo: {e}")
            return Response(
                {"error": f"Error al cerrar ticket: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=["put"], url_path="reopen")
    def reopen(self, request, pk=None):
        result = ActionsTicket.reabrir_ticket(ticket_id=pk)
        ticket = self.get_object()
        serializer = self.get_serializer(ticket)

        if not result.get("success"):
            return Response({"error": result.get("message")}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"message": result.get("message"), "ticket": serializer.data},
            status=status.HTTP_200_OK,
        )

    def partial_update(self, request, *args, **kwargs):
        """Actualización parcial con auditoría automática"""
        ticket = self.get_object()
        reason = request.data.get('reason', '')

        if not reason:
            return Response(
                {"error": "El campo 'reason' (motivo del cambio) es obligatorio para editar un ticket."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Capturar valores anteriores
        old_values = {
            'license_plate': ticket.license_plate,
            'vehicle_type': ticket.vehicle_type.label if ticket.vehicle_type else None,
            'vehicle_type_id': ticket.vehicle_type.id if ticket.vehicle_type else None,
            'entry_time': ticket.entry_time.isoformat() if ticket.entry_time else None,
        }

        # Actualizar el ticket
        serializer = self.get_serializer(ticket, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)

        # Refrescar desde la BD para obtener valores actualizados
        ticket.refresh_from_db()

        # Capturar valores nuevos
        new_values = {
            'license_plate': ticket.license_plate,
            'vehicle_type': ticket.vehicle_type.label if ticket.vehicle_type else None,
            'vehicle_type_id': ticket.vehicle_type.id if ticket.vehicle_type else None,
            'entry_time': ticket.entry_time.isoformat() if ticket.entry_time else None,
        }

        # Detectar cambios
        changes = {}
        field_labels = {
            'license_plate': 'Patente',
            'vehicle_type': 'Tipo de Vehículo',
            'entry_time': 'Hora de Entrada',
        }

        for field, label in field_labels.items():
            old_val = old_values.get(field)
            new_val = new_values.get(field)

            if old_val != new_val:
                changes[label] = {
                    'old': old_val,
                    'new': new_val
                }

        # Registrar en auditoría si hay cambios
        if changes:
            AuditLog.log_change(
                instance=ticket,
                user=request.user,
                action='UPDATE',
                changes=changes,
                reason=reason,
                request=request
            )

        return Response(serializer.data)



@api_view(['POST'])
@permission_classes([AllowAny])  # El OCR no tiene autenticación por sesión
@csrf_exempt
def ocr_detection_receiver(request):
    """
    Endpoint para recibir imágenes de detecciones del sistema OCR
    
    Expected payload:
    - license_plate: Patente detectada
    - image: Archivo de imagen (multipart/form-data)
    - camera_name: Nombre de la cámara (opcional)
    - confidence: Nivel de confianza (opcional)
    """
    try:
        license_plate = request.data.get('license_plate') or request.POST.get('license_plate')
        image_file = request.FILES.get('image')
        camera_name = request.data.get('camera_name') or request.POST.get('camera_name', '')
        confidence = request.data.get('confidence') or request.POST.get('confidence', 0.0)
        
        if not license_plate:
            return Response(
                {'error': 'license_plate es requerido'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not image_file:
            return Response(
                {'error': 'image es requerida'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Normalizar patente
        license_plate = license_plate.upper().strip()
        
        # Crear registro de detección
        detection = OCRDetectionImage.objects.create(
            license_plate=license_plate,
            image=image_file,
            camera_name=camera_name,
            confidence=float(confidence)
        )
        
        return Response({
            'success': True,
            'message': 'Detección guardada correctamente',
            'detection_id': detection.id,
            'license_plate': detection.license_plate,
            'timestamp': detection.detection_timestamp.isoformat()
        }, status=status.HTTP_201_CREATED)
        
    except Exception as e:
        return Response(
            {'error': f'Error al procesar detección: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([AllowAny])
@csrf_exempt
def create_ticket_from_pedestal(request):
    """
    Endpoint para crear un ticket desde el pedestal de bienvenida.

    Flujo:
    1. Solicita frame actual a la cámara OCR vía Redis
    2. Crea el ticket con la patente detectada (o null)
    3. Guarda la imagen capturada
    4. Devuelve datos para imprimir el ticket

    POST /api/ticket/pedestal/create/
    Body:
    {
        "vehicle_type": GENERICO
    }

    Response:
    {
        "success": true,
        "ticket": {
            "id": 123,
            "ticket_number": "T2606050042",
            "license_plate": "ABC123" o null,
            "vehicle_type": "Auto",
            "entry_time": "2025-12-15T10:30:00Z",
            "qr_code_data": "T2606050042",
            "has_image": true
        }
    }
    """
    try:
        from apps.ticket.models import Ticket, VehicleType
        from django.utils.timezone import now
        import json as _json

        _t_start = time.perf_counter()
        _t_db_ms = _t_barrier_ms = _t_print_ms = 0

        # Resolver tipo de vehículo — nunca bloquear la creación del ticket
        vehicle_type_code = request.data.get('vehicle_type')
        vehicle_type = None
        if vehicle_type_code:
            vehicle_type = VehicleType.objects.filter(code=vehicle_type_code).first()
        if vehicle_type is None:
            vehicle_type = VehicleType.objects.filter(code='GENERICO').first()
        if vehicle_type is None:
            vehicle_type = VehicleType.objects.first()
        if vehicle_type is None:
            return Response({'error': 'No hay tipos de vehículo configurados en el sistema'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        # Cableado del pedestal: configurable en BD (Pedestal por slug) con fallback
        # al cableado histórico. Permite N pedestales de entrada por hora, cada uno
        # con su impresora y barrera. Resuelto por request → aplica con reload.
        from apps.settings.models import Pedestal
        ped = Pedestal.resolve(slug=request.data.get('pedestal'), kind=Pedestal.KIND_ENTRADA_HORA)
        ped_slug = ped.slug if ped else 'entrada-hora'
        ped_device_id = (ped.barrier_device_id if ped else '') or 'PEDESTAL_ENTRADA_HORA'
        ped_relay = (ped.barrier_relay if ped else '') or 'R1'
        ped_station = (ped.printer_station_id if ped else '') or 'PEDESTAL'

        # ── CAMINO CRÍTICO 1: crear ticket (sin esperar OCR) ──────────
        _t_db_start = time.perf_counter()
        ticket = Ticket.objects.create(
            license_plate=None,
            vehicle_type=vehicle_type,
            shift=None,
            entry_time=now(),
            status="OPEN"
        )
        ticket.license_plate = f"SIN{ticket.id:06d}"
        ticket.save(update_fields=['license_plate'])
        _t_db_ms = (time.perf_counter() - _t_db_start) * 1000
        logger.info(f"[PEDESTAL] Ticket creado: {ticket.ticket_number} (ID: {ticket.id}) en {_t_db_ms:.0f} ms")

        response_data = {
            'success': True,
            'ticket': {
                'id': ticket.id,
                'ticket_number': ticket.ticket_number,
                'license_plate': ticket.license_plate,
                'vehicle_type': vehicle_type.label,
                'vehicle_type_code': vehicle_type.code,
                'entry_time': ticket.entry_time.isoformat(),
                'qr_code_data': ticket.ticket_number,
                'has_image': False,
            },
            'print_job': None,
            'barrier_opened': False
        }

        # ── CAMINO CRÍTICO 2: imprimir ────────────────────────────────
        if getattr(settings, 'AUTO_PRINT_TICKETS', True):
            try:
                from apps.ticket.printer_redis_client import get_printer_client
                from apps.ticket.escpos_printer import generate_ticket_escpos
                escpos_data = generate_ticket_escpos(ticket)  # QR raster (TICKET_QR_PIXEL_SIZE), no nativo
                _t_print_start = time.perf_counter()
                print_result = get_printer_client().send_print_job(
                    escpos_data=escpos_data, printer_name=None, station_id=ped_station, copies=1,
                    job_metadata={'ticket_id': ticket.id, 'ticket_number': ticket.ticket_number,
                                  'license_plate': ticket.license_plate, 'source': 'pedestal',
                                  'pedestal': ped_slug}
                )
                _t_print_ms = (time.perf_counter() - _t_print_start) * 1000
                if print_result.get('success'):
                    logger.info(f"[PEDESTAL] Impresión enviada: {ticket.ticket_number} ({_t_print_ms:.0f} ms)")
                    response_data['print_job'] = {'success': True, 'message': 'OK', 'job_id': print_result.get('job_id')}
                else:
                    logger.warning(f"[PEDESTAL] Error impresión: {print_result.get('message')}")
                    response_data['print_job'] = {'success': False, 'message': print_result.get('message', 'Error')}
            except Exception as e:
                logger.error(f"[PEDESTAL] Error impresión: {e}", exc_info=True)
                response_data['print_job'] = {'success': False, 'message': str(e)}

        # ── CAMINO CRÍTICO 3: barrera (0.75s después de enviar impresión) ──
        time.sleep(0.75)
        try:
            r = _get_redis_client()
            _t_barrier_start = time.perf_counter()
            r.publish('barrier:command', _json.dumps({
                'command': 'OPEN', 'relay': ped_relay, 'device_id': ped_device_id,
                'timestamp': now().isoformat(), 'requested_by': 'sistema_pedestal',
                'ticket_id': ticket.id, 'ticket_number': ticket.ticket_number,
                'pedestal': ped_slug, 'reason': 'apertura_automatica_ticket'
            }))
            _t_barrier_ms = (time.perf_counter() - _t_barrier_start) * 1000
            response_data['barrier_opened'] = True
            logger.info(f"[PEDESTAL] Barrera abierta: {ticket.ticket_number} ({_t_barrier_ms:.0f} ms)")
        except Exception as e:
            logger.error(f"[PEDESTAL] Error barrera: {e}", exc_info=True)

        _t_total_ms = (time.perf_counter() - _t_start) * 1000
        _barrier = 'OK' if response_data['barrier_opened'] else 'ERROR'
        _print_ok = response_data.get('print_job') and response_data['print_job'].get('success')
        logger.info(
            f"[PEDESTAL PERF] #{ticket.ticket_number} | DB:{_t_db_ms:.0f}ms  "
            f"Barrera:{_t_barrier_ms:.0f}ms  Print:{_t_print_ms:.0f}ms  "
            f"TOTAL:{_t_total_ms:.0f}ms | Barrera:{_barrier} Print:{'OK' if _print_ok else 'ERROR'}"
        )

        # ── SEGUNDO PLANO: OCR → actualizar patente + imagen + auditoría ──
        # Desacoplado en apps/ticket/ocr_enrichment.py. Si el OCR está apagado
        # (settings.OCR_ENRICHMENT_ENABLED=False) igual publica SSE y audita.
        from apps.ticket.ocr_enrichment import enrich_entry_ticket_async
        enrich_entry_ticket_async(ticket.id, pedestal_slug=ped_slug)

        return Response(response_data, status=status.HTTP_201_CREATED)

    except Exception as e:
        return Response(
            {'error': f'Error al crear ticket: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['GET'])
def get_vehicle_types(request):
    """
    Endpoint para obtener todos los tipos de vehículos disponibles

    GET /api/ticket/vehicle-types/

    Response:
    [
        {"id": 1, "code": "AUTO", "label": "Auto"},
        {"id": 2, "code": "MOTO", "label": "Moto"},
        ...
    ]
    """
    vehicle_types = VehicleType.objects.all().order_by('label')
    data = [
        {
            'id': vt.id,
            'code': vt.code,
            'label': vt.label
        }
        for vt in vehicle_types
    ]
    return Response(data, status=status.HTTP_200_OK)


@api_view(['POST'])
@permission_classes([AllowAny])
@csrf_exempt
def process_rfid_subscriber_entry(request):
    """
    Endpoint para procesar entrada de abonados con tarjeta RFID.

    Flujo:
    1. Recibe UID de tarjeta RFID
    2. Envía comando de apertura de barrera a Redis
    3. (Futuro: validar contra BD de abonados)

    POST /api/ticket/rfid/subscriber-entry/
    Body:
    {
        "rfid_uid": "A1B2C3D4E5F6"
    }

    Response:
    {
        "success": true,
        "message": "Barrera abierta para abonado",
        "rfid_uid": "A1B2C3D4E5F6",
        "barrier_opened": true
    }
    """
    try:
        import redis
        import json
        from django.utils.timezone import now

        # Obtener UID de la tarjeta RFID
        rfid_uid = request.data.get('rfid_uid')

        if not rfid_uid:
            return Response(
                {'error': 'rfid_uid es requerido'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Normalizar UID (mayúsculas, sin espacios)
        rfid_uid = rfid_uid.replace(' ', '').upper().strip()

        # TODO: Aquí se validará contra la base de datos de abonados
        # Por ahora, abrimos la barrera directamente

        # Abrir barrera para entrada de abonados
        try:
            r = get_redis()

            barrier_command = {
                'command': 'OPEN',
                'relay': 'R1',
                'device_id': 'PEDESTAL_ABONADOS',  # Device ID específico
                'timestamp': now().isoformat(),
                'requested_by': 'sistema_abonados',
                'rfid_uid': rfid_uid,
                'reason': 'entrada_abonado_rfid'
            }

            r.publish('barrier:command', json.dumps(barrier_command))
            logger.info(f"Comando de apertura enviado para abonado (RFID: {rfid_uid})")
            barrier_opened = True

        except Exception as e:
            logger.error(f"Error al enviar comando de apertura: {e}", exc_info=True)
            barrier_opened = False

        # Preparar respuesta
        response_data = {
            'success': True,
            'message': 'Barrera abierta para abonado' if barrier_opened else 'Entrada registrada pero barrera no responde',
            'rfid_uid': rfid_uid,
            'barrier_opened': barrier_opened,
            'timestamp': now().isoformat()
        }

        # Log del evento
        logger.info(f"Entrada de abonado procesada - RFID: {rfid_uid} | Barrera: {barrier_opened}")

        return Response(response_data, status=status.HTTP_200_OK)

    except Exception as e:
        logger.error(f"Error procesando entrada de abonado: {e}", exc_info=True)
        return Response(
            {'error': f'Error al procesar entrada: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([AllowAny])
@csrf_exempt
def process_rfid_subscriber_exit(request):
    """
    Endpoint para procesar salida de abonados con tarjeta RFID.

    Flujo:
    1. Recibe UID de tarjeta RFID o código QR de ticket
    2. Si es un ticket QR (formato T...-...), valida que esté CERRADO (pagado)
    3. Si es tarjeta RFID, valida contra BD de abonados (TODO)
    4. Solo abre barrera si la validación es exitosa

    POST /api/ticket/rfid/subscriber-exit/
    Body:
    {
        "rfid_uid": "A1B2C3D4E5F6"  // o "T2606050042" para tickets QR
    }

    Response:
    {
        "success": true,
        "message": "Barrera abierta para salida de abonado",
        "rfid_uid": "A1B2C3D4E5F6",
        "barrier_opened": true
    }
    """
    try:
        import redis
        import json
        from django.utils.timezone import now
        import traceback

        logger.info("=" * 80)
        logger.info("ENDPOINT: /api/ticket/rfid/subscriber-exit/ - INICIO")
        logger.info("=" * 80)

        # Obtener UID de la tarjeta RFID o código QR
        rfid_uid = request.data.get('rfid_uid')
        logger.info(f"Request body recibido: {request.data}")
        logger.info(f"Codigo recibido: {rfid_uid}")

        if not rfid_uid:
            logger.warning("ERROR: rfid_uid no proporcionado")
            return Response(
                {'error': 'rfid_uid es requerido'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Normalizar código (mayúsculas, sin espacios)
        rfid_uid = rfid_uid.replace(' ', '').upper().strip()
        logger.info(f"Codigo normalizado: {rfid_uid}")

        # ============================================================
        # DETECTAR SI ES UN TICKET QR O UNA TARJETA RFID
        # ============================================================
        # Formato ticket QR: T2606050042 (empieza con T; las tarjetas RFID son
        # hex y nunca empiezan con T, así que el prefijo alcanza para distinguir).
        is_ticket_qr = rfid_uid.startswith('T')

        if is_ticket_qr:
            # ========================================================
            # ES UN TICKET QR - VALIDAR QUE ESTÉ PAGADO
            # ========================================================
            logger.info(f"Tipo detectado: TICKET QR")
            logger.info(f"Validando ticket: {rfid_uid}")

            # Buscar el ticket por su ticket_number (campo persistido e indexado)
            ticket = Ticket.objects.filter(ticket_number=rfid_uid).first()
            if ticket is None:
                logger.warning(f"Ticket no encontrado: {rfid_uid}")
                return Response(
                    {'error': 'Ticket no encontrado'},
                    status=status.HTTP_404_NOT_FOUND
                )

            # VALIDAR QUE EL TICKET ESTÉ CERRADO (PAGADO) O ANULADO
            if ticket.status not in Ticket.ESTADOS_SALIDA:
                logger.warning(f"Ticket NO PAGADO: {rfid_uid} - Estado: {ticket.status}")
                return Response(
                    {
                        'error': 'Ticket no pagado',
                        'message': 'Por favor, abone su ticket en caja antes de salir',
                        'ticket_status': ticket.status
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

            logger.info(f"Ticket PAGADO - Autorizando apertura de barrera")
            reason = 'salida_ticket_qr_pagado'
            log_identifier = f"Ticket: {rfid_uid}"

        else:
            # ========================================================
            # ES UNA TARJETA RFID - VALIDAR ABONADO
            # ========================================================
            logger.info(f"Tipo detectado: TARJETA RFID")

            # TODO: Aquí se validará contra la base de datos de abonados
            # Por ahora, permitimos todas las tarjetas RFID
            logger.info(f"Tarjeta RFID: {rfid_uid} - Permitida (sin validación de abonados)")
            reason = 'salida_abonado_rfid'
            log_identifier = f"RFID: {rfid_uid}"

        # ============================================================
        # ABRIR BARRERA (solo si pasó las validaciones)
        # ============================================================
        RFID_BARRIER_ENABLED = False  # TEMPORAL: deshabilitar apertura por RFID

        barrier_opened = False
        try:
            if reason == 'salida_abonado_rfid' and not RFID_BARRIER_ENABLED:
                logger.warning(f"⚠ Apertura RFID DESHABILITADA temporalmente - {log_identifier}")
            else:
                logger.info(f"Conectando a Redis...")

                r = get_redis()

                r.ping()
                logger.info("Conexion a Redis OK")

                barrier_command = {
                    'command': 'OPEN',
                    'relay': 'R1',
                    'device_id': 'PEDESTAL_SALIDA_HORA',
                    'timestamp': now().isoformat(),
                    'requested_by': 'sistema_abonados',
                    'rfid_uid': rfid_uid,
                    'reason': reason
                }

                logger.info(f"Publicando comando de apertura - {log_identifier}")

                result = r.publish('barrier:command', json.dumps(barrier_command))
                logger.info(f"Comando publicado. Suscriptores: {result}")

                if result == 0:
                    logger.warning("No hay suscriptores en 'barrier:command'")

                barrier_opened = True

        except redis.exceptions.ConnectionError as e:
            logger.error(f"ERROR conectando a Redis: {e}")
            barrier_opened = False
        except Exception as e:
            logger.error(f"ERROR enviando comando: {e}")
            barrier_opened = False

        # Preparar respuesta
        response_data = {
            'success': True,
            'message': 'Barrera abierta' if barrier_opened else 'Barrera no responde',
            'rfid_uid': rfid_uid,
            'barrier_opened': barrier_opened,
            'timestamp': now().isoformat()
        }

        if is_ticket_qr:
            response_data['ticket_validated'] = True
            response_data['ticket_status'] = 'CLOSED'

        logger.info(f"RESULTADO: {log_identifier} | Barrera: {barrier_opened}")
        logger.info("=" * 80)

        return Response(response_data, status=status.HTTP_200_OK)

    except Exception as e:
        logger.error(f"ERROR CRITICO: {e}")
        import traceback
        logger.error(traceback.format_exc())
        return Response(
            {'error': f'Error al procesar salida: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


_PEDESTAL_DEVICE_MAP = {
    'ENTRADA_HORA': 'PEDESTAL_ENTRADA_HORA',
    'ENTRADA_ABONADOS': 'PEDESTAL_ABONADOS',
    'SALIDA': 'PEDESTAL_SALIDA_HORA',
}


def _get_ocr_redis_client():
    """
    Redis client apuntando al DB del sistema OCR/pedestal (settings.REDIS_OCR_DB,
    que cae a settings.REDIS_DB). En producción todo corre en DB 1 vía .env.
    """
    return get_ocr_redis()


def _capture_frame_via_redis(camera_name, timeout=3.0):
    """Solicita un frame al sistema OCR vía Redis pub/sub. Retorna base64 o None."""
    import uuid
    from django.utils.timezone import now
    try:
        r = _get_ocr_redis_client()   # DEBE usar el DB del OCR (1), no el de Django (0)
        request_id = str(uuid.uuid4())
        temp_pubsub = r.pubsub()
        temp_pubsub.subscribe('ocr:frame:response')

        r.publish('ocr:frame:request', json.dumps({
            'camera_name': camera_name,
            'request_id': request_id,
            'timestamp': now().isoformat(),
        }))

        start = time.time()
        while (time.time() - start) < timeout:
            msg = temp_pubsub.get_message(timeout=0.5)
            if msg and msg['type'] == 'message':
                try:
                    resp = json.loads(msg['data'])
                    if resp.get('request_id') == request_id and resp.get('success'):
                        temp_pubsub.unsubscribe()
                        temp_pubsub.close()
                        return resp.get('image')
                except (json.JSONDecodeError, Exception):
                    continue

        temp_pubsub.unsubscribe()
        temp_pubsub.close()
        return None
    except Exception as e:
        logger.error(f"[RFID] Error capturando frame '{camera_name}': {e}")
        return None


def _save_manual_captures(event_id, pedestal, redis_channel):
    """
    Background: captura ambas cámaras del pedestal de abonados y las guarda
    en el FrequentClientEvent. Republica SSE una vez que las imágenes están listas
    para que el panel las muestre sin necesidad de recarga manual.
    """
    import base64
    from django.core.files.base import ContentFile
    from django.utils.timezone import now
    from apps.ticket.models import FrequentClientEvent

    # Cámara primaria = la que usó la tarjeta; secundaria = la opuesta.
    # Cámaras asignadas dinámicamente desde el panel (BD) → default settings.
    from apps.ticket.ocr_enrichment import resolve_camera, ROLE_SUBSCRIBER_ENTRY, ROLE_SUBSCRIBER_EXIT
    cam_entry = resolve_camera(ROLE_SUBSCRIBER_ENTRY, getattr(settings, 'OCR_CAMERA_SUBSCRIBER_ENTRY', 'Entrada abonado'))
    cam_exit = resolve_camera(ROLE_SUBSCRIBER_EXIT, getattr(settings, 'OCR_CAMERA_SUBSCRIBER_EXIT', 'Salida abonado'))
    if pedestal in ('ENTRADA_ABONADOS', 'ENTRADA_MIXTA'):
        cam_primary, cam_secondary = cam_entry, cam_exit
    else:
        cam_primary, cam_secondary = cam_exit, cam_entry

    img_primary   = _capture_frame_via_redis(cam_primary)
    img_secondary = _capture_frame_via_redis(cam_secondary)

    if not img_primary and not img_secondary:
        return

    try:
        event = FrequentClientEvent.objects.get(id=event_id)
        ts = now().strftime('%Y%m%d_%H%M%S')

        if img_primary:
            data = base64.b64decode(img_primary)
            event.capture_image.save(f"{ts}_primary.jpg", ContentFile(data), save=False)

        if img_secondary:
            data = base64.b64decode(img_secondary)
            event.capture_image_secondary.save(f"{ts}_secondary.jpg", ContentFile(data), save=False)

        update_fields = []
        if img_primary:
            update_fields.append('capture_image')
        if img_secondary:
            update_fields.append('capture_image_secondary')
        event.save(update_fields=update_fields)

        logger.info(f"[RFID] Capturas guardadas para evento {event_id} (primary={bool(img_primary)}, secondary={bool(img_secondary)})")

        # Republicar SSE para que el panel recargue y muestre las imágenes
        r = _get_redis_client()
        r.publish(redis_channel, json.dumps({
            'event': 'subscriber_manual',
            'event_id': event_id,
            'timestamp': now().isoformat(),
        }))

    except Exception as e:
        logger.error(f"[RFID] Error guardando capturas manuales evento {event_id}: {e}", exc_info=True)


@api_view(['POST'])
@permission_classes([AllowAny])
@csrf_exempt
def validate_rfid(request):
    """
    Endpoint unificado para validación RFID en los 3 pedestales.

    POST /api/ticket/rfid/validate/
    Body: { "rfid_uid": "A1B2C3D4", "pedestal": "ENTRADA_HORA" | "ENTRADA_ABONADOS" | "SALIDA" }

    Lógica:
    1. Si el UID coincide con una MasterCard activa asignada al pedestal → abre barrera (tipo: master)
    2. Si el pedestal es ENTRADA_ABONADOS o SALIDA y el UID coincide con un FrequentClient activo → abre barrera (tipo: subscriber)
    3. Si no → acceso denegado
    """
    from apps.ticket.models import MasterCard, FrequentClient
    from django.utils.timezone import now

    rfid_uid = request.data.get('rfid_uid', '')
    pedestal_raw = request.data.get('pedestal', '').strip()

    if not rfid_uid:
        return Response({'success': False, 'error': 'rfid_uid es requerido'}, status=status.HTTP_400_BAD_REQUEST)

    rfid_uid = rfid_uid.replace(' ', '').upper().strip()

    # Resolver el pedestal: por slug (config en BD) o por la key histórica.
    from apps.settings.models import Pedestal
    _ped = Pedestal.resolve(slug=pedestal_raw.lower())
    if _ped:
        device_id = _ped.barrier_device_id
        pedestal = _ped.kind  # normaliza a la key lógica para las ramas de abonados
    else:
        pedestal = pedestal_raw.upper()
        device_id = _PEDESTAL_DEVICE_MAP.get(pedestal)

    if not device_id:
        return Response({'success': False, 'error': 'pedestal inválido'}, status=status.HTTP_400_BAD_REQUEST)

    # Log de todo intento de lectura, sea reconocida o no
    logger.info(f"[RFID] Lectura recibida: uid={rfid_uid} pedestal={pedestal}")

    def _open_barrier(reason):
        try:
            r = _get_redis_client()
            r.publish('barrier:command', json.dumps({
                'command': 'OPEN',
                'relay': 'R1',
                'device_id': device_id,
                'timestamp': now().isoformat(),
                'requested_by': 'rfid_validate',
                'rfid_uid': rfid_uid,
                'reason': reason,
            }))
            return True
        except Exception as e:
            logger.error(f"[RFID] Error abriendo barrera: {e}")
            return False

    # 1. Tarjeta maestra — pedestal específico o universal (pedestal=null)
    from django.db.models import Q
    master = MasterCard.objects.filter(
        Q(rfid_uid__iexact=rfid_uid, is_active=True) &
        (Q(pedestal=pedestal) | Q(pedestal__isnull=True))
    ).first()
    if master:
        scope = master.pedestal or 'TODOS'
        opened = _open_barrier('master_card')
        logger.info(f"[RFID] MASTER OK: '{master.label or rfid_uid}' scope={scope} → {pedestal} | barrera={opened}")

        # Guardar evento en FrequentClientEvent para pedestales de abonados / entrada mixta / salida
        if pedestal in ('ENTRADA_ABONADOS', 'SALIDA', 'SALIDA_HORA', 'ENTRADA_MIXTA') and opened:
            from apps.ticket.ocr_enrichment import resolve_camera, ROLE_SUBSCRIBER_ENTRY, ROLE_SUBSCRIBER_EXIT
            is_entry = pedestal in ('ENTRADA_ABONADOS', 'ENTRADA_MIXTA')
            # Cámara: la del pedestal (BD, por slug) si está configurada; si no, el rol global.
            if _ped and _ped.camera_patente:
                camera_name = _ped.camera_patente
            elif is_entry:
                camera_name = resolve_camera(ROLE_SUBSCRIBER_ENTRY, getattr(settings, 'OCR_CAMERA_SUBSCRIBER_ENTRY', 'Entrada abonado'))
            else:
                camera_name = resolve_camera(ROLE_SUBSCRIBER_EXIT, getattr(settings, 'OCR_CAMERA_SUBSCRIBER_EXIT', 'Salida abonado'))
            event_type = 'ENTRY_MANUAL' if is_entry else 'EXIT_MANUAL'

            # Notificar al script pedestal para que aplique cooldown de 10s en el OCR
            try:
                r = _get_redis_client()
                r.publish('pedestal_abonados:barrier_opened', json.dumps({
                    'source': 'rfid_master',
                    'pedestal': pedestal,
                    'label': master.label or rfid_uid,
                }))
            except Exception as _e:
                logger.warning(f"[RFID] Error notificando cooldown al pedestal: {_e}")

            try:
                event = FrequentClientEvent.objects.create(
                    event_type=event_type,
                    camera_name=camera_name,
                    license_plate=None,
                    subscriber=None,
                    subscriber_name=f"Tarjeta maestra: {master.label or rfid_uid}",
                    opened_by='rfid_master',
                )
                logger.info(f"[RFID] Evento manual guardado: {event_type} en {camera_name}")

                # Publicar SSE inmediatamente (sin imágenes aún) — canal por slug si hay pedestal
                channel = _ped.channel_events if _ped else (
                    'entrada_abonados:events' if is_entry else 'salida_abonados:events'
                )
                try:
                    r = _get_redis_client()
                    r.publish(channel, json.dumps({
                        'event': 'subscriber_manual',
                        'event_id': event.id,
                        'timestamp': event.timestamp.isoformat(),
                    }))
                except Exception as pub_error:
                    logger.error(f"[RFID] Error publicando a Redis: {pub_error}")

                # Capturar ambas cámaras en background y republicar SSE con imágenes
                threading.Thread(
                    target=_save_manual_captures,
                    args=(event.id, pedestal, channel),
                    daemon=True,
                ).start()

            except Exception as e:
                logger.error(f"[RFID] Error guardando evento manual: {e}", exc_info=True)

        return Response({'success': True, 'type': 'master', 'message': 'Acceso de operador', 'barrier_opened': opened})

    # 2. Abonado (entrada/salida de abonados, salida por hora y entrada mixta)
    if pedestal in ('ENTRADA_ABONADOS', 'SALIDA', 'SALIDA_HORA', 'ENTRADA_MIXTA'):
        # Los desactivados (de cualquier perfil) ya quedan afuera por is_active=True.
        client = FrequentClient.objects.filter(rfid_uid__iexact=rfid_uid, is_active=True).first()
        if client:
            # #7: el AUTORIZADO con fecha límite pasada no abre. Mismo formato de
            # respuesta que una tarjeta no reconocida.
            from apps.ticket.helpers import autorizados
            acceso = autorizados.estado_acceso(client.profile_type, client.is_active, client.subscription_end)
            if acceso != autorizados.ACCESO_OK:
                logger.warning(
                    f"[RFID] AUTORIZADO RECHAZADO ({acceso}): {client.full_name} "
                    f"({client.license_plate}) → {pedestal} | vence={client.subscription_end}"
                )
                return Response(
                    {'success': False, 'error': 'Autorización vencida'},
                    status=status.HTTP_403_FORBIDDEN,
                )
            # Decisión del cliente: el abono vencido del FRECUENTE ABRE IGUAL; solo se informa al kiosk.
            opened = _open_barrier('subscriber_rfid')
            is_entry = pedestal in ('ENTRADA_ABONADOS', 'ENTRADA_MIXTA')
            sub_end = client.subscription_end
            is_expired = bool(sub_end and sub_end < now())
            msg = '¡Bienvenido!' if is_entry else '¡Hasta pronto!'
            logger.info(
                f"[RFID] ABONADO OK: {client.full_name} ({client.license_plate}) → {pedestal} "
                f"| vencido={is_expired} barrera={opened}"
            )
            return Response({
                'success': True,
                'type': 'subscriber',
                'message': msg,
                'subscriber_name': client.full_name,
                'license_plate': client.license_plate,
                'subscription_end': sub_end.date().isoformat() if sub_end else None,
                'is_expired': is_expired,
                'barrier_opened': opened,
            })

    # 3. No reconocida — log y silencio total (el frontend no muestra nada)
    logger.warning(f"[RFID] NO RECONOCIDA: uid={rfid_uid} pedestal={pedestal}")
    return Response({'success': False, 'error': 'Tarjeta no autorizada'}, status=status.HTTP_403_FORBIDDEN)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def void_ticket(request, pk):
    """Anula un ticket abierto (queda en $0, sin factura, y puede salir 15 minutos).

    POST /api/ticket/<pk>/void/
    Body: {"reason": "DUPLICADO", "note": "..."}   (con "OTRO" la nota es obligatoria)

    403 si el usuario no tiene el permiso "Puede anular tickets".
    400 si la razón no es válida, falta la nota o el ticket no está abierto.
    """
    from apps.settings.models import puede_anular

    if not puede_anular(request.user):
        return Response({'error': 'No tenés permiso para anular tickets.'}, status=status.HTTP_403_FORBIDDEN)

    ticket = Ticket.objects.filter(pk=pk).first()
    if ticket is None:
        return Response({'error': 'Ticket no encontrado'}, status=status.HTTP_404_NOT_FOUND)

    result = ActionsTicket.anular_ticket(
        ticket, request.user,
        reason=request.data.get('reason'),
        note=request.data.get('note') or '',
        request=request,
    )
    if not result.get('success'):
        return Response({'error': result.get('message')}, status=status.HTTP_400_BAD_REQUEST)

    ticket.refresh_from_db()
    logger.info(f"Ticket {ticket.ticket_number} anulado por {request.user.username} ({ticket.void_reason})")
    return Response(
        {'message': result.get('message'), 'ticket': TicketSerializer(ticket).data},
        status=status.HTTP_200_OK,
    )


@api_view(['POST'])
@permission_classes([AllowAny])
@csrf_exempt
def process_qr_exit(request):
    """
    Endpoint para procesar salida con ticket QR escaneado.

    Flujo:
    1. Recibe ticket_number del QR escaneado
    2. Valida que el ticket existe y está CERRADO (pagado)
    3. Envía comando de apertura de barrera a Redis
    4. (Futuro: registrar hora de salida física)

    POST /api/ticket/qr/exit/
    Body:
    {
        "ticket_number": "T2606050042"
    }

    Response:
    {
        "success": true,
        "message": "Barrera abierta. Puede salir.",
        "ticket_number": "T2606050042",
        "license_plate": "ABC123",
        "barrier_opened": true
    }
    """
    try:
        import redis
        import json
        from django.utils.timezone import now

        # Obtener ticket_number del QR
        ticket_number = request.data.get('ticket_number')

        if not ticket_number:
            return Response(
                {'error': 'ticket_number es requerido'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Normalizar ticket_number
        ticket_number = ticket_number.strip().upper()

        # Resolver el ticket: el barcode lleva el id numérico; el QR lleva el
        # ticket_number completo (ahora campo persistido e indexado, así que se
        # busca directo por el campo en vez de parsear el id del string).
        # QR:      "T2606050042"  → buscar por ticket_number (la 'T' lo distingue)
        # Barcode: "007939" / "7939"   → es el id directamente (puro numérico)
        if ticket_number.isdigit():
            ticket = Ticket.objects.filter(id=int(ticket_number)).first()
        elif ticket_number.startswith('T'):
            ticket = Ticket.objects.filter(ticket_number=ticket_number).first()
        else:
            return Response(
                {'error': 'Formato de ticket inválido. Esperado: T{AAMMDD}{NNNN} o ID numérico.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if ticket is None:
            return Response(
                {'error': 'Ticket no encontrado'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Validar que el ticket esté CERRADO (pagado)
        # Un pase re-entrante solo abre si está vigente. Si venció, lo resuelve el cajero.
        reentrant_exit = ticket.reentry_is_valid()
        if ticket.es_pase() and not reentrant_exit:
            return Response(
                {
                    'error': 'Pase vencido',
                    'message': 'Su pase re-entrante venció. Por favor, diríjase a la caja',
                    'ticket_status': ticket.status
                },
                status=status.HTTP_400_BAD_REQUEST
            )
        if ticket.status not in Ticket.ESTADOS_SALIDA:
            return Response(
                {
                    'error': 'Ticket no pagado',
                    'message': 'Por favor, abone su ticket en caja antes de salir',
                    'ticket_status': ticket.status
                },
                status=status.HTTP_400_BAD_REQUEST
            )
        if ticket.tolerancia_vencida():
            return Response(
                {
                    'error': 'Tolerancia vencida',
                    'message': ('Pasó el tiempo para salir después de la anulación. Por favor, diríjase a la caja'
                                if ticket.status == 'ANULADO' else
                                'Pasó el tiempo para salir después de pagar. Por favor, diríjase a la caja'),
                    'ticket_status': ticket.status
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        def abrir_barrera_salida():
            r = get_redis()

            barrier_command = {
                'command': 'OPEN',
                'relay': 'R1',
                'device_id': 'PEDESTAL_SALIDA_HORA',  # Device ID de salida
                'timestamp': now().isoformat(),
                'requested_by': 'sistema_qr_exit',
                'ticket_id': ticket.id,
                'ticket_number': ticket.ticket_number,
                'reason': 'salida_ticket_qr'
            }

            r.publish('barrier:command', json.dumps(barrier_command))
            logger.info(f"Comando de apertura enviado para salida (Ticket: {ticket.ticket_number})")

        # Abrir barrera para salida
        barrier_opened = False
        try:
            abrir_barrera_salida()
            barrier_opened = True

        except Exception as e:
            logger.error(f"Error al enviar comando de apertura: {e}", exc_info=True)
            barrier_opened = False

        if barrier_opened:
            from apps.ticket.helpers.salida_real import registrar_salida
            registrar_salida(ticket.id)
            if reentrant_exit:
                from apps.ticket.helpers import reentry
                reentry.registrar_movimiento(ticket, entrada=False, camera_name='Salida', opened_by='qr')

        # Preparar respuesta
        response_data = {
            'success': True,
            'message': 'Barrera abierta. Puede salir.' if barrier_opened else 'Ticket válido pero barrera no responde',
            'ticket_number': ticket.ticket_number,
            'ticket_id': ticket.id,
            'license_plate': ticket.license_plate,
            'vehicle_type': ticket.vehicle_type.label if ticket.vehicle_type else None,
            'entry_time': ticket.entry_time.isoformat() if ticket.entry_time else None,
            'exit_time': ticket.exit_time.isoformat() if ticket.exit_time else None,
            'total_amount': float(ticket.total_amount) if ticket.total_amount else None,
            'barrier_opened': barrier_opened,
            'reentry': reentrant_exit,
            'reentry_until': localtime(ticket.reentry_until).strftime('%d/%m %H:%M') if reentrant_exit else None,
            'timestamp': now().isoformat()
        }

        # Log del evento
        logger.info(f"Salida con QR procesada - Ticket: {ticket.ticket_number} | Patente: {ticket.license_plate} | Barrera: {barrier_opened}")

        return Response(response_data, status=status.HTTP_200_OK)

    except Exception as e:
        logger.error(f"Error procesando salida con QR: {e}", exc_info=True)
        return Response(
            {'error': f'Error al procesar salida: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['POST'])
@permission_classes([AllowAny])
@csrf_exempt
def process_qr_reentry(request):
    """Reingreso con un ticket re-entrante escaneado en el pedestal de entrada.

    POST /api/ticket/qr/reentry/
    Body: {"ticket_number": "T2606050042", "pedestal": "entrada-1"}

    Abre la barrera solo si el pase está cobrado y vigente.
    """
    from apps.settings.models import Pedestal
    from django.utils.timezone import now

    numero = str(request.data.get('ticket_number') or '').strip().upper()
    ticket = Ticket.objects.filter(ticket_number=numero).first() if numero else None
    ped = Pedestal.resolve(slug=request.data.get('pedestal'))
    if ped is None or ped.kind not in (Pedestal.KIND_ENTRADA_MIXTA, Pedestal.KIND_ENTRADA_HORA):
        return Response({'error': 'Pedestal de entrada inválido'}, status=status.HTTP_400_BAD_REQUEST)

    def rechazo(titulo, detalle):
        return Response({'error': titulo, 'message': detalle}, status=status.HTTP_400_BAD_REQUEST)

    if ticket is None or not ticket.es_pase():
        return rechazo('Ticket no habilitado', 'Este ticket no permite volver a entrar. Consulte en caja.')
    if not ticket.reentry_is_valid():
        return rechazo('Ticket vencido', 'Venció el pase para volver a entrar. Consulte en caja.')

    try:
        get_redis().publish('barrier:command', json.dumps({
            'command': 'OPEN', 'relay': ped.barrier_relay or 'R1', 'device_id': ped.barrier_device_id,
            'timestamp': now().isoformat(), 'requested_by': 'sistema_qr_reentry',
            'ticket_id': ticket.id, 'ticket_number': ticket.ticket_number,
            'pedestal': ped.slug, 'reason': 'reingreso_ticket_qr',
        }))
    except Exception as e:
        logger.error(f"Error abriendo barrera de reingreso ({ticket.ticket_number}): {e}", exc_info=True)
        return Response({'error': 'La barrera no responde', 'message': 'Consulte en caja.'},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE)

    logger.info(f"Reingreso con QR - Ticket: {ticket.ticket_number} | Pedestal: {ped.slug}")
    from apps.ticket.helpers import reentry
    reentry.registrar_movimiento(ticket, entrada=True, camera_name=ped.name or 'Entrada', opened_by='qr')
    return Response({'success': True, 'ticket_number': ticket.ticket_number,
                     'license_plate': ticket.license_plate, 'barrier_opened': True})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def force_open_barrier(request):
    """
    Endpoint para forzar apertura de barrera sin crear ticket

    Solo abre la barrera del pedestal manualmente.

    POST /api/ticket/force-open-barrier/
    Body (opcional):
    {
        "pedestal": "entrada-hora",  // slug; el server resuelve el device_id (fuente de verdad: BD)
        "direction": "entry"          // entry|exit (exit solo en bidireccional)
    }
    Compat: si no se manda `pedestal`, acepta `device_id` directo.
    """
    try:
        import redis
        import json
        from django.utils.timezone import now
        from django.conf import settings
        from apps.settings.models import Pedestal

        # Fuente de verdad: el pedestal (BD). El front manda el slug; el server
        # resuelve device_id/relay. `device_id` directo queda como compatibilidad.
        slug = request.data.get('pedestal')
        direction = (request.data.get('direction') or 'entry').lower()
        ped = Pedestal.resolve(slug=slug) if slug else None
        if ped:
            if direction == 'exit':
                device_id = ped.barrier_device_id_exit or ped.barrier_device_id
            else:
                device_id = ped.barrier_device_id
            relay = ped.barrier_relay or 'R1'
        else:
            device_id = request.data.get('device_id', 'PEDESTAL_ENTRADA_HORA')
            relay = request.data.get('relay', 'R1')
            allowed_devices = ['PEDESTAL_ENTRADA_HORA', 'PEDESTAL_ABONADOS', 'PEDESTAL_SALIDA_HORA']
            if device_id not in allowed_devices:
                return Response(
                    {
                        'success': False,
                        'error': f'device_id no válido. Permitidos: {", ".join(allowed_devices)}'
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )

        # Conectar a Redis
        r = get_redis()

        # Enviar comando de apertura de barrera
        barrier_command = {
            'command': 'OPEN',
            'relay': relay,
            'device_id': device_id,
            'timestamp': now().isoformat(),
            'requested_by': f'usuario_{request.user.username}',
            'reason': 'apertura_manual_forzada'
        }

        r.publish('barrier:command', json.dumps(barrier_command))

        # Notificar pedestal de salida (para que su pantalla muestre apertura manual).
        # Vale para la salida configurada por BD (kind SALIDA_HORA) o el device legacy.
        is_salida = (ped and ped.kind == Pedestal.KIND_SALIDA_HORA) or device_id == 'PEDESTAL_SALIDA_HORA'
        if is_salida:
            ts = int(now().timestamp())
            r.setex('salida_abonados:barrier_event', 30, json.dumps({
                'source': 'manual',
                'event_id': f'manual_{ts}',
                'requested_by': request.user.username,
                'triggered_at': now().isoformat(),
                'license_plate_ticket': '',
                'license_plate_ocr': '',
            }))

        logger.info(f"Apertura manual de barrera ({device_id}) solicitada por {request.user.username}")

        return Response({
            'success': True,
            'message': f'Comando de apertura enviado a la barrera ({device_id})',
            'device_id': device_id,
            'user': request.user.username
        }, status=status.HTTP_200_OK)

    except Exception as e:
        logger.error(f"Error al enviar comando de apertura manual: {e}", exc_info=True)
        return Response(
            {
                'success': False,
                'error': f'Error al abrir barrera: {str(e)}'
            },
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def open_exit_barrier(request):
    """
    Abre la barrera de salida (PEDESTAL_SALIDA_HORA) sin crear ticket.

    POST /api/ticket/open-exit-barrier/
    """
    try:
        import redis as redis_lib
        import json
        from django.utils.timezone import now
        from django.conf import settings
        from apps.settings.models import Pedestal

        r = get_redis()

        # device_id de la barrera de salida desde el modelo (fuente de verdad).
        ped = Pedestal.resolve(kind=Pedestal.KIND_SALIDA_HORA)
        device_id = (ped.barrier_device_id if ped else '') or 'PEDESTAL_SALIDA_HORA'
        relay = (ped.barrier_relay if ped else '') or 'R1'

        barrier_command = {
            "command": "OPEN",
            "relay": relay,
            "device_id": device_id,
            "timestamp": now().isoformat(),
            "requested_by": f"usuario_{request.user.username}",
            "reason": "apertura_manual_forzada",
        }

        r.publish("barrier:command", json.dumps(barrier_command))

        # Notificar pedestal de salida para que muestre apertura manual en pantalla
        ts = int(now().timestamp())
        r.setex("salida_abonados:barrier_event", 30, json.dumps({
            "source": "manual",
            "event_id": f"manual_{ts}",
            "requested_by": request.user.username,
            "triggered_at": now().isoformat(),
            "license_plate_ticket": "",
            "license_plate_ocr": "",
        }))

        logger.info(f"Apertura manual barrera de salida solicitada por {request.user.username}")

        return Response({"success": True}, status=status.HTTP_200_OK)

    except Exception as e:
        logger.error(f"Error al abrir barrera de salida: {e}", exc_info=True)
        return Response({"success": False, "error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
