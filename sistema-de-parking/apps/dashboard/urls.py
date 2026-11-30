from django.urls import path
from .views import (
    DashboardView,
    ReportsHubView,
    DashboardKPIsView,
    DashboardRevenueChartView,
    DashboardRevenueDayDetailView,
    DashboardVehicleTypesView,
    DashboardClientTypesView,
    DashboardPaymentMethodsView,
    DashboardRevenueByVehicleView,
    DashboardOccupancyByHourView,
    DashboardStayDurationView,
    DashboardBillingSplitView,
    DashboardBillingTypesView,
    DashboardMonthExportView,
    TicketsAnuladosView,
)

urlpatterns = [
    path('', DashboardView.as_view(), name='dashboard'),
    path('reports/', ReportsHubView.as_view(), name='reports.index'),
    path('reports/anulados/', TicketsAnuladosView.as_view(), name='reports.anulados'),
    path('api/kpis/', DashboardKPIsView.as_view(), name='dashboard_kpis'),
    path('api/revenue-chart/', DashboardRevenueChartView.as_view(), name='dashboard_revenue_chart'),
    path('api/revenue-day-detail/', DashboardRevenueDayDetailView.as_view(), name='dashboard_revenue_day_detail'),
    path('api/vehicle-types/', DashboardVehicleTypesView.as_view(), name='dashboard_vehicle_types'),
    path('api/client-types/', DashboardClientTypesView.as_view(), name='dashboard_client_types'),
    # Reportes adicionales (operación + ingresos, últimos 7 días)
    path('api/payment-methods/', DashboardPaymentMethodsView.as_view(), name='dashboard_payment_methods'),
    path('api/revenue-by-vehicle/', DashboardRevenueByVehicleView.as_view(), name='dashboard_revenue_by_vehicle'),
    path('api/occupancy-by-hour/', DashboardOccupancyByHourView.as_view(), name='dashboard_occupancy_by_hour'),
    path('api/stay-duration/', DashboardStayDurationView.as_view(), name='dashboard_stay_duration'),
    # Facturación
    path('api/billing-split/', DashboardBillingSplitView.as_view(), name='dashboard_billing_split'),
    path('api/billing-types/', DashboardBillingTypesView.as_view(), name='dashboard_billing_types'),
    # Exportación consolidada (rango de fechas: día, rango, mes, hoy)
    path('api/export-month/', DashboardMonthExportView.as_view(), name='dashboard_export_month'),
]
