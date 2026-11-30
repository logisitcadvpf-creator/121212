"""
Página del convenio (#11): el personal de un convenio (ej. una universidad) marca tickets
con su descuento desde el celular. Solo usuarios con rol CONVENIO.

GET /convenio/                → la página
GET /convenio/buscar/?q=...   → tickets que coinciden (JSON)
GET /convenio/marcados/       → lo que este usuario marcó hoy (JSON)

El marcado va por POST a /api/ticket/convenio/mark/ y /unmark/ (apps/ticket/api/convenio.py).
"""
from django.http import JsonResponse
from django.urls import reverse
from django.views import View
from django.views.generic import TemplateView

from apps.settings.convenio import ConvenioRequeridoMixin
from apps.ticket.helpers.convenio import (
    buscar_tickets, descuento_del_convenio, error_de_descuento,
    marcados_hoy, ticket_para_convenio,
)


class ConvenioView(ConvenioRequeridoMixin, TemplateView):
    template_name = "ticket/convenio/index.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        discount = descuento_del_convenio(self.request.user)
        ctx["discount"] = discount
        ctx["error_descuento"] = error_de_descuento(discount)
        # Rutas relativas (sin http:// fijo): funciona igual detrás de un proxy HTTPS.
        ctx["convenio_config"] = {
            "discount_label": discount.label if discount else "",
            "urls": {
                "buscar": reverse("convenio-buscar"),
                "marcados": reverse("convenio-marcados"),
                "mark": reverse("convenio-mark"),
                "unmark": reverse("convenio-unmark"),
            },
        }
        return ctx


class ConvenioBuscarView(ConvenioRequeridoMixin, View):
    def get(self, request):
        discount = descuento_del_convenio(request.user)
        tickets, error = buscar_tickets(request.GET.get("q"))
        if error:
            return JsonResponse({"success": False, "message": error, "results": []}, status=400)
        results = [ticket_para_convenio(t, discount) for t in tickets]
        message = "" if results else "No se encontró ningún ticket con ese número."
        return JsonResponse({"success": True, "message": message, "results": results})


class ConvenioMarcadosView(ConvenioRequeridoMixin, View):
    def get(self, request):
        discount = descuento_del_convenio(request.user)
        results = [ticket_para_convenio(t, discount) for t in marcados_hoy(request.user)]
        return JsonResponse({"success": True, "results": results})
