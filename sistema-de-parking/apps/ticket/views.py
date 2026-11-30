from decimal import Decimal
import json
import io
import logging
import qrcode
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.lib.utils import ImageReader

from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin

# Logger
logger = logging.getLogger('apps')
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models import Q, F, Case, When, Value, IntegerField, DateTimeField, CharField, Count
from django.db.models.expressions import RawSQL
from django.http import JsonResponse, HttpResponseBadRequest, HttpResponse, StreamingHttpResponse
from django.shortcuts import render, get_object_or_404
from django.utils.dateparse import parse_date
from django.utils.timezone import now, localtime
from django.views import View
from django.views.generic import TemplateView
from .models import Ticket, FrequentClient, Tariff, VehicleType, OCRDetectionImage, FrequentClientEvent
from .ocr_redis_client import get_ocr_client
from django.core.files.base import ContentFile
from django.conf import settings
from ..home.views import IndexView
from view_breadcrumbs import BaseBreadcrumbMixin
from django.urls import reverse_lazy

# =========================
# Helpers
# =========================
def _generate_ticket_pdf(ticket: Ticket, qr_size: int = 80):
    """Genera el PDF con QR para un ticket dado.

    Args:
        ticket: Objeto Ticket del modelo Django.
        qr_size: Tamaño del QR en puntos PDF (default 80). Usar 160 para test doble.
    """
    try:
        # Generar QR con URL al panel de finalización
        from django.conf import settings
        base_url = getattr(settings, 'BASE_URL', 'http://localhost:8000')
        qr_data = f"{base_url}/ticket/finish/{ticket.id}"
        box_size = max(5, qr_size // 8)  # Escalar resolución con el tamaño físico
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_L,
            box_size=box_size,
            border=2,
        )
        qr.add_data(qr_data)
        qr.make(fit=True)

        qr_img = qr.make_image(fill_color="black", back_color="white")
        qr_buffer = io.BytesIO()
        qr_img.save(qr_buffer, format="PNG")
        qr_buffer.seek(0)
        qr_image = ImageReader(qr_buffer)
    except Exception as e:
        logger.warning(f"Error generando QR para PDF: {e}")
        # Si falla el QR, usar None (el PDF se generará sin QR)
        qr_image = None

    # Crear PDF en memoria con tamaño de ticket térmico (80mm x altura variable)
    # 80mm = 226.77 puntos (aproximadamente 3 pulgadas)
    buffer = io.BytesIO()
    ticket_width = 226.77  # 80mm en puntos
    ticket_height = 400  # Altura reducida para ticket más compacto
    pdf = pdf_canvas.Canvas(buffer, pagesize=(ticket_width, ticket_height))

    # Posición Y inicial (más arriba)
    y_position = ticket_height - 15

    # Título principal (más pequeño)
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawCentredString(ticket_width / 2, y_position, "Bienvenidos a")
    y_position -= 12
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawCentredString(ticket_width / 2, y_position, "Empresa Demo")
    y_position -= 12

    # Dirección (más pequeña)
    pdf.setFont("Helvetica", 7)
    pdf.drawCentredString(ticket_width / 2, y_position, "Calle 123")
    y_position -= 15

    # Mensaje de tolerancia (texto largo, dividido en líneas, más pequeño)
    pdf.setFont("Helvetica", 6)
    line1 = "ABONE SU TICKET ANTES DE RETIRAR"
    line2 = "EL VEHICULO, TOLERANCIA PARA"
    line3 = "SALIR LUEGO DE ABONAR 15 MINUTOS"
    pdf.drawCentredString(ticket_width / 2, y_position, line1)
    y_position -= 8
    pdf.drawCentredString(ticket_width / 2, y_position, line2)
    y_position -= 8
    pdf.drawCentredString(ticket_width / 2, y_position, line3)
    y_position -= 15

    # Fecha y hora (más compacta)
    pdf.setFont("Helvetica-Bold", 8)
    fecha_hora = localtime(ticket.entry_time).strftime('%d-%m-%Y %H:%M:%S')
    pdf.drawCentredString(ticket_width / 2, y_position, fecha_hora)
    y_position -= 12

    # Número de ticket (más compacto)
    pdf.setFont("Helvetica-Bold", 8)
    pdf.drawCentredString(ticket_width / 2, y_position, f"N° {ticket.ticket_number}")
    y_position -= 12

    # Patente (destacada pero no tan grande)
    pdf.setFont("Helvetica-Bold", 9)
    pdf.drawCentredString(ticket_width / 2, y_position, ticket.license_plate)
    y_position -= 12

    # Categoría (más pequeña)
    pdf.setFont("Helvetica", 7)
    pdf.drawCentredString(ticket_width / 2, y_position, ticket.vehicle_type.label if ticket.vehicle_type else "N/A")
    y_position -= 15

    # Mensaje legal (texto largo, dividido en líneas, más compacto)
    pdf.setFont("Helvetica", 5)
    legal1 = "La empresa no se responsabiliza por robo"
    legal2 = "o daño de los vehículos estacionados en"
    legal3 = "la playa así tampoco de los objetos"
    legal4 = "dejados en los mismos"
    pdf.drawCentredString(ticket_width / 2, y_position, legal1)
    y_position -= 7
    pdf.drawCentredString(ticket_width / 2, y_position, legal2)
    y_position -= 7
    pdf.drawCentredString(ticket_width / 2, y_position, legal3)
    y_position -= 7
    pdf.drawCentredString(ticket_width / 2, y_position, legal4)
    y_position -= 15

    # QR centrado - solo si se generó correctamente
    if qr_image:
        qr_x = (ticket_width - qr_size) / 2
        pdf.drawImage(qr_image, qr_x, y_position - qr_size, width=qr_size, height=qr_size)
        y_position -= qr_size + 8
    else:
        # Si no hay QR, mostrar mensaje alternativo
        pdf.setFont("Helvetica", 7)
        pdf.drawCentredString(ticket_width / 2, y_position, "Código QR no disponible")
        y_position -= 15

    # URL al final (más pequeña)
    pdf.setFont("Helvetica", 7)
    pdf.drawCentredString(ticket_width / 2, y_position, "www.rottec.ar")

    pdf.showPage()
    pdf.save()

    buffer.seek(0)
    return buffer


def _serialize_ticket(t: Ticket):
    # Calcular tiempo de estadía en minutos
    if t.entry_time:
        end_time = t.exit_time if t.exit_time else now()
        time_spent = end_time - t.entry_time
        time_spent_minutes = int(time_spent.total_seconds() / 60)
    else:
        time_spent_minutes = None

    # Verificar si es cliente frecuente
    is_frequent_client = False
    frequent_client_status = None
    if t.license_plate:
        client = FrequentClient.objects.filter(license_plate=t.license_plate).first()
        if client:
            is_frequent_client = True
            frequent_client_status = 'active' if client.is_active_subscription() else 'inactive'

    return {
        "id": t.id,
        "ticket_number": t.ticket_number,
        "license_plate": t.license_plate,
        "vehicle_type": getattr(t.vehicle_type, "label", None),
        "vehicle_type_id": getattr(t.vehicle_type, "id", None),
        "entry_time": t.entry_time.isoformat() if t.entry_time else None,
        "exit_time": t.exit_time.isoformat() if t.exit_time else None,
        "status": t.status,
        "total_amount": float(t.total_amount) if t.total_amount is not None else None,
        "time_spent_minutes": time_spent_minutes,
        "is_frequent_client": is_frequent_client,
        "frequent_client_status": frequent_client_status,
        "entry_image_url": t.entry_image.url if t.entry_image else None,
        "entry_image_category_url": t.entry_image_category.url if t.entry_image_category else None,
        "sort_date": (
            (t.entry_time if t.status == "OPEN" else t.exit_time).isoformat()
            if (t.entry_time or t.exit_time) else None
        ),
    }


# =========================
# Tickets (Views)
# =========================
class TicketIndexView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    template_name = "ticket/ticket/index.html"
    login_url = "login"
    parent_breadcrumb = IndexView
    crumbs = [
        ("Tickets", None),   # si quisieras que "Tickets" linkee a sí mismo, poné reverse("ticket.index")
    ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Verificar si el usuario pertenece al grupo Cajero
        context['is_cashier'] = self.request.user.groups.filter(name='Cajero').exists()
        return context

class TicketCreateView(BaseBreadcrumbMixin, LoginRequiredMixin, View):
    template_name = "ticket/ticket/create.html"
    login_url = "login"
    parent_breadcrumb = TicketIndexView

    crumbs = [
        ("Tickets", reverse_lazy("ticket.view_all")),  # link clickeable
        ("Nuevo", None)                               # miga activa
    ]

    def get(self, request, *args, **kwargs):
        # Verificar si el usuario tiene un turno abierto
        from apps.cashier.models import Shift
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        context = {
            "vehicle_types": VehicleType.objects.all(),
            "has_open_shift": current_shift is not None,
            "current_shift": current_shift
        }
        return render(request, self.template_name, context)

    def post(self, request, *args, **kwargs):
        ticket = None  # Para rastrear si se creó el ticket

        try:
            # Validar que el usuario tenga un turno abierto
            from apps.cashier.models import Shift
            current_shift = Shift.objects.filter(
                cashier=request.user,
                status='OPEN'
            ).first()

            if not current_shift:
                return JsonResponse(
                    {"error": "Debes tener un turno abierto para crear tickets."},
                    status=400
                )

            # Obtener datos del formulario
            license_plate = request.POST.get("license_plate", "").upper().strip()
            vehicle_type_id = request.POST.get("vehicle_type")

            # Solo el tipo de vehículo es requerido ahora
            if not vehicle_type_id:
                return JsonResponse({"error": "El tipo de vehículo es requerido"}, status=400)

            # Buscar tipo de vehículo
            vehicle_type_obj = get_object_or_404(VehicleType, id=vehicle_type_id)

            # Intentar recuperar frame capturado del cache de sesión
            from .ocr_redis_client import get_ocr_client
            ocr_client = get_ocr_client()
            session_key = request.session.session_key
            frame_data = None

            if session_key:
                try:
                    frame_data = ocr_client.get_frame_from_temp(session_key)
                except:
                    pass  # No romper si falla obtener el frame

            # ========================================
            # CREAR TICKET - PUNTO DE NO RETORNO
            # ========================================
            ticket = Ticket.objects.create(
                license_plate=license_plate if license_plate else None,
                vehicle_type=vehicle_type_obj,
                shift=current_shift,
                entry_time=now(),
                status="OPEN"
            )

            # Si no se proporcionó patente, generar un valor único por defecto
            if not license_plate:
                default_plate = f"SIN{ticket.id:06d}"
                ticket.license_plate = default_plate
                ticket.save(update_fields=['license_plate'])

            logger.info(f"Ticket {ticket.ticket_number} creado en BD")

        except Exception as e:
            # Solo llega aquí si falló ANTES de crear el ticket
            import traceback
            error_trace = traceback.format_exc()
            logger.error("ERROR CREANDO TICKET EN BD:")
            logger.error(error_trace)
            return JsonResponse({
                "success": False,
                "error": f"Error al crear el ticket: {str(e)}"
            }, status=500)

        # ========================================
        # A PARTIR DE ACÁ, EL TICKET YA EXISTE
        # NINGÚN ERROR DEBE ROMPER EL FLUJO
        # ========================================

        # Guardar imagen OCR (opcional, no rompe si falla)
        if frame_data:
            try:
                from django.core.files.base import ContentFile
                filename = f"entry_{ticket.id:06d}_{ticket.entry_time.strftime('%Y%m%d%H%M%S')}.jpg"
                ticket.entry_image.save(filename, ContentFile(frame_data['image_data']), save=True)
                ocr_client.clear_temp_frame(session_key)
                logger.info(f"Imagen OCR guardada para ticket {ticket.ticket_number}")
            except Exception as e:
                logger.warning(f"Error guardando imagen OCR: {e}")

        # Intentar impresión (opcional, no rompe si falla)
        print_result = None
        if getattr(settings, 'AUTO_PRINT_TICKETS', True):
            try:
                from .printer_redis_client import get_printer_client
                from .escpos_printer import generate_ticket_escpos_caja

                printer_client = get_printer_client()
                escpos_data = generate_ticket_escpos_caja(ticket)  # CAJA (TP57): QR raster + unidad de movimiento fija
                logger.info(f"Generando ticket ESC/POS para {ticket.ticket_number}")

                # Obtener station_id de la sesión, por defecto CAJA_01
                station_id = request.session.get('station_id', 'CAJA_01')

                print_result = printer_client.send_print_job(
                    escpos_data=escpos_data,
                    printer_name=None,
                    station_id=station_id,  # Por defecto CAJA_01 para vistas web
                    copies=1,
                    job_metadata={
                        'ticket_id': ticket.id,
                        'ticket_number': ticket.ticket_number,
                        'license_plate': ticket.license_plate,
                        'print_mode': 'escpos'
                    }
                )

                if print_result.get('success'):
                    logger.info(f"Ticket {ticket.ticket_number} enviado a impresión ESC/POS")
                else:
                    logger.warning(f"Impresión ESC/POS no exitosa: {print_result.get('message')}")

            except Exception as e:
                logger.error(f"Error en impresión: {e}", exc_info=True)
                print_result = {'success': False, 'message': str(e)}

        # Preparar respuesta SIEMPRE exitosa (el ticket ya está creado)
        from django.urls import reverse
        response_data = {
            "success": True,
            "message": "Ticket creado exitosamente",
            "ticket": {
                "id": ticket.id,
                "ticket_number": ticket.ticket_number,
                "license_plate": ticket.license_plate,
                "vehicle_type": ticket.vehicle_type.label,
                "entry_time": ticket.entry_time.isoformat(),
            }
        }

        # Solo incluir pdf_url si NO se imprimió exitosamente
        thermal_print_success = print_result and print_result.get('success', False)
        if not thermal_print_success:
            try:
                response_data["pdf_url"] = reverse("ticket.print", kwargs={"id": ticket.id})
            except:
                pass  # Si falla generar la URL, no romper

        # Agregar info de impresión si está disponible
        if print_result:
            response_data["print_job"] = {
                "sent": print_result.get('success', False),
                "job_id": print_result.get('job_id'),
                "message": print_result.get('message')
            }

        return JsonResponse(response_data, status=201)


class TicketPrintView(LoginRequiredMixin, View):
    """Vista para generar y descargar el PDF del ticket con QR."""
    login_url = "login"

    def get(self, request, id, *args, **kwargs):
        ticket = get_object_or_404(Ticket, id=id)

        # Generar PDF usando la función helper
        buffer = _generate_ticket_pdf(ticket)

        response = HttpResponse(buffer, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="ticket_{ticket.id}.pdf"'
        return response


class TicketConfigTestPrintView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Imprime un ticket de muestra usando la configuración actual del ticket
    (ParkingSettings). Único punto de prueba, accesible desde el panel
    /settings/ticket/. Si no hay tickets en la BD, usa una muestra sintética para
    poder validar el layout en una máquina recién instalada."""

    login_url = "login"
    permission_required = "settings.change_parkingsettings"
    raise_exception = True

    def post(self, request, *args, **kwargs):
        try:
            if not getattr(settings, 'AUTO_PRINT_TICKETS', True):
                return JsonResponse({"success": False, "error": "La impresión automática está deshabilitada."}, status=400)

            ticket = Ticket.objects.order_by('-id').first()
            if ticket is None:
                # BD sin tickets todavía: muestra sintética solo para previsualizar
                from types import SimpleNamespace
                ticket = SimpleNamespace(
                    id=0,
                    ticket_number='T0000000001',
                    license_plate='SIN PATENTE',
                    entry_time=now(),
                    vehicle_type=SimpleNamespace(label='AUTO'),
                )

            from .printer_redis_client import get_printer_client
            from .escpos_printer import generate_ticket_escpos_caja

            # use_barcode=None → respeta ParkingSettings.ticket_code_type
            # CAJA (TP57): QR raster + unidad de movimiento fija
            escpos_data = generate_ticket_escpos_caja(ticket)

            import json as _json
            try:
                _body = _json.loads(request.body or b'{}')
            except Exception:
                _body = {}
            station_id = _body.get('station_id') or request.session.get('station_id', 'CAJA_01')

            print_result = get_printer_client().send_print_job(
                escpos_data=escpos_data,
                printer_name=None,
                station_id=station_id,
                copies=1,
                job_metadata={
                    'ticket_id': getattr(ticket, 'id', 0),
                    'ticket_number': ticket.ticket_number,
                    'print_mode': 'config_test',
                    'is_test': True,
                },
            )

            if print_result and print_result.get('success'):
                return JsonResponse({
                    "success": True,
                    "message": "Ticket de prueba enviado a la impresora.",
                }, status=200)

            return JsonResponse({
                "success": False,
                "error": print_result.get('message') if print_result else "Error desconocido",
            }, status=500)

        except Exception as e:
            logger.error(f"Error en test print de configuración: {e}", exc_info=True)
            return JsonResponse({"success": False, "error": str(e)}, status=500)


class TicketFinishView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    template_name = "ticket/ticket/finish.html"
    login_url = "login"
    parent_breadcrumb = TicketIndexView
    crumbs = [("Tickets", reverse_lazy("ticket.view_all")), ("Cerrar Ticket", None)]

    def get(self, request, id, *args, **kwargs):
        if id == 0:
            return render(request, self.template_name, {"no_ticket": True})

        ticket = get_object_or_404(Ticket, id=id)

        # Obtener tarifa del tipo de vehículo
        tariff = Tariff.objects.filter(vehicle_type=ticket.vehicle_type).first()

        generic_vehicle_type = VehicleType.objects.filter(code__iexact="GENERICO").first()
        vehicle_types = VehicleType.objects.all()
        if generic_vehicle_type:
            vehicle_types = vehicle_types.exclude(id=generic_vehicle_type.id)

        tariffs = Tariff.objects.select_related("vehicle_type").all()
        tariff_map = {}
        for tariff_item in tariffs:
            tariff_map[str(tariff_item.vehicle_type_id)] = {
                "firstHourRate": float(tariff_item.first_hour_rate),
                "fraction5minRate": float(tariff_item.fraction_5min_rate),
                "dailyRate": float(tariff_item.daily_rate),
                "halfDayEnabled": tariff_item.half_day_enabled,
                "halfDayRate": float(tariff_item.half_day_rate) if tariff_item.half_day_rate is not None else None,
                "halfDayFromMinutes": tariff_item.half_day_from_minutes,
                "fullDayFromMinutes": tariff_item.full_day_from_minutes,
            }

        is_generic_vehicle = bool(generic_vehicle_type and ticket.vehicle_type_id == generic_vehicle_type.id)

        # Descuento pre-marcado (ej. convenio): la pantalla lo trae elegido y el cajero
        # lo puede cambiar o quitar. Lo que se cobra es lo que manda al cerrar.
        from .helpers.pricing import descuento_vigente
        premarked = descuento_vigente(ticket) if ticket.status == "OPEN" else None
        premarked_adjustment = None
        if premarked:
            premarked_adjustment = {
                "id": premarked.id,
                "label": premarked.label,
                "kind": premarked.kind,
                "percent": str(premarked.percent) if premarked.percent is not None else None,
                "amount": str(premarked.amount) if premarked.amount is not None else None,
            }

        context = {
            "ticket": ticket,
            "no_ticket": False,
            "tariff": {
                "first_hour_rate": float(tariff.first_hour_rate) if tariff else 0,
                "fraction_5min_rate": float(tariff.fraction_5min_rate) if tariff else 0,
                "daily_rate": float(tariff.daily_rate) if tariff else 0,
                "half_day_enabled": tariff.half_day_enabled if tariff else False,
                "half_day_rate": (float(tariff.half_day_rate) if tariff and tariff.half_day_rate is not None else None),
                "half_day_from_minutes": tariff.half_day_from_minutes if tariff else None,
                "full_day_from_minutes": tariff.full_day_from_minutes if tariff else None,
            },
            "vehicle_types": vehicle_types,
            "tariff_map_json": json.dumps(tariff_map),
            "tariff_grace_minutes": getattr(settings, 'TARIFF_GRACE_MINUTES', 5),
            "tariff_grace_inclusive": getattr(settings, 'TARIFF_GRACE_INCLUSIVE', False),
            "is_generic_vehicle": is_generic_vehicle,
            "generic_vehicle_type_id": generic_vehicle_type.id if generic_vehicle_type else None,
            "return_url": request.GET.get('return', ''),
            "premarked_adjustment": premarked_adjustment,
        }
        return render(request, self.template_name, context)


class TicketEditView(LoginRequiredMixin, TemplateView):
    template_name = "ticket/ticket/edit.html"
    login_url = "login"

    def get(self, request, id, *args, **kwargs):
        ticket = get_object_or_404(Ticket, id=id)
        vehicle_types = VehicleType.objects.all()
        return render(request, self.template_name, {
            "ticket": ticket,
            "vehicle_types": vehicle_types,
            "return_url": request.GET.get('return', ''),
        })


class TicketView(LoginRequiredMixin, TemplateView):
    template_name = "ticket/ticket/view.html"
    login_url = "login"

    def get(self, request, id, *args, **kwargs):
        ticket = get_object_or_404(Ticket, id=id)
        from apps.settings.models import user_hides_gratification
        # Las fotos del ticket, todas del mismo tamaño y en el mismo orden en que pasó el auto.
        fotos = [
            (titulo, imagen.url, alt)
            for titulo, imagen, alt in (
                ("Imagen OCR", ticket.entry_image, "Vehículo al ingresar"),
                ("Imagen Categoría", ticket.entry_image_category, "Categoría del vehículo"),
                ("Imagen de salida", ticket.gate_exit_image, "Vehículo al salir"),
            )
            if imagen
        ]
        return render(request, self.template_name, {
            "ticket": ticket,
            "fotos": fotos,
            "return_url": request.GET.get('return', ''),
            "hide_payment_method": (
                ticket.payment_method == 'GRATIFICATION' and user_hides_gratification(request.user)
            ),
            "reentry_valid": ticket.reentry_is_valid(),
        })


class TicketCloseView(LoginRequiredMixin, View):
    login_url = "login"

    def post(self, request, id, *args, **kwargs):
        ticket = get_object_or_404(Ticket, id=id)
        # (Tu FBV original devolvía un objeto no serializable)
        return JsonResponse({"ticket": _serialize_ticket(ticket)})


class SearchTicketByPlateView(LoginRequiredMixin, View):
    """API para buscar tickets por patente o número de ticket."""
    login_url = "login"

    def get(self, request, *args, **kwargs):
        search_value = request.GET.get('license_plate', '').strip().upper()

        if not search_value:
            return JsonResponse({
                "success": False,
                "error": "La patente o número de ticket es requerido"
            }, status=400)

        ticket = None
        searched_by_id = False  # True si se buscó por QR o número

        # Primero intentar buscar por número de ticket (formato completo QR: T2606050042)
        if search_value.startswith('T'):
            # ticket_number es campo persistido e indexado → búsqueda directa,
            # sin estado (sirve para tickets OPEN y CLOSED).
            searched_by_id = True
            ticket = Ticket.objects.filter(ticket_number=search_value).first()
        # O si es solo numérico (entrada manual por ID)
        elif search_value.isdigit():
            try:
                ticket_id = int(search_value)
                searched_by_id = True
                # Buscar por ID sin filtrar por estado
                ticket = Ticket.objects.filter(id=ticket_id).first()
            except ValueError:
                pass

        # Si no se encontró por número, buscar por patente (solo tickets OPEN)
        if not ticket and not searched_by_id:
            ticket = Ticket.objects.filter(
                license_plate=search_value,
                status='OPEN'
            ).order_by('-entry_time').first()

        if ticket:
            # Calcular monto:
            # 1) Si el ticket tiene total_amount guardado, usarlo directamente
            # 2) Si está cerrado y tiene exit_time, calcular con ese tiempo (monto real cobrado)
            # 3) Si está abierto, calcular con now() (estimado actual), con el
            #    descuento pre-marcado si tiene uno vigente.
            premarked = None
            if ticket.total_amount is not None:
                amount = float(ticket.total_amount)
            else:
                try:
                    checkout = ticket.exit_time if ticket.exit_time else None
                    if ticket.status == 'OPEN':
                        from .helpers.pricing import descuento_vigente, precio_con_descuento
                        premarked = descuento_vigente(ticket)
                        amount = float(precio_con_descuento(ticket, premarked, checkout) or 0)
                    else:
                        amount = float(ticket.calculate_total(checkout_time=checkout) or 0)
                except Exception:
                    amount = None  # None = no se pudo calcular

            # Ticket encontrado
            return JsonResponse({
                "success": True,
                "found": True,
                "ticket": {
                    "id": ticket.id,
                    "ticket_number": ticket.ticket_number,
                    "license_plate": ticket.license_plate,
                    "vehicle_type": ticket.vehicle_type.label,
                    "entry_time": ticket.entry_time.isoformat(),
                    "status": ticket.status,
                    "total_amount": amount,   # float, 0, o null si no se pudo calcular
                    "payment_method": ticket.payment_method or "",
                    "premarked_discount": premarked.label if premarked else None,
                }
            })
        else:
            # No se encontró ticket
            return JsonResponse({
                "success": True,
                "found": False,
                "search_value": search_value,
                "message": "No se encontró un ticket con ese número o patente"
            })


class DataTablesTicketListView(LoginRequiredMixin, View):
    login_url = "login"

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "")
        order_col_index = request.GET.get("order[0][column]", 0)
        order_col = request.GET.get(f"columns[{order_col_index}][data]", "id")
        order_dir = request.GET.get("order[0][dir]", "asc")

        # Mapear columnas del frontend a campos ordenables del backend
        column_mapping = {
            'ticket_number': 'id',  # ordenar por id = orden cronológico de creación
            'license_plate': 'license_plate',
            'vehicle_type': 'vehicle_type__label',
            'entry_time': 'entry_time',
            'status': 'status',
            'time_spent_minutes': 'entry_time',  # Ordenar por tiempo de entrada como aproximación
            'id': 'id',
            'sort_date': 'sort_date'
        }

        # Convertir el nombre de columna usando el mapeo
        order_col = column_mapping.get(order_col, 'id')

        if order_dir == "desc":
            order_col = f"-{order_col}"

        # Filtrar: tickets abiertos + cerrados en las últimas 24 horas
        from datetime import timedelta
        last_24h = now() - timedelta(hours=24)

        base_filter = Q(status="OPEN") | Q(exit_time__gte=last_24h)

        queryset = Ticket.objects.filter(base_filter).select_related('vehicle_type').annotate(
            is_open=Case(
                When(status='OPEN', then=Value(1)),
                default=Value(0),
                output_field=IntegerField()
            ),
            sort_date=Case(
                When(status='OPEN', then=F('entry_time')),
                default=F('exit_time'),
                output_field=DateTimeField()
            ),
        )

        if search_value:
            queryset = queryset.filter(
                Q(license_plate__icontains=search_value) |
                Q(vehicle_type__label__icontains=search_value) |
                Q(status__icontains=search_value)
            )

        filtered_records = queryset.count()

        # Aplicar ordenamiento: primero por columna seleccionada, luego por defecto
        # Remover el signo "-" para comparar
        order_col_clean = order_col.lstrip('-')

        # Si ordena por sort_date, usar solo ese campo, sino combinar con orden por defecto
        if order_col_clean == 'sort_date':
            queryset = queryset.order_by(order_col)
        else:
            queryset = queryset.order_by(order_col, "-is_open", "-sort_date")

        queryset = queryset[start:start + length]

        tickets_list = list(queryset)

        data = []
        for t in tickets_list:
            # Calcular tiempo de estadía
            if t.entry_time:
                end_time = t.exit_time if t.exit_time else now()
                time_spent_minutes = int((end_time - t.entry_time).total_seconds() / 60)
            else:
                time_spent_minutes = None

            data.append({
                "id": t.id,
                "ticket_number": t.ticket_number,
                "license_plate": t.license_plate,
                "vehicle_type": t.vehicle_type.label if t.vehicle_type else None,
                "vehicle_type_id": t.vehicle_type_id,
                "entry_time": t.entry_time.isoformat() if t.entry_time else None,
                "exit_time": t.exit_time.isoformat() if t.exit_time else None,
                "status": t.status,
                "total_amount": float(t.total_amount) if t.total_amount is not None else None,
                "time_spent_minutes": time_spent_minutes,
                "entry_image_url": t.entry_image.url if t.entry_image else None,
                "entry_image_category_url": t.entry_image_category.url if t.entry_image_category else None,
                "sort_date": (
                    (t.entry_time if t.status == "OPEN" else t.exit_time).isoformat()
                    if (t.entry_time or t.exit_time) else None
                ),
            })

        return JsonResponse({
            "draw": draw,
            "recordsTotal": filtered_records,
            "recordsFiltered": filtered_records,
            "data": data
        })


class TicketTestView(TemplateView):
    template_name = "ticket/ticket/testTable.html"


# =========================
# Clients (Views)
# =========================
class ClientIndexView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    template_name = "ticket/client/index.html"
    login_url = "login"
    parent_breadcrumb = IndexView
    crumbs = [("Clientes Frecuentes", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['is_admin'] = self.request.user.is_superuser
        counts = {
            row['profile_type']: row['n']
            for row in FrequentClient.objects.values('profile_type').annotate(n=Count('id'))
        }
        all_panes = [
            {
                'profile': FrequentClient.PROFILE_FREQUENT,
                'title': 'Clientes frecuentes', 'label': 'Cliente frecuente', 'badge': 'info',
                'count': counts.get(FrequentClient.PROFILE_FREQUENT, 0),
            },
            {
                'profile': FrequentClient.PROFILE_OWNER,
                'title': 'Propietarios', 'label': 'Propietario', 'badge': 'primary',
                'count': counts.get(FrequentClient.PROFILE_OWNER, 0),
            },
            {
                'profile': FrequentClient.PROFILE_AUTHORIZED,
                'title': 'Autorizados', 'label': 'Autorizado', 'badge': 'warning',
                'count': counts.get(FrequentClient.PROFILE_AUTHORIZED, 0),
            },
        ]

        # El perfil viene fijado por la URL (una página por perfil). Se muestra
        # únicamente la tabla de ese perfil.
        profile = self.kwargs.get('profile', FrequentClient.PROFILE_FREQUENT)
        by_profile = {p['profile']: p for p in all_panes}
        pane = by_profile.get(profile, all_panes[0])

        context['panes'] = [pane]
        context['active_pane'] = pane
        return context


class GetClientsView(LoginRequiredMixin, View):
    login_url = "login"

    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get('draw', 1))
        start = int(request.GET.get('start', 0))
        length = int(request.GET.get('length', 20))
        search = request.GET.get('search', '')
        order_column = request.GET.get('order_column', 'subscription_start')
        order_dir = request.GET.get('order_dir', 'desc')

        ordering = f"-{order_column}" if order_dir == "desc" else order_column

        queryset = FrequentClient.objects.all()

        # Filtro por perfil (propietario / cliente frecuente / autorizado).
        # Cada tabla del front pide su propio perfil; sin el parámetro trae todos.
        profile_type = request.GET.get('profile_type')
        valid_profiles = {c[0] for c in FrequentClient.PROFILE_CHOICES}
        if profile_type in valid_profiles:
            queryset = queryset.filter(profile_type=profile_type)

        if search:
            queryset = queryset.filter(
                Q(full_name__icontains=search) |
                Q(license_plate__icontains=search) |
                Q(email__icontains=search) |
                Q(phone_number__icontains=search) |
                Q(cuit__icontains=search) |
                Q(razon_social__icontains=search)
            )

        base = FrequentClient.objects.all()
        if profile_type in valid_profiles:
            base = base.filter(profile_type=profile_type)
        total = base.count()
        total_filtered = queryset.count()

        queryset = queryset.select_related('vehicle_type', 'created_by').order_by(ordering)[start:start + length]

        clients_data = [
            {
                'id': client.id,
                'license_plate': client.license_plate,
                'full_name': client.full_name,
                'profile_type': client.profile_type,
                'profile_type_label': client.get_profile_type_display(),
                'email': client.email,
                'phone_number': client.phone_number,
                'cochera': client.cochera,
                'rfid_uid': client.rfid_uid,
                'subscription_start': localtime(client.subscription_start).strftime('%d/%m/%Y') if client.subscription_start else None,
                'subscription_end': localtime(client.subscription_end).strftime('%d/%m/%Y') if client.subscription_end else None,
                'vehicle_type': client.vehicle_type.code if client.vehicle_type else None,
                'vehicle_type_label': client.vehicle_type.label if client.vehicle_type else None,
                'is_active': client.is_active_subscription(),
                'monthly_amount': float(client.monthly_amount) if client.monthly_amount is not None else None,
                'cuit': client.cuit or '',
                'razon_social': client.razon_social or '',
                'alta_texto': client.alta_texto(),
                'autorizado_sin_fecha': client.autorizado_sin_fecha(),
                'autorizado_vencido': client.autorizado_vencido(),
            }
            for client in queryset
        ]

        return JsonResponse({
            'draw': draw,
            'total': total,
            'total_filtered': total_filtered,
            'clients': clients_data
        })


class ClientCreateView(LoginRequiredMixin, View):
    template_name = "ticket/client/create.html"
    login_url = "login"

    def get(self, request, *args, **kwargs):
        from apps.cashier.models import Shift

        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        selected_profile = request.GET.get("profile_type")
        valid_profiles = {c[0] for c in FrequentClient.PROFILE_CHOICES}
        if selected_profile not in valid_profiles:
            selected_profile = FrequentClient.PROFILE_FREQUENT

        context = {
            "vehicle_types": VehicleType.objects.all(),
            "has_open_shift": current_shift is not None,
            "profile_choices": FrequentClient.PROFILE_CHOICES,
            "selected_profile": selected_profile,
        }
        return render(request, self.template_name, context)

    def post(self, request, *args, **kwargs):
        from apps.cashier.models import Shift
        from datetime import datetime, time
        from django.utils.timezone import make_aware

        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        # Validar turno abierto
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return JsonResponse({
                "error": "Debes tener un turno abierto para registrar clientes."
            }, status=400)

        # Validaciones campos obligatorios
        required_fields = ["full_name", "license_plate", "vehicle_type"]
        for field in required_fields:
            if field not in data or not data[field]:
                return JsonResponse({"error": f"El campo '{field}' es obligatorio."}, status=400)

        # Normalizar patente para validación
        license_plate_normalized = data["license_plate"].strip().upper()
        if FrequentClient.objects.filter(license_plate=license_plate_normalized).exists():
            return JsonResponse({"error": "Ya existe un cliente con esa patente."}, status=400)

        # Validar vehicle_type (debe ser ID válido)
        try:
            vehicle_type_obj = VehicleType.objects.get(id=data["vehicle_type"])
        except VehicleType.DoesNotExist:
            return JsonResponse({"error": "Tipo de vehículo inválido."}, status=400)

        # Validar email (opcional)
        email = data.get("email", "")
        if email:
            try:
                validate_email(email)
            except ValidationError:
                return JsonResponse({"error": "Correo electrónico inválido."}, status=400)

        # Validar fecha de vencimiento (opcional)
        subscription_end_datetime = None
        subscription_end_raw = data.get("subscription_end", "")
        if subscription_end_raw:
            try:
                subscription_end = parse_date(subscription_end_raw)
                if not subscription_end:
                    raise ValueError()
                subscription_end_datetime = make_aware(datetime.combine(subscription_end, time(23, 59, 59)))
            except Exception:
                return JsonResponse({"error": "Fecha inválida."}, status=400)

        # Validar monto (opcional)
        amount = None
        amount_raw = data.get("amount", "")
        if amount_raw:
            try:
                amount = Decimal(str(amount_raw))
                if amount < 0:
                    raise ValueError()
                if amount == 0:
                    amount = None
            except (ValueError, Decimal.InvalidOperation):
                return JsonResponse({"error": "El monto ingresado no es válido."}, status=400)

        # Cochera (opcional, entero positivo)
        cochera = data.get("cochera") or None
        if cochera is not None:
            try:
                cochera = int(cochera)
                if cochera <= 0:
                    raise ValueError()
            except (ValueError, TypeError):
                return JsonResponse({"error": "El número de cochera debe ser un entero positivo."}, status=400)

        # RFID UID (opcional, único)
        rfid_uid = data.get("rfid_uid", "").strip().upper() or None
        if rfid_uid and FrequentClient.objects.filter(rfid_uid=rfid_uid).exists():
            return JsonResponse({"error": "Ya existe un cliente con esa tarjeta RFID."}, status=400)

        # Datos fiscales — opcionales
        cuit = data.get("cuit", "").strip() or None
        razon_social = data.get("razon_social", "").strip() or None

        # Perfil (propietario / cliente frecuente / autorizado)
        valid_profiles = {c[0] for c in FrequentClient.PROFILE_CHOICES}
        profile_type = data.get("profile_type")
        if profile_type not in valid_profiles:
            profile_type = FrequentClient.PROFILE_FREQUENT

        # El autorizado necesita fecha límite (#7)
        from apps.ticket.helpers.autorizados import error_fecha_limite
        error = error_fecha_limite(profile_type, subscription_end_datetime)
        if error:
            return JsonResponse({"error": error}, status=400)

        # Crear cliente
        try:
            client = FrequentClient.objects.create(
                full_name=data["full_name"],
                license_plate=license_plate_normalized,
                email=email,
                phone_number=data.get("phone_number", "").strip() or None,
                vehicle_type=vehicle_type_obj,
                subscription_end=subscription_end_datetime,
                cochera=cochera,
                rfid_uid=rfid_uid,
                monthly_amount=amount,
                cuit=cuit,
                razon_social=razon_social,
                profile_type=profile_type,
                created_by=request.user,
            )
        except IntegrityError:
            return JsonResponse({"error": "Ya existe un cliente con esa patente o tarjeta RFID."}, status=400)

        from apps.audit.models import AuditLog
        AuditLog.log_change(
            client, request.user, 'CREATE',
            changes={
                'profile_type': {'old': None, 'new': client.profile_type},
                'license_plate': {'old': None, 'new': client.license_plate},
                'subscription_end': {
                    'old': None,
                    'new': localtime(client.subscription_end).strftime('%d/%m/%Y') if client.subscription_end else None,
                },
            },
            reason='Alta de cliente',
            request=request,
        )

        # El alta de un cliente frecuente NO genera movimiento de caja: dar de
        # alta no representa un ingreso real de dinero. El importe cargado se
        # guarda solo como cuota mensual de referencia (monthly_amount). El cobro
        # real ingresa a caja recién en la renovación del abono.

        return JsonResponse({
            "message": "Cliente creado exitosamente.",
            "client_id": client.id,
        }, status=201)


class ClientEditView(LoginRequiredMixin, View):
    template_name = "ticket/client/edit.html"
    login_url = "login"

    def get(self, request, id, *args, **kwargs):
        from apps.cashier.models import Shift

        client = get_object_or_404(FrequentClient, id=id)
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        return render(request, self.template_name, {
            "client": client,
            "vehicle_types": VehicleType.objects.all(),
            "has_open_shift": current_shift is not None,
            "profile_choices": FrequentClient.PROFILE_CHOICES,
        })

    def post(self, request, id, *args, **kwargs):
        from datetime import datetime, time
        from django.utils.timezone import make_aware

        client = get_object_or_404(FrequentClient, id=id)

        # Campos obligatorios
        full_name = request.POST.get("full_name", "").strip()
        license_plate = request.POST.get("license_plate", "").strip().upper()
        phone_number = request.POST.get("phone_number", "").strip()
        vehicle_type_id = request.POST.get("vehicle_type", "").strip()

        if not full_name:
            return JsonResponse({"error": "El nombre completo es obligatorio."}, status=400)

        if not license_plate:
            return JsonResponse({"error": "La patente es obligatoria."}, status=400)

        if not vehicle_type_id:
            return JsonResponse({"error": "El tipo de vehículo es obligatorio."}, status=400)

        # Validar vehicle_type
        try:
            vehicle_type_obj = VehicleType.objects.get(id=vehicle_type_id)
        except VehicleType.DoesNotExist:
            return JsonResponse({"error": "Tipo de vehículo inválido."}, status=400)

        # Validar que la patente no esté en uso por otro cliente
        if FrequentClient.objects.filter(license_plate=license_plate).exclude(id=id).exists():
            return JsonResponse({"error": "Ya existe otro cliente con esa patente."}, status=400)

        # Email — opcional, validar si se proporciona
        email = request.POST.get("email", "").strip() or None
        if email:
            try:
                validate_email(email)
            except ValidationError:
                return JsonResponse({"error": "Correo electrónico inválido."}, status=400)

        # Fecha de vencimiento — opcional
        subscription_end_datetime = None
        subscription_end_raw = request.POST.get("subscription_end", "").strip()
        if subscription_end_raw:
            try:
                subscription_end = parse_date(subscription_end_raw)
                if not subscription_end:
                    raise ValueError()
                subscription_end_datetime = make_aware(datetime.combine(subscription_end, time(23, 59, 59)))
            except Exception:
                return JsonResponse({"error": "Fecha de vencimiento inválida."}, status=400)

        # Cochera — opcional, entero positivo
        cochera_raw = request.POST.get("cochera", "").strip()
        if cochera_raw:
            try:
                cochera = int(cochera_raw)
                if cochera <= 0:
                    raise ValueError()
            except (ValueError, TypeError):
                return JsonResponse({"error": "El número de cochera debe ser un entero positivo."}, status=400)
        else:
            cochera = None

        # RFID UID — opcional, único entre otros clientes
        rfid_uid = request.POST.get("rfid_uid", "").strip().upper() or None
        if rfid_uid and FrequentClient.objects.filter(rfid_uid=rfid_uid).exclude(id=id).exists():
            return JsonResponse({"error": "Ya existe otro cliente con esa tarjeta RFID."}, status=400)

        # is_active — checkbox/select
        is_active = request.POST.get("is_active") == "1"

        # Datos fiscales — opcionales
        cuit = request.POST.get("cuit", "").strip() or None
        razon_social = request.POST.get("razon_social", "").strip() or None

        # Perfil — propietario / cliente frecuente / autorizado
        valid_profiles = {c[0] for c in FrequentClient.PROFILE_CHOICES}
        profile_type = request.POST.get("profile_type")
        if profile_type not in valid_profiles:
            profile_type = client.profile_type

        # El autorizado necesita fecha límite (#7)
        from apps.ticket.helpers.autorizados import error_fecha_limite
        error = error_fecha_limite(profile_type, subscription_end_datetime)
        if error:
            return JsonResponse({"error": error}, status=400)

        # Valores previos de lo que decide la barrera, para la auditoría
        def _fecha(valor):
            return localtime(valor).strftime('%d/%m/%Y') if valor else None
        antes = {
            'profile_type': client.profile_type,
            'is_active': client.is_active,
            'subscription_end': _fecha(client.subscription_end),
        }

        # Actualizar todos los campos
        client.full_name = full_name
        client.license_plate = license_plate
        client.phone_number = phone_number or None
        client.email = email
        client.vehicle_type = vehicle_type_obj
        client.subscription_end = subscription_end_datetime
        client.cochera = cochera
        client.rfid_uid = rfid_uid
        client.is_active = is_active
        client.cuit = cuit
        client.razon_social = razon_social
        client.profile_type = profile_type
        client.save()

        despues = {
            'profile_type': client.profile_type,
            'is_active': client.is_active,
            'subscription_end': _fecha(client.subscription_end),
        }
        cambios = {k: {'old': antes[k], 'new': despues[k]} for k in antes if antes[k] != despues[k]}
        if cambios:
            from apps.audit.models import AuditLog
            AuditLog.log_change(client, request.user, 'UPDATE', changes=cambios,
                                reason='Edición de cliente', request=request)

        from apps.cashier.models import Shift
        current_shift = Shift.objects.filter(cashier=request.user, status='OPEN').first()
        return render(request, self.template_name, {
            "client": client,
            "vehicle_types": VehicleType.objects.all(),
            "has_open_shift": current_shift is not None,
            "profile_choices": FrequentClient.PROFILE_CHOICES,
            "success": True,
        })


class RenewClientSubscriptionView(LoginRequiredMixin, View):
    """API para renovar suscripción de cliente frecuente"""
    login_url = "login"

    def post(self, request, id, *args, **kwargs):
        from apps.cashier.models import Shift, CashMovement
        from datetime import datetime, time
        from django.utils.timezone import make_aware
        from apps.settings.models import user_hides_gratification

        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        # Validar turno abierto
        current_shift = Shift.objects.filter(
            cashier=request.user,
            status='OPEN'
        ).first()

        if not current_shift:
            return JsonResponse({
                "error": "Debes tener un turno abierto para renovar suscripciones."
            }, status=400)

        # Obtener cliente
        client = get_object_or_404(FrequentClient, id=id)

        # Validar método de pago primero: determina si "amount" es obligatorio
        # (Gratificación es siempre $0, no tiene sentido pedirlo).
        valid_methods = [choice[0] for choice in Ticket.PAYMENT_METHOD_CHOICES]
        payment_method = data.get("payment_method")
        if payment_method not in valid_methods:
            return JsonResponse({
                "error": "Método de pago inválido."
            }, status=400)

        is_gratification = payment_method == "GRATIFICATION"
        is_cortesia = payment_method == "CORTESIA"

        # "Gratificación" no está disponible para usuarios que la tienen oculta
        # (defensa server-side; el selector ya no la ofrece en ese caso, pero
        # esto cubre un POST forzado directo a la API).
        if is_gratification and user_hides_gratification(request.user):
            return JsonResponse({"error": "Método de pago no disponible."}, status=403)

        # Facturación obligatoria salvo gratificación/cortesía (mismo criterio que
        # el panel): si se emite comprobante, la FACTURA sin ticket es el registro
        # del cobro y NO se crea CashMovement. Gratificación (cobra sin comprobante)
        # y Cortesía (gratis) nunca facturan.
        emitir_comprobante = bool(data.get("emitir_comprobante", False))
        if is_gratification or is_cortesia:
            emitir_comprobante = False

        # Validaciones. "amount" no aplica con Cortesía: es siempre $0. El resto
        # (incluida Gratificación, que ahora cobra sin comprobante) exige monto.
        required_fields = ["subscription_end"] if is_cortesia else ["subscription_end", "amount"]
        for field in required_fields:
            if field not in data or not data[field]:
                return JsonResponse({
                    "error": f"El campo '{field}' es obligatorio."
                }, status=400)

        # Validar fecha
        try:
            new_end_date = parse_date(data["subscription_end"])
            if not new_end_date:
                raise ValueError()

            new_end_datetime = make_aware(datetime.combine(new_end_date, time(23, 59, 59)))

            if new_end_datetime <= now():
                return JsonResponse({
                    "error": "La fecha de vencimiento debe ser futura."
                }, status=400)
        except Exception:
            return JsonResponse({"error": "Fecha inválida."}, status=400)

        # Validar monto: Cortesía es gratis ($0). El resto (incluida Gratificación,
        # que cobra sin comprobante) exige un monto mayor a 0.
        if is_cortesia:
            amount = Decimal('0.00')
        else:
            try:
                amount = Decimal(str(data["amount"]))
                if amount <= 0:
                    raise ValueError()
            except (ValueError, Decimal.InvalidOperation):
                return JsonResponse({
                    "error": "El monto debe ser un número mayor a 0."
                }, status=400)

        # Actualizar suscripción. La cuota de referencia (monthly_amount) NO se
        # pisa con Cortesía (es gratis, no cambia la cuota habitual); con el resto
        # (incluida Gratificación, que cobra) sí se actualiza al monto cobrado.
        client.subscription_end = new_end_datetime
        client.is_active = True
        if not is_cortesia:
            client.monthly_amount = amount
        client.save()

        # Registrar el cobro. Exclusión mutua (evita doble conteo):
        #   - CON comprobante → la FACTURA sin ticket es el registro del cobro; NO
        #     se crea CashMovement.
        #   - Gratificación → cobra el monto SIN comprobante (método GRATIFICATION):
        #     suma al recaudado bajo "Gratificación" (oculto para usuarios fiscales).
        #   - Cortesía → gratis ($0, método CORTESIA): trazabilidad, no suma.
        #   - SIN comprobante (fallback) → CashMovement por el monto.
        movement = None
        if not emitir_comprobante:
            if is_gratification:
                label, sufijo = 'Gratificación', ' (Gratificación)'
            elif is_cortesia:
                label, sufijo = 'Cortesía', ' (Cortesía)'
            else:
                label, sufijo = dict(Ticket.PAYMENT_METHOD_CHOICES).get(payment_method), ''
            description = f"Renovación suscripción{sufijo} - {client.full_name} ({client.license_plate})"
            notes = f"Vigencia hasta: {new_end_date.strftime('%d/%m/%Y')} | Método: {label}"
            movement = CashMovement.objects.create(
                shift=current_shift,
                movement_type='INCOME',
                payment_method=payment_method,
                amount=amount,
                description=description,
                notes=notes,
                created_by=request.user
            )

        response = {
            "message": "Suscripción renovada exitosamente.",
            "client": {
                "id": client.id,
                "subscription_end": client.subscription_end.strftime('%d/%m/%Y'),
                "is_active": client.is_active
            },
        }
        if movement:
            response["movement"] = {
                "id": movement.id,
                "type": movement.get_movement_type_display(),
                "amount": float(movement.amount)
            }
        return JsonResponse(response, status=200)


class QuickRenewClientView(LoginRequiredMixin, View):
    """Renovación rápida de suscripción – se cobra UN mes concreto (el que elige el cajero).

    Recibe el mes/año a abonar (no un offset). Cobra siempre 1 mes: fija el
    vencimiento a ese mes y cobra `monthly_amount`. No arrastra meses atrasados;
    si hay un mes atrasado, se cobra por separado eligiéndolo explícitamente.
    """
    login_url = "login"

    MONTHS_ES = ['Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
                 'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']

    def post(self, request, id, *args, **kwargs):
        from datetime import date, datetime, time as dt_time
        from django.utils.timezone import make_aware
        from apps.settings.models import user_hides_gratification

        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        # Mes concreto que se cobra (1-12) + año. El cajero elige el mes, no una
        # cantidad: siempre se cobra ese único mes.
        month = data.get("month")
        year = data.get("year")
        if not isinstance(month, int) or month < 1 or month > 12:
            return JsonResponse({"error": "El campo 'month' debe ser un número entre 1 y 12."}, status=400)
        if not isinstance(year, int) or year < 2000 or year > 2100:
            return JsonResponse({"error": "El campo 'year' es inválido."}, status=400)

        # Cobro proporcional (opcional): monto a cobrar en vez del mensual completo,
        # calculado en el front sobre los días declarados. proportional_days es solo
        # informativo (para la nota del arqueo).
        amount_override = data.get("amount_override")
        proportional_days = data.get("proportional_days")
        if amount_override is not None:
            try:
                amount_override = Decimal(str(amount_override))
            except (Decimal.InvalidOperation, TypeError, ValueError):
                return JsonResponse({"error": "El campo 'amount_override' es inválido."}, status=400)
            if amount_override < 0:
                return JsonResponse({"error": "El monto proporcional no puede ser negativo."}, status=400)

        client = get_object_or_404(FrequentClient, id=id)

        # Sin turno no hay dónde registrar el cobro: la renovación quedaría hecha y sin
        # ningún rastro en caja ni en reportes. Mismo criterio que la ficha del cliente.
        from apps.cashier.models import Shift, CashMovement
        current_shift = Shift.objects.filter(
            cashier=request.user, status='OPEN'
        ).first()
        if not current_shift:
            return JsonResponse({"error": "Debes tener un turno abierto para renovar abonos."}, status=400)

        # Resolver método de pago y comprobante ANTES de tocar la suscripción:
        # si el pedido se rechaza (ver check de abajo), no queremos dejar la
        # suscripción renovada sin que quede registrado el cobro/cortesía.
        emitir_comprobante = bool(data.get("emitir_comprobante", False))
        payment_method = data.get("payment_method") or "CASH"
        if payment_method not in dict(Ticket.PAYMENT_METHOD_CHOICES):
            payment_method = "CASH"

        is_gratification = payment_method == "GRATIFICATION"
        is_cortesia = payment_method == "CORTESIA"

        # "Gratificación" no está disponible para usuarios que la tienen oculta
        # (defensa server-side; el selector del panel ya no la ofrece, pero esto
        # cubre un POST forzado directo a la API).
        if is_gratification and user_hides_gratification(request.user):
            return JsonResponse({"error": "Método de pago no disponible."}, status=403)

        # Gratificación (cobro sin comprobante fiscal) y Cortesía (gratis, sin
        # cobro) nunca facturan: no se le pide CAE a AFIP.
        if is_gratification or is_cortesia:
            emitir_comprobante = False

        # El vencimiento pasa a ser el mes cobrado (día 10). No se acumulan meses:
        # se abona exactamente el mes elegido.
        new_end_dt = make_aware(datetime.combine(date(year, month, 10), dt_time(23, 59, 59)))
        month_label = f"{self.MONTHS_ES[month - 1]} {year}"

        client.subscription_end = new_end_dt
        client.is_active = True
        client.save()

        # Registrar el cobro de la renovación en el arqueo del cajero. Exclusión
        # mutua (evita doble conteo):
        #   - CON comprobante → la FACTURA sin ticket (la crea el flujo de
        #     facturación) es el registro del cobro; NO creamos CashMovement.
        #   - Gratificación → cobra monthly_amount (1 mes) SIN comprobante fiscal;
        #     se registra como CashMovement (método GRATIFICATION). Suma al
        #     recaudado bajo "Gratificación" (oculto para usuarios fiscales).
        #   - Cortesía → gratis ($0), sin comprobante: CashMovement en $0 (método
        #     CORTESIA) para trazabilidad; no suma al recaudado ni al efectivo esperado.
        #   - SIN comprobante (fallback) → CashMovement por monthly_amount (1 mes).
        if not emitir_comprobante:
            # Cortesía siempre $0. Para el resto: monto proporcional si se declaró,
            # o el mensual completo. (La gratificación cobra este monto sin comprobante.)
            if is_cortesia:
                amount = Decimal('0.00')
            elif amount_override is not None:
                amount = amount_override
            else:
                amount = client.monthly_amount or Decimal('0.00')
            if is_gratification:
                etiqueta, sufijo = 'Gratificación', ' (Gratificación)'
            elif is_cortesia:
                etiqueta, sufijo = 'Cortesía', ' (Cortesía)'
            else:
                etiqueta, sufijo = dict(Ticket.PAYMENT_METHOD_CHOICES).get(payment_method, payment_method), ''
            proporcional_nota = ''
            if amount_override is not None and not is_cortesia:
                proporcional_nota = f" | Proporcional: {proportional_days} día(s)" if proportional_days else " | Proporcional"
            CashMovement.objects.create(
                shift=current_shift,
                movement_type='INCOME',
                payment_method=payment_method,
                amount=amount,
                description=f"Renovación suscripción{sufijo} - {client.full_name} ({client.license_plate})",
                notes=(
                    f"Vigencia hasta: {new_end_dt.strftime('%d/%m/%Y')} | "
                    f"Método: {etiqueta} | Mes: {month_label}{proporcional_nota}"
                ),
                created_by=request.user,
            )

        return JsonResponse({
            "message": f"El cliente {client.full_name} se actualizó.",
            "client": {
                "id": client.id,
                "full_name": client.full_name,
                "subscription_end": localtime(client.subscription_end).strftime('%d/%m/%Y'),
                "is_active": client.is_active,
            },
            "is_gratification": is_gratification,
        }, status=200)


class UpdateClientAmountView(LoginRequiredMixin, View):
    """Actualiza solo el importe mensual del cliente frecuente."""
    login_url = "login"

    def post(self, request, id, *args, **kwargs):
        from decimal import Decimal, InvalidOperation

        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        try:
            amount = Decimal(str(data.get("amount", "")))
            if amount < 0:
                raise ValueError
        except (ValueError, TypeError, InvalidOperation):
            return JsonResponse({"error": "Importe inválido."}, status=400)

        client = get_object_or_404(FrequentClient, id=id)
        client.monthly_amount = amount
        client.save()

        return JsonResponse({
            "monthly_amount": float(client.monthly_amount),
        }, status=200)


class UpdateClientFiscalView(LoginRequiredMixin, View):
    """Actualiza CUIT y razón social del cliente frecuente (uso rápido desde billing)."""
    login_url = "login"

    def post(self, request, id, *args, **kwargs):
        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        cuit = data.get("cuit", "").strip()
        razon_social = data.get("razon_social", "").strip()

        if not cuit:
            return JsonResponse({"error": "El CUIT/CUIL es obligatorio."}, status=400)

        # Validar formato: solo dígitos, 10 u 11 caracteres
        cuit_digits = cuit.replace("-", "").replace(" ", "")
        if not cuit_digits.isdigit() or len(cuit_digits) not in (10, 11):
            return JsonResponse({"error": "CUIT/CUIL inválido. Debe tener 10 u 11 dígitos."}, status=400)

        client = get_object_or_404(FrequentClient, id=id)
        client.cuit = cuit_digits
        client.razon_social = razon_social or None
        client.save()

        return JsonResponse({
            "cuit": client.cuit,
            "razon_social": client.razon_social or "",
        }, status=200)


class ClientDeleteView(LoginRequiredMixin, PermissionRequiredMixin, View):
    login_url = "login"
    permission_required = 'ticket.delete_frequentclient'
    raise_exception = True

    def delete(self, request, id, *args, **kwargs):
        return self._delete_client(id)

    def post(self, request, id, *args, **kwargs):
        return self._delete_client(id)

    def _delete_client(self, id):
        try:
            client = get_object_or_404(FrequentClient, id=id)
            full_name = client.full_name
            license_plate = client.license_plate
            client.delete()

            return JsonResponse({
                "message": f"Cliente '{full_name}' ({license_plate}) eliminado correctamente.",
                "client_id": id
            }, status=200)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)


class ClientTestView(TemplateView):
    template_name = "ticket/client/testTable.html"


# =========================
# Tariffs (Views)
# =========================
def _parse_half_day_fields(data, daily_rate):
    """Valida y normaliza los campos de media estadía / estadía de una tarifa.

    Devuelve un dict listo para asignar al modelo Tariff. Lanza ValueError con un
    mensaje legible si algo es inválido. `daily_rate` (Decimal) es la estadía
    completa, se usa para chequear que la media estadía sea menor.
    """
    def _to_minutes(value, field_label):
        if value in (None, ""):
            return None
        try:
            minutes = int(value)
        except (ValueError, TypeError):
            raise ValueError(f"{field_label}: debe ser un número entero de minutos.")
        if minutes < 0:
            raise ValueError(f"{field_label}: no puede ser negativo.")
        return minutes

    # Cuando media estadía está activa, la estadía completa arranca automáticamente
    # a las 12h (regla de negocio; no configurable en ese caso).
    HALF_DAY_FULL_FROM = 720  # 12h

    half_day_enabled = bool(data.get("half_day_enabled", False))

    half_rate = None
    half_from = None

    if half_day_enabled:
        # Estadía completa fija a las 12h
        full_from = HALF_DAY_FULL_FROM

        raw_rate = data.get("half_day_rate")
        if raw_rate in (None, ""):
            raise ValueError("Con media estadía activa debe indicar el precio de media estadía.")
        try:
            half_rate = Decimal(str(raw_rate))
        except (ValueError, TypeError, Decimal.InvalidOperation):
            raise ValueError("El precio de media estadía debe ser un número válido.")
        if half_rate < 0:
            raise ValueError("El precio de media estadía debe ser un valor positivo.")
        if half_rate > daily_rate:
            raise ValueError("La media estadía no puede ser mayor que la estadía completa.")

        half_from = _to_minutes(data.get("half_day_from_minutes"), "Media estadía")
        if not half_from:
            raise ValueError("Con media estadía activa debe indicar desde qué momento se cobra.")
        if half_from >= full_from:
            raise ValueError("La media estadía debe arrancar antes de las 12h.")
    else:
        # Sin media estadía: la estadía completa arranca desde X (configurable)
        full_from = _to_minutes(data.get("full_day_from_minutes"), "Estadía completa")
        if full_from is None:
            full_from = HALF_DAY_FULL_FROM
        if full_from <= 0:
            raise ValueError("La estadía completa debe arrancar después de 0 minutos.")

        # Conservar los valores enviados (si los hay) aunque no se apliquen
        raw_rate = data.get("half_day_rate")
        if raw_rate not in (None, ""):
            try:
                half_rate = Decimal(str(raw_rate))
            except (ValueError, TypeError, Decimal.InvalidOperation):
                half_rate = None
        half_from = _to_minutes(data.get("half_day_from_minutes"), "Media estadía")

    return {
        "half_day_enabled": half_day_enabled,
        "half_day_rate": half_rate,
        "half_day_from_minutes": half_from,
        "full_day_from_minutes": full_from,
    }


class TariffIndexView(BaseBreadcrumbMixin, TemplateView):
    template_name = "ticket/tariff/index.html"
    parent_breadcrumb = IndexView
    crumbs = [("Tarifas", None)]


class DiscountIndexView(BaseBreadcrumbMixin, TemplateView):
    """Gestión (CRUD) de presets de descuento. La lógica corre contra la API
    DRF /api/ticket/discounts/ desde el JS de la página."""
    template_name = "ticket/discount/index.html"
    parent_breadcrumb = IndexView
    crumbs = [("Tarifas fijas / Descuentos", None)]


class TariffDocumentationView(TemplateView):
    """Vista de documentación del motor tarifario para usuarios finales"""
    template_name = "ticket/tariff/documentation.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Obtener todas las tarifas actuales para mostrar ejemplos reales
        from apps.ticket.models import Tariff, VehicleType
        from decimal import Decimal

        context['tariffs'] = Tariff.objects.select_related('vehicle_type').all().order_by('vehicle_type__label')

        # Obtener tarifas específicas para ejemplos
        try:
            auto_type = VehicleType.objects.get(code='AUTO')
            context['tariff_auto'] = Tariff.objects.get(vehicle_type=auto_type)
        except (VehicleType.DoesNotExist, Tariff.DoesNotExist):
            context['tariff_auto'] = None

        try:
            camioneta_type = VehicleType.objects.get(code='CAMIONETA')
            context['tariff_camioneta'] = Tariff.objects.get(vehicle_type=camioneta_type)
        except (VehicleType.DoesNotExist, Tariff.DoesNotExist):
            context['tariff_camioneta'] = None

        # Calcular ejemplos dinámicos si existe tarifa de auto
        if context['tariff_auto']:
            tariff = context['tariff_auto']
            # Ejemplo 2: 2h 45min (165 min = 60 + 105)
            extra_minutes_ex2 = 105
            fractions_ex2 = int((extra_minutes_ex2 + 4) / 5)  # Redondeo hacia arriba
            context['example2_extra_cost'] = fractions_ex2 * tariff.fraction_5min_rate
            context['example2_total'] = tariff.first_hour_rate + context['example2_extra_cost']
            context['example2_fractions'] = fractions_ex2

            # Ejemplo de 1h 30min para regla 2
            extra_minutes_rule2 = 30
            fractions_rule2 = int((extra_minutes_rule2 + 4) / 5)  # Redondeo hacia arriba
            context['rule2_example_cost'] = fractions_rule2 * tariff.fraction_5min_rate
            context['rule2_example_total'] = tariff.first_hour_rate + context['rule2_example_cost']
            context['rule2_fractions'] = fractions_rule2

        # Calcular ejemplo de camioneta
        if context['tariff_camioneta']:
            tariff_cam = context['tariff_camioneta']
            # Ejemplo 4: 40h = 1 día (24h) + 16h (≥4h, aplica tarifa diaria)
            context['example4_total'] = tariff_cam.daily_rate * 2

        return context


class DataTablesTariffListView(View):
    def get(self, request, *args, **kwargs):
        draw = int(request.GET.get("draw", 1))
        start = int(request.GET.get("start", 0))
        length = int(request.GET.get("length", 10))
        search_value = request.GET.get("search[value]", "").strip().lower()

        tariffs = Tariff.objects.select_related("vehicle_type").order_by("id")

        if search_value:
            tariffs = tariffs.filter(vehicle_type__label__icontains=search_value)

        total = tariffs.count()

        paginator = Paginator(tariffs, length)
        page_number = (start // length) + 1
        page = paginator.get_page(page_number)

        data = [
            {
                "id": t.id,
                "vehicle_type": t.vehicle_type.label if t.vehicle_type else None,
                "first_hour_rate": float(t.first_hour_rate) if t.first_hour_rate is not None else None,
                "fraction_5min_rate": float(t.fraction_5min_rate) if t.fraction_5min_rate is not None else None,
                "daily_rate": float(t.daily_rate) if t.daily_rate is not None else None,
                "half_day_enabled": t.half_day_enabled,
                "half_day_rate": float(t.half_day_rate) if t.half_day_rate is not None else None,
                "half_day_from_minutes": t.half_day_from_minutes,
                "full_day_from_minutes": t.full_day_from_minutes,
            }
            for t in page.object_list
        ]

        return JsonResponse({
            "draw": draw,
            "recordsTotal": total,
            "recordsFiltered": total,
            "data": data
        })


class TariffViewView(LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    template_name = "ticket/tariff/view.html"
    login_url = "login"
    permission_required = 'ticket.view_tariff'
    raise_exception = True

    def get(self, request, id, *args, **kwargs):
        tariff = get_object_or_404(Tariff, id=id)
        return render(request, self.template_name, {"tariff": tariff})


class TariffCreateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    template_name = "ticket/tariff/create.html"
    login_url = "login"
    permission_required = 'ticket.add_tariff'
    raise_exception = True

    def get(self, request, *args, **kwargs):
        vehicle_types = VehicleType.objects.all()
        return render(request, self.template_name, {"vehicle_types": vehicle_types})

    def post(self, request, *args, **kwargs):
        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        # Validaciones
        vehicle_type_id = data.get("vehicle_type")
        first_hour_rate = data.get("first_hour_rate")
        fraction_5min_rate = data.get("fraction_5min_rate")
        daily_rate = data.get("daily_rate")

        if not vehicle_type_id:
            return JsonResponse({"error": "El tipo de vehículo es obligatorio."}, status=400)

        try:
            vehicle_type = VehicleType.objects.get(id=vehicle_type_id)
        except VehicleType.DoesNotExist:
            return JsonResponse({"error": "El tipo de vehículo no existe."}, status=400)

        # Verificar si ya existe una tarifa para este tipo de vehículo
        if Tariff.objects.filter(vehicle_type=vehicle_type).exists():
            return JsonResponse({"error": f"Ya existe una tarifa para {vehicle_type.label}."}, status=400)

        # Validar valores numéricos
        try:
            first_hour_rate = Decimal(str(first_hour_rate))
            fraction_5min_rate = Decimal(str(fraction_5min_rate))
            daily_rate = Decimal(str(daily_rate))

            if first_hour_rate < 0 or fraction_5min_rate < 0 or daily_rate < 0:
                return JsonResponse({"error": "Las tarifas deben ser valores positivos."}, status=400)
        except (ValueError, TypeError, Decimal.InvalidOperation):
            return JsonResponse({"error": "Las tarifas deben ser números válidos."}, status=400)

        # Media estadía (opcional)
        try:
            half_day = _parse_half_day_fields(data, daily_rate)
        except ValueError as e:
            return JsonResponse({"error": str(e)}, status=400)

        # Crear la tarifa
        tariff = Tariff.objects.create(
            vehicle_type=vehicle_type,
            first_hour_rate=first_hour_rate,
            fraction_5min_rate=fraction_5min_rate,
            daily_rate=daily_rate,
            **half_day,
        )

        return JsonResponse({
            "message": "Tarifa creada exitosamente.",
            "tariff_id": tariff.id
        }, status=201)


class TariffEditView(LoginRequiredMixin, PermissionRequiredMixin, View):
    template_name = "ticket/tariff/edit.html"
    login_url = "login"
    permission_required = 'ticket.change_tariff'
    raise_exception = True

    def get(self, request, id, *args, **kwargs):
        tariff = get_object_or_404(Tariff, id=id)
        return render(request, self.template_name, {"tariff": tariff})

    def post(self, request, id, *args, **kwargs):
        tariff = get_object_or_404(Tariff, id=id)

        try:
            data = json.loads(request.body.decode("utf-8"))
        except json.JSONDecodeError:
            return JsonResponse({"error": "JSON inválido"}, status=400)

        # Obtener y validar los datos
        first_hour_rate = data.get("first_hour_rate")
        fraction_5min_rate = data.get("fraction_5min_rate")
        daily_rate = data.get("daily_rate")

        # Validar valores numéricos
        try:
            first_hour_rate = Decimal(str(first_hour_rate))
            fraction_5min_rate = Decimal(str(fraction_5min_rate))
            daily_rate = Decimal(str(daily_rate))

            if first_hour_rate < 0 or fraction_5min_rate < 0 or daily_rate < 0:
                return JsonResponse({"error": "Las tarifas deben ser valores positivos."}, status=400)
        except (ValueError, TypeError, Decimal.InvalidOperation):
            return JsonResponse({"error": "Las tarifas deben ser números válidos."}, status=400)

        # Media estadía (opcional)
        try:
            half_day = _parse_half_day_fields(data, daily_rate)
        except ValueError as e:
            return JsonResponse({"error": str(e)}, status=400)

        # Actualizar la tarifa
        tariff.first_hour_rate = first_hour_rate
        tariff.fraction_5min_rate = fraction_5min_rate
        tariff.daily_rate = daily_rate
        for field, value in half_day.items():
            setattr(tariff, field, value)
        tariff.save()

        return JsonResponse({
            "message": "Tarifa actualizada correctamente.",
            "tariff_id": tariff.id
        })


class TariffDeleteView(LoginRequiredMixin, PermissionRequiredMixin, View):
    login_url = "login"
    permission_required = 'ticket.delete_tariff'
    raise_exception = True

    def delete(self, request, id, *args, **kwargs):
        """Maneja DELETE requests desde la API"""
        return self._delete_tariff(id)

    def post(self, request, id, *args, **kwargs):
        """Maneja POST requests desde formularios"""
        return self._delete_tariff(id)

    def _delete_tariff(self, id):
        """Lógica compartida para eliminar tarifa"""
        try:
            tariff = get_object_or_404(Tariff, id=id)
            vehicle_type_label = tariff.vehicle_type.label

            # Verificar si hay tickets asociados con este tipo de vehículo
            from apps.ticket.models import Ticket
            tickets_count = Ticket.objects.filter(vehicle_type=tariff.vehicle_type).count()

            if tickets_count > 0:
                return JsonResponse({
                    "error": f"No se puede eliminar la tarifa de {vehicle_type_label} porque hay {tickets_count} ticket(s) asociado(s)."
                }, status=400)

            # Eliminar la tarifa
            tariff.delete()

            return JsonResponse({
                "message": f"Tarifa de {vehicle_type_label} eliminada correctamente.",
                "tariff_id": id
            }, status=200)

        except Exception as e:
            return JsonResponse({
                "error": f"Error al eliminar la tarifa: {str(e)}"
            }, status=500)



# =========================
# OCR Frame API Views
# =========================

class OCRFrameRequestView(LoginRequiredMixin, View):
    """
    Vista para solicitar frame actual del OCR vía Redis
    Retorna imagen en base64 o error
    """
    login_url = "login"

    def get(self, request, *args, **kwargs):
        try:
            ocr_client = get_ocr_client()

            # Verificar si OCR está online
            if not ocr_client.is_ocr_online():
                return JsonResponse({
                    'success': False,
                    'error': 'Sistema OCR no disponible',
                    'ocr_online': False
                }, status=503)

            # Solicitar frame actual
            camera_name = request.GET.get('camera', None)
            frame_data = ocr_client.request_current_frame(camera_name=camera_name)

            if not frame_data:
                return JsonResponse({
                    'success': False,
                    'error': 'No se pudo obtener frame del OCR (timeout)',
                    'ocr_online': True
                }, status=408)

            # Codificar imagen a base64 para enviar al frontend
            import base64
            image_b64 = base64.b64encode(frame_data['image_data']).decode('utf-8')

            # Guardar en cache de sesión para usar al crear ticket
            session_key = request.session.session_key or request.session.create()
            cache_key = ocr_client.save_frame_to_temp(frame_data, session_key)

            return JsonResponse({
                'success': True,
                'image': f'data:image/jpeg;base64,{image_b64}',
                'metadata': frame_data.get('metadata', {}),
                'cache_key': cache_key,
                'ocr_online': True
            })

        except Exception as e:
            return JsonResponse({
                'success': False,
                'error': str(e),
                'ocr_online': False
            }, status=500)


class OCRStatusView(LoginRequiredMixin, View):
    """Vista para verificar estado del sistema OCR"""
    login_url = "login"

    def get(self, request, *args, **kwargs):
        try:
            ocr_client = get_ocr_client()
            is_online = ocr_client.is_ocr_online()

            return JsonResponse({
                'ocr_online': is_online,
                'timestamp': now().isoformat()
            })

        except Exception as e:
            return JsonResponse({
                'ocr_online': False,
                'error': str(e)
            }, status=500)


# =========================
# Documentación
# =========================
class TicketDocumentationView(TemplateView):
    """Vista de documentación del sistema de tickets para usuarios"""
    template_name = "ticket/ticket/documentation.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Podemos agregar contexto adicional si es necesario
        return context


class ClientDocumentationView(TemplateView):
    """Vista de documentación del sistema de clientes frecuentes para usuarios"""
    template_name = "ticket/client/documentation.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Podemos agregar contexto adicional si es necesario
        return context


class TicketReprintView(LoginRequiredMixin, View):
    """Vista para reimprimir un ticket físicamente"""
    login_url = "login"

    def post(self, request, id, *args, **kwargs):
        try:
            ticket = get_object_or_404(Ticket, id=id)

            # Verificar si la impresión automática está habilitada
            if not getattr(settings, 'AUTO_PRINT_TICKETS', True):
                return JsonResponse({
                    "success": False,
                    "error": "La impresión automática está deshabilitada en la configuración"
                }, status=400)

            from .printer_redis_client import get_printer_client
            from .escpos_printer import generate_ticket_escpos_caja

            printer_client = get_printer_client()
            print_result = None

            # MÉTODO 1: Intentar impresión directa ESC/POS (rápido, sin PDF)
            try:
                escpos_data = generate_ticket_escpos_caja(ticket)  # CAJA (TP57): QR raster + unidad de movimiento fija
                logger.info(f"Reimprimiendo ticket ESC/POS para {ticket.ticket_number}")

                # Obtener station_id de la sesión, por defecto CAJA_01
                station_id = request.session.get('station_id', 'CAJA_01')

                print_result = printer_client.send_print_job(
                    escpos_data=escpos_data,
                    printer_name=None,
                    station_id=station_id,  # Por defecto CAJA_01 para vistas web
                    copies=1,
                    job_metadata={
                        'ticket_id': ticket.id,
                        'ticket_number': ticket.ticket_number,
                        'license_plate': ticket.license_plate,
                        'print_mode': 'escpos',
                        'is_reprint': True
                    }
                )

                if print_result.get('success'):
                    logger.info(f"Ticket {ticket.ticket_number} reenviado a impresión ESC/POS (Job ID: {print_result.get('job_id')})")

            except Exception as e:
                logger.warning(f"ESC/POS falló, intentando con PDF: {e}")

                # MÉTODO 2: Fallback a PDF si ESC/POS falla
                pdf_buffer = _generate_ticket_pdf(ticket)
                pdf_data = pdf_buffer.getvalue()

                # Obtener station_id de la sesión, por defecto CAJA_01
                station_id = request.session.get('station_id', 'CAJA_01')

                print_result = printer_client.send_print_job(
                    pdf_data=pdf_data,
                    printer_name=None,
                    station_id=station_id,  # Por defecto CAJA_01 para vistas web
                    copies=1,
                    job_metadata={
                        'ticket_id': ticket.id,
                        'ticket_number': ticket.ticket_number,
                        'license_plate': ticket.license_plate,
                        'print_mode': 'pdf',
                        'is_reprint': True
                    }
                )

                if print_result.get('success'):
                    logger.info(f"Ticket {ticket.ticket_number} reenviado a impresión PDF (Job ID: {print_result.get('job_id')})")

            # Verificar resultado de impresión
            if print_result and print_result.get('success'):
                return JsonResponse({
                    "success": True,
                    "message": f"Ticket {ticket.ticket_number} enviado a impresión correctamente",
                    "print_job": {
                        "sent": True,
                        "job_id": print_result.get('job_id'),
                        "message": print_result.get('message')
                    }
                }, status=200)
            else:
                return JsonResponse({
                    "success": False,
                    "error": f"Error al enviar ticket a impresión: {print_result.get('message') if print_result else 'Unknown error'}",
                }, status=500)

        except Exception as e:
            logger.error(f"Error en reimpresión: {e}", exc_info=True)
            return JsonResponse({
                "success": False,
                "error": f"Error al reimprimir ticket: {str(e)}"
            }, status=500)


class TicketEventsSSEView(LoginRequiredMixin, View):
    """
    Vista SSE (Server-Sent Events) para notificaciones en tiempo real de tickets.
    Los clientes conectados recibirán eventos cuando se creen/modifiquen tickets.
    """
    login_url = "login"

    def get(self, request, *args, **kwargs):
        """
        Endpoint SSE que escucha el canal Redis 'tickets:events' y
        envía eventos a los clientes conectados.
        """
        import redis
        import json
        import time
        from core.redis_pool import get_redis_listener
        from django.db import close_old_connections

        def event_stream():
            """Generador que yield eventos SSE desde Redis Pub/Sub con reconexión automática"""
            # El stream solo relaya pubsub (no usa DB). Liberamos la conexión DB que
            # abrió el request (auth/middleware) para no retenerla idle toda la
            # duración del stream y que Postgres no la mate por idle_session_timeout.
            close_old_connections()

            pubsub = None
            reconnect_delay = 5
            max_reconnect_delay = 60
            connected = False

            while True:
                try:
                    # Conectar a Redis (cliente de listener pubsub vía fábrica central)
                    r = get_redis_listener()

                    # Suscribirse a los canales de eventos de tickets, hardware y abonados
                    pubsub = r.pubsub()
                    pubsub.subscribe('tickets:events', 'hardware:events', 'entrada_abonados:events', 'salida_abonados:events')

                    if not connected:
                        # Enviar comentario inicial INMEDIATAMENTE (mantiene conexión abierta)
                        yield ": SSE connected\n\n"
                        yield f"event: connected\n"
                        yield f"data: {json.dumps({'message': 'Connected to ticket events', 'timestamp': time.time()})}\n\n"
                        connected = True
                    else:
                        yield f"event: reconnected\n"
                        yield f"data: {json.dumps({'message': 'Reconnected to Redis', 'timestamp': time.time()})}\n\n"

                    reconnect_delay = 5  # resetear delay tras conexión exitosa

                    # Heartbeat cada 30 segundos para mantener conexión viva
                    last_heartbeat = time.time()

                    # Usar get_message() con timeout en lugar de listen() para evitar bloqueo
                    while True:
                        message = pubsub.get_message(timeout=1.0)

                        current_time = time.time()
                        if current_time - last_heartbeat > 30:
                            yield ": heartbeat\n\n"
                            last_heartbeat = current_time

                        if message is None:
                            continue

                        if message['type'] == 'message':
                            try:
                                event_data = json.loads(message['data'])
                                event_type = event_data.get('event', 'update')
                                yield f"event: {event_type}\n"
                                yield f"data: {json.dumps(event_data)}\n\n"
                            except json.JSONDecodeError as e:
                                logger.warning(f"Error decodificando mensaje Redis SSE: {e}")
                                continue

                except redis.ConnectionError as e:
                    logger.error(f"Error de conexión Redis en SSE: {e}", exc_info=True)
                    yield f"event: redis_reconnecting\n"
                    yield f"data: {json.dumps({'message': f'Redis down, retrying in {reconnect_delay}s'})}\n\n"
                    if pubsub:
                        try:
                            pubsub.close()
                        except Exception:
                            pass
                        pubsub = None
                    time.sleep(reconnect_delay)
                    reconnect_delay = min(reconnect_delay * 2, max_reconnect_delay)

                except Exception as e:
                    logger.error(f"Error en SSE stream: {e}", exc_info=True)
                    yield f"event: error\n"
                    yield f"data: {{\"error\": \"{str(e)}\"}}\n\n"
                    if pubsub:
                        try:
                            pubsub.close()
                        except Exception:
                            pass
                    return

        # Retornar respuesta SSE usando StreamingHttpResponse
        response = StreamingHttpResponse(event_stream(), content_type='text/event-stream')
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'  # Deshabilitar buffering en Nginx
        return response


# =========================
# RESTART EXA IO CONTROLLER
# =========================
class RestartExaIOView(LoginRequiredMixin, View):
    """
    Vista para reiniciar el programa exa_io_guif.py enviando comando via Redis

    El comando se envía al canal 'system:command' de Redis.
    El script exa_io_guif.py debe estar corriendo con start_exa_io_loop.bat
    para que se reinicie automáticamente al recibir el comando.
    """
    def post(self, request):
        import json
        import redis  # para redis.exceptions.ConnectionError en el except
        from core.redis_pool import get_ocr_redis

        try:
            # Conectar al Redis del pedestal/exa_io (DB OCR) vía fábrica central
            r = get_ocr_redis()

            # Verificar conexión
            r.ping()

            # ID del dispositivo (debe coincidir con el configurado en exa_io_config.json)
            device_id = 'PEDESTAL_ENTRADA_HORA'

            # Enviar comando de reinicio
            restart_command = {
                'device_id': device_id,
                'command': 'RESTART',
                'timestamp': now().isoformat(),
                'user': request.user.username
            }

            # Publicar en canal de comandos de sistema
            r.publish('system:command', json.dumps(restart_command))

            return JsonResponse({
                'success': True,
                'message': f'Comando de reinicio enviado a {device_id}',
                'detail': 'El controlador se reiniciará automáticamente en unos segundos'
            })

        except redis.exceptions.ConnectionError as e:
            return JsonResponse({
                'success': False,
                'message': 'Error de conexión a Redis',
                'detail': str(e)
            }, status=503)
        except Exception as e:
            return JsonResponse({
                'success': False,
                'message': f'Error al enviar comando de reinicio',
                'detail': str(e)
            }, status=500)


# =========================
# Panel (Vista unificada tickets + abonados)
# =========================
class PanelIndexView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    template_name = "ticket/panel/index.html"
    login_url = "login"
    parent_breadcrumb = IndexView
    crumbs = [("Panel", None)]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from apps.cashier.models import Shift
        context['is_cashier'] = self.request.user.groups.filter(name='Cajero').exists()
        context['is_admin'] = self.request.user.is_superuser
        # Anulación desde el panel (#5): permisos por usuario y razones del modal.
        # CONTROL_GENERAL no se ofrece: solo la usa el control general.
        from apps.settings.models import puede_anular, puede_control_general
        context['can_void'] = puede_anular(self.request.user)
        context['can_control'] = puede_control_general(self.request.user)
        context['void_reasons'] = [
            {'value': valor, 'label': etiqueta}
            for valor, etiqueta in Ticket.VOID_REASON_CHOICES if valor != 'CONTROL_GENERAL'
        ]
        return context


class TicketReentryView(LoginRequiredMixin, View):
    """Ticket re-entrante desde caja.

    GET ?days=N&half=1: precio. POST {days, half, payment_method}: cobra.
    `days` son estadías completas (24 h) y `half` suma una media estadía (12 h).
    """
    login_url = "login"

    def get(self, request, id, *args, **kwargs):
        from .helpers import reentry
        ticket = get_object_or_404(Ticket.objects.select_related('vehicle_type'), id=id)
        tarifa = Tariff.objects.filter(vehicle_type=ticket.vehicle_type).first()
        half_available = reentry.media_disponible(tarifa)
        media = reentry._a_bool(request.GET.get("half"))
        precio, hasta, error = reentry.cotizar(ticket, request.GET.get("days"), media)
        if error:
            return JsonResponse({"success": False, "message": error, "ticket_number": ticket.ticket_number,
                                 "half_available": half_available}, status=400)
        dias = int(request.GET.get("days") or 0)
        return JsonResponse({
            "success": True,
            "amount": float(precio),
            "label": reentry.texto_estadias(dias, media),
            "hours": dias * 24 + (reentry.HORAS_MEDIA_ESTADIA if media else 0),
            "half_available": half_available,
            "until": localtime(hasta).strftime('%d/%m/%Y %H:%M'),
            "ticket_number": ticket.ticket_number,
            "vehicle_type": ticket.vehicle_type.label,
            "license_plate": ticket.license_plate or '',
            "has_plate": bool(ticket.license_plate) and not ticket.license_plate.startswith('SIN'),
        })

    def post(self, request, id, *args, **kwargs):
        from .helpers import reentry
        try:
            data = json.loads(request.body)
        except (TypeError, ValueError):
            return JsonResponse({"success": False, "message": "Datos inválidos."}, status=400)
        ticket = get_object_or_404(Ticket, id=id)
        error = reentry.vender(ticket.id, request.user, data.get("days"), data.get("payment_method"), request=request,
                               media=data.get("half"))
        if error:
            return JsonResponse({"success": False, "message": error}, status=400)
        return JsonResponse({"success": True})


class PanelDataView(LoginRequiredMixin, View):
    login_url = "login"

    def get(self, request, *args, **kwargs):
        from django.utils.timezone import localtime
        from datetime import timedelta

        cutoff_24h = now() - timedelta(hours=24)
        cutoff_1h = now() - timedelta(hours=1)

        # Pre-fetch para evitar N+1
        open_ticket_plates = set(
            Ticket.objects.filter(status='OPEN').values_list('license_plate', flat=True)
        )

        # Tickets: abiertos + cerrados y anulados en las últimas 24 horas
        tickets_open = list(
            Ticket.objects.filter(status='OPEN')
            .select_related('vehicle_type')
            .order_by('-entry_time')
        )
        tickets_closed_today = list(
            Ticket.objects.filter(
                Q(exit_time__gte=cutoff_24h) | Q(reentry_until__gte=cutoff_24h),
                status__in=Ticket.ESTADOS_SALIDA,
            )
            .select_related('vehicle_type', 'voided_by')
            .order_by('-exit_time')
        )

        # Eventos de abonados de la última hora
        # Excluir lecturas OCR sin coincidencia (NO_SUBSCRIBER): son ruido del lector,
        # no denegaciones reales. Solo mostrar denegados cuando hay un abonado identificado
        # pero rechazado (ENTRY_DENIED, ENTRY_EXPIRED, EXIT_DENIED).
        subscriber_events = list(
            FrequentClientEvent.objects.filter(timestamp__gte=cutoff_1h)
            .exclude(event_type__in=('ENTRY_NO_SUBSCRIBER', 'EXIT_NO_SUBSCRIBER'))
            .select_related('subscriber', 'subscriber__vehicle_type', 'ticket', 'ticket__vehicle_type')
            .order_by('-timestamp')
        )

        current_time = now()
        data = []

        def _client_row(client, is_inside):
            obs = None
            if client.license_plate and client.license_plate in open_ticket_plates:
                obs = "Ticket abierto — ingresó por hora"
            return {
                'row_type': 'client',
                'id': client.id,
                'display_name': client.full_name,
                'license_plate': client.license_plate or '—',
                'vehicle_type_code': client.vehicle_type.code if client.vehicle_type else '',
                'vehicle_type_label': client.vehicle_type.label if client.vehicle_type else '',
                'entry_time': None,
                'cochera': client.cochera,
                'state': 'INSIDE' if is_inside else 'OUTSIDE',
                'state_label': 'Adentro' if is_inside else 'Afuera',
                'is_inside': is_inside,
                'observation': obs,
                'is_frequent_client': False,
                'monthly_amount': float(client.monthly_amount) if client.monthly_amount is not None else None,
                'subscription_end': localtime(client.subscription_end).strftime('%d/%m/%Y') if client.subscription_end else None,
                'is_active': client.is_active_subscription(),
            }

        def _ticket_row(ticket):
            if ticket.status == 'OPEN':
                time_spent_minutes = int((current_time - ticket.entry_time).total_seconds() / 60)
            elif ticket.exit_time:
                time_spent_minutes = int((ticket.exit_time - ticket.entry_time).total_seconds() / 60)
            else:
                time_spent_minutes = None
            return {
                'row_type': 'ticket',
                'id': ticket.id,
                'display_name': ticket.ticket_number,
                'license_plate': ticket.license_plate or '—',
                'vehicle_type_code': ticket.vehicle_type.code if ticket.vehicle_type else '',
                'vehicle_type_label': ticket.vehicle_type.label if ticket.vehicle_type else '',
                'vehicle_type_id': ticket.vehicle_type_id,
                'entry_time': localtime(ticket.entry_time).strftime('%d/%m %H:%M') if ticket.entry_time else None,
                'exit_time': localtime(ticket.exit_time).strftime('%d/%m %H:%M') if ticket.exit_time else None,
                'cochera': None,
                'state': ticket.status,
                'state_label': ticket.get_status_display(),
                'is_inside': ticket.status == 'OPEN',
                'is_pass': ticket.es_pase(),
                'reentry_until': localtime(ticket.reentry_until).strftime('%d/%m %H:%M') if ticket.es_pase() else None,
                'reentry_valid': ticket.reentry_is_valid(),
                'observation': time_spent_minutes,
                'is_frequent_client': False,
                'monthly_amount': None,
                'subscription_end': None,
                'is_active': None,
                'entry_image': ticket.entry_image.url if ticket.entry_image else None,
                'entry_image_category': ticket.entry_image_category.url if ticket.entry_image_category else None,
                'payment_method': ticket.payment_method,
                'total_amount': float(ticket.total_amount) if ticket.total_amount is not None else None,
                'void_reason': ticket.void_reason,
                'void_reason_label': ticket.get_void_reason_display() if ticket.void_reason else None,
                'void_note': ticket.void_note or None,
                'voided_by': ticket.voided_by.get_username() if ticket.voided_by_id else None,
            }

        def _subscriber_event_row(event):
            event_type_map = {
                'ENTRY_SUCCESS':           'subscriber_entry',
                'EXIT_SUCCESS':            'subscriber_exit',
                'ENTRY_DENIED':            'subscriber_denied',
                'EXIT_DENIED':             'subscriber_denied',
                'ENTRY_NO_SUBSCRIBER':     'subscriber_denied',
                'EXIT_NO_SUBSCRIBER':      'subscriber_denied',
                'ENTRY_MANUAL':            'subscriber_manual',
                'EXIT_MANUAL':             'subscriber_manual',
                'ENTRY_OPEN_TICKET':       'subscriber_entry',
                'ENTRY_EXPIRED':           'subscriber_denied',  # autorizado vencido: no abre (#7)
                'EXIT_EXPIRED':            'subscriber_denied',
                'EXIT_OPEN_TICKET_DENIED': 'subscriber_denied',
                # Ticket re-entrante: misma lista y mismos colores que abonados.
                'ENTRY_PASS':              'subscriber_entry',
                'EXIT_PASS':               'subscriber_exit',
            }

            is_pass_event = event.event_type in ('ENTRY_PASS', 'EXIT_PASS')
            is_exit = 'EXIT' in event.event_type
            is_manual = event.event_type in ('ENTRY_MANUAL', 'EXIT_MANUAL')
            show_plate_and_vehicle = not is_manual

            # Nombre según tipo de evento
            if is_manual:
                display_name = 'Tarjeta maestra'
            else:
                display_name = event.subscriber_name or ('Salida abonados' if is_exit else 'Desconocido')

            # Mostrar la patente real del abonado (matched_plate) cuando el OCR leyó
            # una variante similar. Así el operador ve siempre la patente registrada.
            license_plate = (event.matched_plate or event.license_plate or '') if show_plate_and_vehicle else ''

            vehicle_type = None
            if show_plate_and_vehicle and event.subscriber and event.subscriber.vehicle_type:
                vehicle_type = event.subscriber.vehicle_type
            elif is_pass_event and event.ticket and event.ticket.vehicle_type:
                vehicle_type = event.ticket.vehicle_type

            return {
                'row_type': event_type_map.get(event.event_type, 'subscriber_event'),
                'id': event.id,
                'display_name': display_name,
                'subscriber_name': event.subscriber_name,
                'license_plate': license_plate,
                'vehicle_type_code': vehicle_type.code if vehicle_type else '',
                'vehicle_type_label': vehicle_type.label if vehicle_type else '',
                'entry_time': localtime(event.timestamp).strftime('%d/%m %H:%M'),
                'time_str': localtime(event.timestamp).strftime('%H:%M'),
                'timestamp': localtime(event.timestamp).strftime('%d/%m %H:%M'),
                'camera_name': event.camera_name,
                'event_type': event.event_type,
                'subscription_status': event.subscription_status,
                'subscription_end': event.subscription_end.strftime('%d/%m/%Y') if event.subscription_end else None,
                'is_success': event.is_success,
                'ocr_confidence': event.ocr_confidence,
                'matched_plate': event.matched_plate,
                'capture_image': event.capture_image.url if event.capture_image else None,
                'capture_image_secondary': event.capture_image_secondary.url if event.capture_image_secondary else None,
                'opened_by': event.opened_by,
                'is_frequent_client': True,
                'is_pass_event': is_pass_event,
                'pass_ticket_id': event.ticket_id if is_pass_event else None,
                'pass_until': (localtime(event.ticket.reentry_until).strftime('%d/%m %H:%M')
                               if is_pass_event and event.ticket and event.ticket.reentry_until else None),
                'observation': None,
            }

        # Mezclar tickets y eventos, ordenados por tiempo (más reciente primero)
        # Para tickets: usar exit_time si existe (cerrado), sino entry_time (abierto)
        # Para eventos: usar timestamp

        all_items = []

        # Agregar todos los tickets con su timestamp para ordenar
        for t in tickets_open:
            row = _ticket_row(t)
            row['_sort_time'] = t.entry_time  # Tickets abiertos ordenan por entrada
            all_items.append(row)

        for t in tickets_closed_today:
            row = _ticket_row(t)
            row['_sort_time'] = t.exit_time if t.exit_time else t.entry_time  # Cerrados ordenan por salida
            all_items.append(row)

        # Agregar todos los eventos con su timestamp
        for e in subscriber_events:
            row = _subscriber_event_row(e)
            row['_sort_time'] = e.timestamp
            all_items.append(row)

        # Ordenar todos los items por tiempo descendente (más reciente primero)
        all_items.sort(key=lambda x: x['_sort_time'], reverse=True)

        # Eliminar el campo auxiliar _sort_time antes de devolver
        for item in all_items:
            del item['_sort_time']

        # Pagos de MP sobre tickets anulados o ya cobrados, sin resolver (#17)
        from .helpers.avisos_pago import avisos_pendientes, aviso_para_panel
        avisos = [aviso_para_panel(a) for a in avisos_pendientes()]

        return JsonResponse({
            'data': all_items,
            'avisos_pago': avisos,
            'puede_resolver_avisos': bool(request.user.is_staff),
        })


class ResolverAvisoPagoView(LoginRequiredMixin, View):
    """Marca como resuelto un aviso de pago de MP (#17). Solo staff, con nota."""
    login_url = "login"

    def post(self, request, id, *args, **kwargs):
        from .helpers.avisos_pago import resolver_aviso
        try:
            body = json.loads(request.body or b'{}')
        except (ValueError, TypeError):
            body = {}
        ok, mensaje, status = resolver_aviso(id, request.user, body.get('nota'), request=request)
        return JsonResponse({'success': ok, 'message': mensaje}, status=status)


class DeletePedestalEventView(LoginRequiredMixin, View):
    """Elimina un FrequentClientEvent del pedestal de abonados."""
    login_url = "login"

    def delete(self, request, id, *args, **kwargs):
        try:
            event = FrequentClientEvent.objects.get(id=id)
            if event.capture_image:
                event.capture_image.delete(save=False)
            event.delete()
            return JsonResponse({'success': True})
        except FrequentClientEvent.DoesNotExist:
            return JsonResponse({'error': 'Evento no encontrado'}, status=404)
