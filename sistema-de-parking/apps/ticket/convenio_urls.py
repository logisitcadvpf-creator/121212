"""URLs de la página del convenio (#11), montadas en /convenio/."""
from django.urls import path

from .convenio_views import ConvenioBuscarView, ConvenioMarcadosView, ConvenioView

urlpatterns = [
    path("", ConvenioView.as_view(), name="convenio"),
    path("buscar/", ConvenioBuscarView.as_view(), name="convenio-buscar"),
    path("marcados/", ConvenioMarcadosView.as_view(), name="convenio-marcados"),
]
