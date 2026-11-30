"""Context processors de la app settings."""

from django.conf import settings

from .modules import get_active_module_keys


def active_modules(request):
    """Expone las claves de módulos activos a todos los templates como
    `active_modules` (set). Permite gatear cards/reportes/nav con
    `{% if 'lavadero' in active_modules %}`."""
    return {'active_modules': get_active_module_keys()}


def gratification_visibility(request):
    """Expone `hide_gratification` (bool) a todos los templates: True si el
    usuario actual tiene marcado ocultar el método de pago "Gratificación".
    Permite condicionar el selector de caja con `{% if not hide_gratification %}`."""
    from .models import user_hides_gratification
    return {'hide_gratification': user_hides_gratification(getattr(request, 'user', None))}


def app_version(request):
    """Expone la versión de la app (settings.APP_VERSION, fuente única en el
    archivo VERSION de la raíz) a todos los templates como `app_version`."""
    return {'app_version': getattr(settings, 'APP_VERSION', '')}


def barrier_pedestals(request):
    """Lista de barreras para los botones de control en la caja/sidebar.

    Uno por pedestal activo; los bidireccionales (con barrier_device_id_exit)
    aportan dos botones (entrada/salida). Cada entrada: {slug, label, direction}.
    Robusto: ante cualquier error devuelve lista vacía (no rompe el render).
    """
    if not getattr(request, 'user', None) or not request.user.is_authenticated:
        return {'barrier_pedestals': []}
    buttons = []
    try:
        from .models import Pedestal
        for ped in Pedestal.objects.filter(is_active=True).order_by('kind', 'name'):
            if ped.barrier_device_id_exit:
                buttons.append({'slug': ped.slug, 'label': f'{ped.name} (entrada)', 'direction': 'entry'})
                buttons.append({'slug': ped.slug, 'label': f'{ped.name} (salida)', 'direction': 'exit'})
            else:
                buttons.append({'slug': ped.slug, 'label': ped.name, 'direction': 'entry'})
    except Exception:
        return {'barrier_pedestals': []}
    return {'barrier_pedestals': buttons}
