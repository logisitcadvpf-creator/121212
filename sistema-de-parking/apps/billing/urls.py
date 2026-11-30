from django.urls import path
from .views import (
    FacturaListCreateView, FacturaDetailView, FacturaReprintView,
    ClienteSearchView, NotaCreditoCreateView,
)

urlpatterns = [
    path('', FacturaListCreateView.as_view(), name='billing.list_create'),
    path('clientes/', ClienteSearchView.as_view(), name='billing.clientes'),
    path('<int:pk>/', FacturaDetailView.as_view(), name='billing.detail'),
    path('<int:pk>/reprint/', FacturaReprintView.as_view(), name='billing.reprint'),
    path('<int:pk>/nota-credito/', NotaCreditoCreateView.as_view(), name='billing.nota_credito'),
]
