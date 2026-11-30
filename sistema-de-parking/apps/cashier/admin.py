from django.contrib import admin
from django.utils.html import format_html, format_html_join
from .models import WorkDay, Shift, CashCount, CashMovement


@admin.register(WorkDay)
class WorkDayAdmin(admin.ModelAdmin):
    list_display = ['date', 'status', 'opened_by', 'opened_at', 'closed_at', 'get_total_collected']
    list_filter = ['status', 'date']
    search_fields = ['date', 'opened_by__username']
    readonly_fields = ['opened_at', 'closed_at']

    fieldsets = (
        ('Información General', {
            'fields': ('date', 'status', 'initial_cash')
        }),
        ('Apertura', {
            'fields': ('opened_by', 'opened_at')
        }),
        ('Cierre', {
            'fields': ('closed_by', 'closed_at')
        }),
        ('Notas', {
            'fields': ('notes',)
        }),
    )


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'workday', 'cashier', 'shift_type', 'status',
        'opened_at', 'closed_at',
        'col_total_collected', 'col_expected_cash', 'col_total_tickets',
    ]
    list_filter = ['status', 'shift_type', 'workday__date']
    search_fields = ['cashier__username', 'cashier__first_name', 'cashier__last_name']
    readonly_fields = ['opened_at', 'closed_at', 'resumen_cierre']

    fieldsets = (
        ('Información General', {
            'fields': ('workday', 'cashier', 'shift_type', 'status', 'initial_cash')
        }),
        ('Horarios', {
            'fields': ('opened_at', 'closed_at')
        }),
        ('Resumen del turno (cierre)', {
            'fields': ('resumen_cierre',)
        }),
        ('Notas', {
            'fields': ('notes',)
        }),
    )

    # --- Columnas del listado ---------------------------------------------
    @admin.display(description='Total Recaudado')
    def col_total_collected(self, obj):
        return f"${obj.get_total_collected():,.2f}"

    @admin.display(description='Efectivo Esperado')
    def col_expected_cash(self, obj):
        return f"${obj.get_expected_cash():,.2f}"

    @admin.display(description='Tickets')
    def col_total_tickets(self, obj):
        return obj.get_total_tickets()

    # --- Desglose completo en la ficha del turno --------------------------
    @admin.display(description='Desglose')
    def resumen_cierre(self, obj):
        if obj.pk is None:
            return '—'

        # Desglose por método de pago (tickets + renovaciones + facturas − NC)
        revenue = obj.get_revenue_by_method()
        filas_metodo = format_html_join(
            '',
            '<tr><td style="padding:2px 16px 2px 0;">{}</td>'
            '<td style="padding:2px 0;text-align:right;">${}</td></tr>',
            ((label, f"{amount:,.2f}") for label, amount in revenue.items()),
        ) or format_html(
            '<tr><td colspan="2" style="color:#888;padding:2px 0;">Sin recaudación</td></tr>'
        )

        return format_html(
            '<table style="border-collapse:collapse;font-size:13px;">'
            '<tr><td style="padding:2px 16px 2px 0;">Efectivo Inicial</td>'
            '<td style="padding:2px 0;text-align:right;">${}</td></tr>'
            '<tr><td style="padding:2px 16px 2px 0;"><strong>Total Recaudado</strong></td>'
            '<td style="padding:2px 0;text-align:right;"><strong>${}</strong></td></tr>'
            '<tr><td style="padding:2px 16px 2px 0;"><strong>Efectivo Esperado</strong></td>'
            '<td style="padding:2px 0;text-align:right;"><strong>${}</strong></td></tr>'
            '<tr><td style="padding:2px 16px 2px 0;">Tickets Procesados</td>'
            '<td style="padding:2px 0;text-align:right;">{}</td></tr>'
            '<tr><td colspan="2" style="padding:8px 0 2px;"><strong>Desglose por método de pago</strong></td></tr>'
            '{}'
            '</table>',
            f"{obj.initial_cash:,.2f}",
            f"{obj.get_total_collected():,.2f}",
            f"{obj.get_expected_cash():,.2f}",
            obj.get_total_tickets(),
            filas_metodo,
        )


@admin.register(CashCount)
class CashCountAdmin(admin.ModelAdmin):
    list_display = ['id', 'shift', 'count_type', 'total_counted', 'expected_amount', 'difference', 'counted_at']
    list_filter = ['count_type', 'counted_at']
    search_fields = ['shift__cashier__username', 'counted_by__username']
    readonly_fields = ['counted_at', 'total_counted', 'difference']

    fieldsets = (
        ('Información General', {
            'fields': ('shift', 'count_type', 'counted_by', 'counted_at')
        }),
        ('Billetes', {
            'fields': ('bills_1000', 'bills_500', 'bills_200', 'bills_100', 'bills_50', 'bills_20', 'bills_10')
        }),
        ('Monedas', {
            'fields': ('coins',)
        }),
        ('Totales', {
            'fields': ('total_counted', 'expected_amount', 'difference')
        }),
        ('Observaciones', {
            'fields': ('notes',)
        }),
    )


@admin.register(CashMovement)
class CashMovementAdmin(admin.ModelAdmin):
    list_display = ['id', 'shift', 'movement_type', 'amount', 'description', 'created_at', 'created_by']
    list_filter = ['movement_type', 'created_at']
    search_fields = ['description', 'created_by__username', 'shift__cashier__username']
    readonly_fields = ['created_at']

    fieldsets = (
        ('Información General', {
            'fields': ('shift', 'movement_type', 'amount', 'description')
        }),
        ('Relaciones', {
            'fields': ('ticket',)
        }),
        ('Auditoría', {
            'fields': ('created_by', 'created_at')
        }),
        ('Notas', {
            'fields': ('notes',)
        }),
    )
