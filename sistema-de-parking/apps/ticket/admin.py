from django.contrib import admin
from django.utils.timezone import now
from .models import Ticket, Tariff, FrequentClient, VehicleType, MasterCard, FrequentClientEvent, Discount, ControlGeneral, AvisoPagoMP, PagoMPAplicado


@admin.register(Discount)
class DiscountAdmin(admin.ModelAdmin):
    list_display = ('label', 'kind', 'percent', 'amount', 'is_active', 'created_at')
    list_filter = ('kind', 'is_active')
    search_fields = ('label',)


@admin.register(VehicleType)
class VehicleTypeAdmin(admin.ModelAdmin):
    list_display = ('code', 'label', 'id')
    search_fields = ('code', 'label')


@admin.action(description="Cerrar tickets seleccionados")
def cerrar_tickets(modeladmin, request, queryset):
    abiertos = queryset.filter(status="OPEN")
    cerrados = 0
    for ticket in abiertos:
        exit_time = now()
        ticket.exit_time = exit_time
        ticket.status = "CLOSED"
        try:
            ticket.total_amount = ticket.calculate_total(checkout_time=exit_time)
        except ValueError:
            ticket.total_amount = None
        ticket.save(update_fields=["exit_time", "status", "total_amount"])
        cerrados += 1
    modeladmin.message_user(request, f"{cerrados} ticket(s) cerrado(s) correctamente.")


@admin.action(description="Reabrir tickets seleccionados")
def reabrir_tickets(modeladmin, request, queryset):
    reabiertos = queryset.filter(status__in=("CLOSED", "ANULADO")).update(
        status="OPEN", exit_time=None, total_amount=None, payment_method=None, shift=None,
        voided_at=None, voided_by=None, void_reason=None, void_note="", void_control=None,
    )
    modeladmin.message_user(request, f"{reabiertos} ticket(s) reabierto(s) correctamente.")


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = (
        'ticket_number', 'license_plate', 'vehicle_type', 'entry_time',
        'exit_time', 'status', 'total_amount', 'voided_at', 'voided_by', 'void_reason', 'id'
    )
    list_filter = ('status', 'vehicle_type', 'voided_by', 'void_reason')
    search_fields = ('id', 'license_plate')
    date_hierarchy = 'entry_time'
    actions = [cerrar_tickets, reabrir_tickets]


class TicketsAnuladosControlInline(admin.TabularInline):
    """Tickets que anuló este control general (#6). Solo lectura."""
    model = Ticket
    fk_name = 'void_control'
    verbose_name = "Ticket anulado"
    verbose_name_plural = "Tickets anulados por este control"
    fields = ('ticket_number', 'license_plate', 'entry_time', 'status', 'voided_at', 'voided_by')
    readonly_fields = fields
    extra = 0
    can_delete = False
    show_change_link = True

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ControlGeneral)
class ControlGeneralAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'created_by', 'total_abiertos', 'presentes', 'anulados')
    list_filter = ('created_by',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at', 'created_by', 'total_abiertos', 'presentes', 'anulados')
    inlines = [TicketsAnuladosControlInline]

    def has_add_permission(self, request):
        # Un control se registra solo desde la página /ticket/control/.
        return False

    def has_delete_permission(self, request, obj=None):
        # Borrarlo dejaría los tickets anulados sin su control (SET_NULL): se pierde la
        # trazabilidad. Sin permiso de borrar, Django tampoco ofrece la acción masiva.
        return False


@admin.register(AvisoPagoMP)
class AvisoPagoMPAdmin(admin.ModelAdmin):
    """Pagos de MP sobre tickets anulados o ya cobrados (#17). Se resuelven desde el
    panel del cajero (con nota); acá se consultan."""
    list_display = ('detectado_at', 'estado', 'motivo', 'ticket_number', 'monto', 'payment_id',
                    'resuelto_por', 'resuelto_at')
    list_filter = ('estado', 'motivo')
    search_fields = ('payment_id', 'ticket_number')
    date_hierarchy = 'detectado_at'
    # Solo lectura: resolverlo desde el panel deja la nota y la auditoría.
    readonly_fields = ('ticket', 'ticket_number', 'payment_id', 'monto', 'motivo', 'detectado_at',
                       'estado', 'resuelto_por', 'resuelto_at', 'nota')

    def has_add_permission(self, request):
        return False


@admin.register(PagoMPAplicado)
class PagoMPAplicadoAdmin(admin.ModelAdmin):
    """Pagos de MP que ya cerraron un ticket en el autocobro (#24). Solo consulta."""
    list_display = ('aplicado_at', 'ticket_number', 'monto', 'payment_id')
    search_fields = ('payment_id', 'ticket_number')
    date_hierarchy = 'aplicado_at'
    readonly_fields = ('payment_id', 'ticket', 'ticket_number', 'monto', 'aplicado_at')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Tariff)
class TariffAdmin(admin.ModelAdmin):
    list_display = (
        'vehicle_type', 'first_hour_rate', 'fraction_5min_rate',
        'half_day_enabled', 'half_day_rate', 'half_day_from_minutes',
        'full_day_from_minutes', 'daily_rate',
    )
    list_filter = ('vehicle_type', 'half_day_enabled')
    search_fields = ('vehicle_type__label',)


@admin.register(MasterCard)
class MasterCardAdmin(admin.ModelAdmin):
    list_display = ('rfid_uid', 'pedestal', 'label', 'is_active')
    list_filter = ('pedestal', 'is_active')
    search_fields = ('rfid_uid', 'label')


@admin.register(FrequentClient)
class FrequentClientAdmin(admin.ModelAdmin):
    list_display = (
        'full_name', 'license_plate', 'profile_type', 'vehicle_type', 'cochera', 'rfid_uid',
        'cuit', 'razon_social',
        'subscription_start', 'subscription_end', 'is_active', 'is_active_subscription', 'alta',
    )
    search_fields = ('full_name', 'license_plate', 'rfid_uid', 'cuit', 'razon_social')
    list_filter = ('profile_type', 'vehicle_type', 'is_active')
    list_select_related = ('vehicle_type', 'created_by')
    readonly_fields = ('is_active_subscription', 'alta')
    fieldsets = (
        (None, {'fields': ('full_name', 'license_plate', 'profile_type', 'vehicle_type', 'cochera', 'rfid_uid', 'is_active', 'monthly_amount')}),
        ('Datos fiscales (facturación)', {'fields': ('cuit', 'razon_social'), 'classes': ('collapse',)}),
        ('Suscripción', {'fields': ('subscription_start', 'subscription_end', 'is_active_subscription')}),
        ('Alta', {'fields': ('alta',)}),
    )

    @admin.display(description='Alta')
    def alta(self, obj):
        return obj.alta_texto() or 'Sin registrar'

    def save_model(self, request, obj, form, change):
        # Alta desde el admin: también queda registrado quién la hizo (#7).
        if not change and not obj.created_by_id:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(FrequentClientEvent)
class FrequentClientEventAdmin(admin.ModelAdmin):
    list_display = (
        'timestamp', 'event_type', 'license_plate', 'subscriber_name',
        'camera_name', 'subscription_status', 'is_success'
    )
    list_filter = ('event_type', 'camera_name', 'subscription_status', 'timestamp')
    search_fields = ('license_plate', 'subscriber_name', 'matched_plate')
    readonly_fields = ('timestamp', 'created_at', 'is_success', 'is_entry', 'direction')
    date_hierarchy = 'timestamp'

    def has_add_permission(self, request):
        # No permitir crear eventos manualmente
        return False
