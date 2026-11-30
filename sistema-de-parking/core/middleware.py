"""
Middleware personalizado para el proyecto
"""
import os
from django.conf import settings
from whitenoise.middleware import WhiteNoiseMiddleware
from whitenoise.string_utils import ensure_leading_trailing_slash


class WhiteNoiseMediaMiddleware(WhiteNoiseMiddleware):
    """
    Extiende WhiteNoise para servir archivos media además de archivos estáticos.
    Útil para producción sin necesidad de nginx u otro servidor web.
    """
    def __init__(self, get_response=None):
        super().__init__(get_response)
        # Agregar el directorio de media a los directorios que WhiteNoise sirve
        if hasattr(settings, 'MEDIA_ROOT') and settings.MEDIA_ROOT:
            media_root = str(settings.MEDIA_ROOT)
            media_url = ensure_leading_trailing_slash(settings.MEDIA_URL)

            # Agregar los archivos media
            self.add_files(media_root, prefix=media_url)

    def immutable_file_test(self, path, url):
        """
        Los archivos media no deben ser inmutables (pueden cambiar)
        Solo los archivos estáticos deben tener cache inmutable
        """
        if url.startswith(settings.MEDIA_URL):
            return False
        return super().immutable_file_test(path, url)
