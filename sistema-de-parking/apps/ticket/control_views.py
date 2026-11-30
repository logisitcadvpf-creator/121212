"""Control general (#6): página para tildar los tickets presentes y anular el resto."""
import json

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.urls import reverse
from django.utils.timezone import localtime
from django.views.generic import TemplateView
from view_breadcrumbs import BaseBreadcrumbMixin

from apps.home.views import IndexView
from apps.settings.models import puede_control_general
from apps.ticket.helpers.control_general import hacer_control_general, tickets_para_control


class ControlGeneralView(BaseBreadcrumbMixin, LoginRequiredMixin, TemplateView):
    """GET: lista de tickets abiertos para tildar. POST (JSON): {"mostrados": [ids],
    "presentes": [ids]} → anula los mostrados que siguen abiertos y no se tildaron.
    Solo con el permiso "Puede hacer el control general" (403 si no)."""
    template_name = "ticket/control/index.html"
    login_url = "login"
    parent_breadcrumb = IndexView
    crumbs = [("Control general", None)]

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not puede_control_general(request.user):
            raise PermissionDenied("No tenés permiso para hacer el control general.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["tickets"] = list(tickets_para_control())
        context["tolerancia_minutos"] = settings.SALIDA_TOLERANCIA_MINUTOS
        return context

    def post(self, request, *args, **kwargs):
        try:
            data = json.loads(request.body or b"{}")
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return JsonResponse({"success": False, "message": "Datos inválidos."}, status=400)
        try:
            resultado = hacer_control_general(
                request.user, data.get("mostrados"), data.get("presentes") or [], request=request
            )
        except ValueError as e:
            return JsonResponse({"success": False, "message": str(e)}, status=400)

        control = resultado["control"]
        return JsonResponse({
            "success": True,
            "control_id": control.pk,
            "fecha": localtime(control.created_at).strftime("%d/%m/%Y %H:%M"),
            "presentes": len(resultado["presentes"]),
            "anulados": [t.ticket_number for t in resultado["anulados"]],
            "no_anulables": [
                {"numero": n["numero"], "patente": n["patente"], "motivo": n["motivo"]}
                for n in resultado["no_anulables"]
            ],
            "ya_cerrados": resultado["ya_cerrados"],
            "inexistentes": resultado["inexistentes"],
            "panel_url": reverse("ticket.panel"),
        })
