"""
Feature flags por módulo del sistema.

Un módulo es un área funcional que puede estar activa o no en una instalación.
Los BASE (CORE_MODULE_KEYS) están siempre activos por código (no dependen de la
BD, así nunca se "apagan" por un error). Los OPCIONALES (ej. lavadero) se activan
desde el panel de Django admin (superusuario) vía el modelo SystemModule.

Uso:
    from apps.settings.modules import is_module_enabled
    if is_module_enabled('lavadero'):
        ...
En templates (vía context processor): {% if 'lavadero' in active_modules %}
"""

# Módulos base: siempre activos, definidos por código (no se pueden apagar).
CORE_MODULE_KEYS = {'parking', 'reports', 'cashier', 'billing'}


def is_module_enabled(key):
    """True si el módulo está activo. Core → siempre True. Opcional → según BD
    (fail-closed: si la BD no está disponible, el opcional se considera apagado)."""
    if key in CORE_MODULE_KEYS:
        return True
    try:
        from .models import SystemModule
        m = SystemModule.objects.filter(key=key).only('is_active', 'is_core').first()
        return bool(m and (m.is_core or m.is_active))
    except Exception:
        return False


def get_active_module_keys():
    """Conjunto de claves de módulos activos (core + opcionales activos en BD)."""
    keys = set(CORE_MODULE_KEYS)
    try:
        from .models import SystemModule
        rows = SystemModule.objects.filter(is_active=True).values_list('key', flat=True)
        keys.update(rows)
    except Exception:
        pass
    return keys
