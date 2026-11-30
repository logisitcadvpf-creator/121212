from django.contrib import admin
from .models import Factura, FiscalConfig


@admin.register(Factura)
class FacturaAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'cbte_tipo', 'pv', 'number', 'total', 'payment_method', 'cae', 'date', 'cashier')
    list_filter = ('cbte_tipo', 'payment_method', 'date')
    search_fields = ('cae', 'doc_nro', 'customer_name', 'cashier__username')
    readonly_fields = ('date',)
    date_hierarchy = 'date'


@admin.register(FiscalConfig)
class FiscalConfigAdmin(admin.ModelAdmin):
    list_display = ('company_name', 'cuit', 'punto_venta', 'environment', 'mock_mode', 'updated_at')
