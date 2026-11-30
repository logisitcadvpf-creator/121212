from django.urls import path
from .views import (
    BillingIndexView, BillingDataTablesView, FacturaPDFView,
    FiscalConfigView, UpdateFiscalConfigView,
)

urlpatterns = [
    path('',                      BillingIndexView.as_view(),       name='billing.index'),
    path('api/datatables/',       BillingDataTablesView.as_view(),  name='billing.datatables'),
    path('fiscal-config/',        FiscalConfigView.as_view(),       name='billing.fiscal_config'),
    path('fiscal-config/update/', UpdateFiscalConfigView.as_view(), name='billing.fiscal_config_update'),
    path('<int:pk>/pdf/',         FacturaPDFView.as_view(),         name='billing.pdf'),
]
