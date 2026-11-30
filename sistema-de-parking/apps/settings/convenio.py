"""
Aislamiento del rol CONVENIO (ej. personal de la Universidad de San Andrés).

Un usuario con rol CONVENIO solo puede usar la página /convenio/ y sus APIs
(/api/ticket/convenio/...). Todo lo demás (panel, caja, reportes, clientes,
configuración, APIs de tickets) le da 403 o lo manda a /convenio/.

Tres barreras:
- `ConvenioAislamientoMiddleware`: corta cualquier URL fuera de la lista blanca,
  sin depender de que cada vista tenga bien puestos sus permisos.
- `NoEsUsuarioConvenio`: permiso DRF por defecto (settings.REST_FRAMEWORK), por si
  una vista de DRF quedara alcanzable.
- `ConvenioRequeridoMixin` / `EsUsuarioConvenio`: la página y las APIs del
  convenio solo las usa un usuario CONVENIO.

Además, `_permiso_de_perfil` (apps/settings/models.py) niega anular y control
general a cualquier rol que no sea ADMIN o CAJERO (#18).
"""
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from rest_framework.permissions import BasePermission

MENSAJE_SIN_ACCESO = "Tu usuario de convenio solo puede usar la página del convenio."


def es_usuario_convenio(user):
    # Import tardío: este módulo lo carga DRF desde settings (DEFAULT_PERMISSION_CLASSES),
    # a veces antes de que estén listos los modelos.
    from apps.settings.models import es_usuario_convenio as _es
    return _es(user)


def _rutas_permitidas():
    """Prefijos de URL que un usuario CONVENIO puede usar."""
    rutas = [
        reverse("convenio"),            # /convenio/ y sus subrutas (búsqueda, marcados)
        reverse("convenio-mark"),       # /api/ticket/convenio/mark/
        reverse("convenio-unmark"),     # /api/ticket/convenio/unmark/
        reverse("logout"),
        reverse("login"),
    ]
    static_url = getattr(settings, "STATIC_URL", None)
    if static_url:
        rutas.append(static_url if static_url.startswith("/") else "/" + static_url)
    if settings.DEBUG:
        rutas.append("/__reload__/")
    return tuple(rutas)


def _espera_json(request):
    """True si el pedido es de una API/fetch (corresponde 403) y no una página."""
    if request.method not in ("GET", "HEAD"):
        return True
    path = request.path
    if path.startswith("/api") or "/api/" in path:
        return True
    if request.headers.get("x-requested-with") == "XMLHttpRequest":
        return True
    accept = request.headers.get("accept", "")
    return "application/json" in accept and "text/html" not in accept


class ConvenioAislamientoMiddleware:
    """Un usuario CONVENIO solo llega a /convenio/, sus APIs, login/logout y estáticos.

    Va después de AuthenticationMiddleware. Para los demás usuarios no hace nada.
    """

    def __init__(self, get_response):
        self.get_response = get_response
        self._rutas = None

    def __call__(self, request):
        user = getattr(request, "user", None)
        if es_usuario_convenio(user):
            if self._rutas is None:
                self._rutas = _rutas_permitidas()
            if not request.path.startswith(self._rutas):
                if _espera_json(request):
                    return JsonResponse({"detail": MENSAJE_SIN_ACCESO}, status=403)
                return redirect("convenio")
        return self.get_response(request)


class NoEsUsuarioConvenio(BasePermission):
    """Permiso DRF por defecto: ninguna API común atiende a un usuario CONVENIO."""
    message = MENSAJE_SIN_ACCESO

    def has_permission(self, request, view):
        return not es_usuario_convenio(request.user)


class EsUsuarioConvenio(BasePermission):
    """Solo usuarios con rol CONVENIO (las APIs de /api/ticket/convenio/)."""
    message = "Esta función es solo para usuarios de convenio."

    def has_permission(self, request, view):
        return es_usuario_convenio(request.user)


class ConvenioRequeridoMixin:
    """Para vistas de Django: login obligatorio y rol CONVENIO.

    Sin sesión → al login. Logueado sin rol CONVENIO → al inicio de siempre.
    """

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.contrib.auth.views import redirect_to_login
            return redirect_to_login(request.get_full_path(), reverse("login"))
        if not es_usuario_convenio(request.user):
            return redirect("index")
        return super().dispatch(request, *args, **kwargs)
