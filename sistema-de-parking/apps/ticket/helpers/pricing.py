"""
Precio de un ticket con un ajuste (descuento % o tarifa fija de convenio).

Es el mismo cálculo que hacía `ActionsTicket.cerrar_ticket` por dentro; se sacó
acá para que la caja y el autocobro (ATM) usen exactamente la misma cuenta:
el monto del QR de Mercado Pago tiene que ser el mismo con que se cierra el
ticket y se factura.
"""
from decimal import Decimal, ROUND_HALF_UP

from django.utils import timezone

# Estadía sin cargo: menos de 5 minutos no se cobra. Es la misma regla de
# `Ticket.calculate_total` y del cierre gratis de la caja (`close_free`).
MINUTOS_SIN_CARGO = 5


def minutos_sin_cargo_aplica(total_minutes):
    """Cortesía configurable: TARIFF_GRACE_MINUTES (5 por defecto). Con
    TARIFF_GRACE_INCLUSIVE=True cuenta 'hasta N minutos' inclusive; si no, por debajo de N."""
    from django.conf import settings
    limite = getattr(settings, 'TARIFF_GRACE_MINUTES', MINUTOS_SIN_CARGO)
    if getattr(settings, 'TARIFF_GRACE_INCLUSIVE', False):
        return total_minutes <= limite
    return total_minutes < limite


def estadia_sin_cargo(ticket, calc_time):
    """True si la estadía hasta `calc_time` entra en la cortesía (ver minutos_sin_cargo_aplica)."""
    return minutos_sin_cargo_aplica((calc_time - ticket.entry_time).total_seconds() / 60)


def aplicar_ajuste(ticket, base_amount, kind, percent, fixed_amount, calc_time):
    """Aplica un ajuste a un monto base. Devuelve (total, porcentaje_aplicado|None).

    - FIXED (tarifa fija de convenio): el precio pactado cubre hasta 24 h; pasadas
      las 24 h se suma el resto de la estadía con la tarifa regular del vehículo.
      Ignora `base_amount`.
    - PERCENT: porcentaje sobre `base_amount`, redondeado a pesos enteros.
    - Sin ajuste (o porcentaje 0): `base_amount` tal cual.
    """
    from apps.ticket.models import Discount, Tariff

    if kind == Discount.KIND_FIXED and fixed_amount is not None:
        total = fixed_amount
        stay_minutes = (calc_time - ticket.entry_time).total_seconds() / 60
        if stay_minutes > 24 * 60:
            tariff = Tariff.objects.filter(vehicle_type=ticket.vehicle_type).first()
            if tariff:
                total = fixed_amount + tariff.charge_for_stay(stay_minutes - 24 * 60)
        return total.quantize(Decimal("1"), rounding=ROUND_HALF_UP), None
    if percent:
        factor = (Decimal("100") - percent) / Decimal("100")
        return (base_amount * factor).quantize(Decimal("1"), rounding=ROUND_HALF_UP), percent
    return base_amount, None


def calcular_precio(ticket, discount, checkout_time=None):
    """Detalle del precio de un ticket abierto con un descuento (o None).

    Devuelve {"base": Decimal, "total": Decimal, "discount": Discount|None,
    "percent": Decimal|None}. `base` es la tarifa por tiempo sin descuento.

    Con menos de 5 minutos el total es 0 con cualquier descuento (PERCENT o
    FIXED): el descuento no cambia la regla de la estadía sin cargo (#21).
    """
    calc_time = checkout_time or timezone.now()
    base = ticket.calculate_total(checkout_time=calc_time)
    if discount is None:
        return {"base": base, "total": base, "discount": None, "percent": None}
    if estadia_sin_cargo(ticket, calc_time):
        # calculate_total ya da 0 con menos de 5 minutos: se cobra la base (0).
        return {"base": base, "total": base, "discount": None, "percent": None}
    total, percent = aplicar_ajuste(ticket, base, discount.kind, discount.percent, discount.amount, calc_time)
    return {"base": base, "total": total, "discount": discount, "percent": percent}


def precio_con_descuento(ticket, discount, checkout_time=None):
    """Total a cobrar con el descuento (o sin él si es None): lo mismo que
    `cerrar_ticket(..., checkout_time=checkout_time, adjustment_id=discount.id)`,
    salvo con menos de 5 minutos, que da 0 (ese ticket se cierra con `close_free`
    en la caja y el autocobro lo manda a la caja; no pasa por cerrar_ticket con
    el descuento)."""
    return calcular_precio(ticket, discount, checkout_time)["total"]


def descuento_vigente(ticket):
    """Descuento pre-marcado que se puede aplicar ahora: existe y está activo."""
    discount = ticket.premarked_discount if ticket.premarked_discount_id else None
    if discount is not None and discount.is_active:
        return discount
    return None
