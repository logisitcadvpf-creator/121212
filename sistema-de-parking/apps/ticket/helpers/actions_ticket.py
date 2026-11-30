from decimal import Decimal
from django.utils import timezone
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from ..models import Ticket, VehicleType, Discount
from .pricing import aplicar_ajuste

class ActionsTicket:
    @staticmethod
    def _resolve_adjustment(adjustment_id=None, kind=None, label=None, value=None, permitir_inactivo=False):
        """Determina el ajuste de precio (tarifa fija o descuento) a aplicar.

        Prioridad:
          1. adjustment_id -> preset existente y activo (o inactivo, si
             permitir_inactivo: lo usa el autocobro para cerrar un pago ya
             cobrado con un descuento que se desactivó después).
          2. kind + label (+ value) -> crea/obtiene un preset nuevo (esto es lo
             que ocurre cuando el cajero "tipea" uno nuevo al cerrar).
          3. kind + value sin label -> ajuste puntual sin preset asociado.

        Devuelve (obj|None, kind|None, percent_decimal|None, amount_decimal|None, error_msg|None).
        """
        def parse_pct(v):
            try:
                pct = Decimal(str(v))
            except Exception:
                return None, "El porcentaje de descuento no es válido."
            if pct < 0 or pct > 100:
                return None, "El porcentaje de descuento debe estar entre 0 y 100."
            return pct, None

        def parse_amount(v):
            try:
                amt = Decimal(str(v))
            except Exception:
                return None, "El monto de la tarifa fija no es válido."
            if amt < 0:
                return None, "El monto de la tarifa fija no puede ser negativo."
            return amt, None

        if adjustment_id:
            qs = Discount.objects.filter(id=adjustment_id)
            if not permitir_inactivo:
                qs = qs.filter(is_active=True)
            adj = qs.first()
            if not adj:
                return None, None, None, None, "El ajuste seleccionado no existe o está inactivo."
            return adj, adj.kind, adj.percent, adj.amount, None

        label = (label or "").strip()
        has_value = value is not None and str(value) != ""
        if not label and not has_value:
            return None, None, None, None, None

        k = kind or Discount.KIND_PERCENT

        if k == Discount.KIND_FIXED:
            amt, err = parse_amount(value if has_value else 0)
            if err:
                return None, None, None, None, err
            if label:
                adj, _ = Discount.objects.get_or_create(
                    label=label, defaults={"kind": k, "amount": amt}
                )
                return adj, adj.kind, adj.percent, adj.amount, None
            return None, k, None, amt, None

        # PERCENT
        pct, err = parse_pct(value if has_value else 0)
        if err:
            return None, None, None, None, err
        if label:
            adj, _ = Discount.objects.get_or_create(
                label=label, defaults={"kind": k, "percent": pct}
            )
            return adj, adj.kind, adj.percent, adj.amount, None
        if pct == 0:
            return None, None, None, None, None
        return None, k, pct, None, None

    @staticmethod
    def cerrar_ticket(ticket_id, payment_method=None, user=None, vehicle_type_id=None, checkout_time=None, amount_override=None, adjustment_id=None, adjustment_kind=None, adjustment_label=None, adjustment_value=None, permitir_ajuste_inactivo=False, monto_cobrado=None):
        """Cierra un ticket cobrado.

        `amount_override` es la BASE redondeada por el cajero (el descuento se aplica
        encima). `monto_cobrado` es el TOTAL ya cobrado (lo usa el autocobro: lo que
        pagó en Mercado Pago): reemplaza el total calculado, pero el descuento y su
        porcentaje quedan registrados igual.
        """
        ticket = get_object_or_404(Ticket, id=ticket_id)

        if ticket.status == "CLOSED":
            return {"success": False, "message": "El ticket ya está cerrado."}
        if ticket.status == "ANULADO":
            return {"success": False, "message": "El ticket está anulado."}

        # Validar que el usuario tenga un turno abierto
        if user:
            from apps.cashier.models import Shift
            current_shift = Shift.objects.filter(
                cashier=user,
                status='OPEN'
            ).first()

            if not current_shift:
                return {"success": False, "message": "Debes tener un turno abierto para cerrar tickets."}
        else:
            current_shift = None

        # Validar método de pago si se proporciona
        if payment_method:
            valid_methods = [choice[0] for choice in Ticket.PAYMENT_METHOD_CHOICES]
            if payment_method not in valid_methods:
                return {"success": False, "message": "Método de pago inválido."}
            # "Gratificación" no está disponible para usuarios que la tienen oculta
            # (defensa server-side; el selector de caja ya no la ofrece).
            from apps.settings.models import user_hides_gratification
            if payment_method == "GRATIFICATION" and user_hides_gratification(user):
                return {"success": False, "message": "Método de pago no disponible."}

        generic_vehicle = VehicleType.objects.filter(code__iexact="GENERICO").first()
        if vehicle_type_id:
            try:
                selected_vehicle_type = VehicleType.objects.get(id=vehicle_type_id)
            except VehicleType.DoesNotExist:
                return {"success": False, "message": "Tipo de veh?culo inv?lido."}

            if generic_vehicle and selected_vehicle_type.id == generic_vehicle.id:
                return {"success": False, "message": "No se puede cerrar un ticket con tipo de veh?culo gen?rico."}

            ticket.vehicle_type = selected_vehicle_type
        else:
            if generic_vehicle and ticket.vehicle_type_id == generic_vehicle.id:
                return {"success": False, "message": "Debes seleccionar un tipo de veh?culo antes de cerrar el ticket."}

        # Parsear checkout_time si viene como string (ISO format desde el frontend)
        parsed_checkout_time = None
        if checkout_time:
            if isinstance(checkout_time, str):
                parsed_checkout_time = parse_datetime(checkout_time)
            else:
                parsed_checkout_time = checkout_time

        ticket.exit_time = timezone.now()
        ticket.status = "CLOSED"
        ticket.payment_method = payment_method  # Guardar método de pago antes de calcular
        
        # Usar checkout_time congelado del frontend para evitar cobros innecesarios
        calculated = ticket.calculate_total(checkout_time=parsed_checkout_time)

        # Base de cobro: monto redondeado por el cajero (si lo hay) o el calculado.
        if amount_override is not None:
            try:
                override_decimal = Decimal(str(amount_override))
            except Exception:
                return {"success": False, "message": "El monto ingresado no es válido."}
            if override_decimal < calculated:
                return {"success": False, "message": f"El monto no puede ser inferior al calculado (${calculated})."}
            base_amount = override_decimal
        else:
            base_amount = calculated

        # Resolver y aplicar el ajuste: tarifa fija (reemplaza el total) o
        # descuento (% sobre el total). Excluyentes.
        adj_obj, adj_kind, percent, fixed_amount, adj_error = ActionsTicket._resolve_adjustment(
            adjustment_id=adjustment_id,
            kind=adjustment_kind,
            label=adjustment_label,
            value=adjustment_value,
            permitir_inactivo=permitir_ajuste_inactivo,
        )
        if adj_error:
            return {"success": False, "message": adj_error}

        # Tarifa fija de convenio (hasta 24 h + excedente con tarifa regular) o
        # descuento % sobre la base. Misma cuenta que usa el autocobro (pricing.py).
        calc_time = parsed_checkout_time or ticket.exit_time or timezone.now()
        total, percent = aplicar_ajuste(ticket, base_amount, adj_kind, percent, fixed_amount, calc_time)

        if monto_cobrado is not None:
            try:
                monto_cobrado = Decimal(str(monto_cobrado))
            except Exception:
                return {"success": False, "message": "El monto cobrado no es válido."}
            if monto_cobrado < 0:
                return {"success": False, "message": "El monto cobrado no puede ser negativo."}
            total = monto_cobrado

        ticket.total_amount = total
        ticket.discount = adj_obj
        ticket.discount_percent = percent if percent else None

        ticket.shift = current_shift  # Asignar turno que cierra el ticket
        ticket.save()

        return {
            "success": True,
            "message": "Ticket cerrado correctamente.",
            "ticket_id": ticket.id,
        }

    @staticmethod
    def reabrir_ticket(ticket_id):
        ticket = get_object_or_404(Ticket, id=ticket_id)

        if ticket.status == "OPEN":
            return {"success": False, "message": "El ticket ya está abierto."}

        ticket.status = "OPEN"
        ticket.exit_time = None
        ticket.total_amount = None
        ticket.reentry_until = None
        ticket.reentry_days = None
        ticket.reentry_half_day = False
        ticket.gate_exit_time = None
        ticket.gate_exit_image = None
        ticket.voided_at = None
        ticket.voided_by = None
        ticket.void_reason = None
        ticket.void_note = ""
        ticket.void_control = None
        ticket.save()

        return {
            "success": True,
            "message": "Ticket reabierto correctamente.",
            "ticket_id": ticket.id,
        }

    @staticmethod
    def anular_ticket(ticket, user, reason, note='', control=None, request=None):
        """Anula un ticket abierto: queda en $0, sin factura, y puede salir dentro de la
        tolerancia contada desde la anulación (exit_time = voided_at).

        Devuelve {"success": bool, "message": str, "ticket_id": int}.
        Los permisos (puede_anular) los valida quien llama.
        """
        from django.db import transaction
        from apps.audit.models import AuditLog
        from apps.cashier.models import Shift

        razones_validas = dict(Ticket.VOID_REASON_CHOICES)
        if reason not in razones_validas:
            return {"success": False, "message": "La razón de anulación no es válida."}
        note = (note or "").strip()
        if reason == "OTRO" and not note:
            return {"success": False, "message": "Con la razón \"Otro\" hay que escribir una nota."}

        with transaction.atomic():
            ticket = Ticket.objects.select_for_update().get(pk=ticket.pk)
            if ticket.status != "OPEN":
                return {"success": False, "message": "Solo se pueden anular tickets abiertos."}

            # Un pago con QR en curso no se puede pisar: si se cobra, el ticket anulado
            # ya no se cierra y el pago queda sin factura.
            from apps.ticket.helpers.self_checkout_payments import qr_en_curso
            if qr_en_curso(ticket.id):
                return {"success": False, "message": "Hay un pago con QR en curso en el autocobro para este ticket. "
                                                     "Esperá a que termine o venza."}

            antes = {"status": ticket.status, "total_amount": ticket.total_amount,
                     "payment_method": ticket.payment_method}
            momento = timezone.now()
            ticket.status = "ANULADO"
            ticket.voided_at = momento
            ticket.voided_by = user
            ticket.void_reason = reason
            ticket.void_note = note
            ticket.void_control = control
            ticket.exit_time = momento  # ancla de la tolerancia de salida
            ticket.total_amount = Decimal("0")
            ticket.payment_method = None
            if user is not None:
                turno = Shift.objects.filter(cashier=user, status='OPEN').first()
                if turno:
                    ticket.shift = turno
            ticket.save()

            motivo = razones_validas[reason] + (f" — {note}" if note else "")
            AuditLog.log_change(
                ticket, user, 'UPDATE',
                changes={
                    "status": {"old": antes["status"], "new": "ANULADO"},
                    "total_amount": {"old": str(antes["total_amount"]) if antes["total_amount"] is not None else None,
                                     "new": "0"},
                    "payment_method": {"old": antes["payment_method"], "new": None},
                    "void_reason": {"old": None, "new": reason},
                },
                reason=f"Anulación: {motivo}",
                request=request,
            )

        return {"success": True, "message": "Ticket anulado.", "ticket_id": ticket.id}
