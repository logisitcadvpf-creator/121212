"""Archivos estáticos con versión en la dirección.

WhiteNoise los sirve como inmutables (los navegadores los guardan por años sin volver
a preguntar) y la dirección no cambiaba entre versiones, así que después de cada
actualización los navegadores seguían usando el JavaScript viejo. Con ?v=<fecha del
archivo>, cada vez que un archivo cambia su dirección también cambia y el navegador
lo pide de nuevo; mientras no cambie, sigue sirviéndose desde el caché.
"""
import os

from django.contrib.staticfiles.storage import StaticFilesStorage


class VersionedStaticFilesStorage(StaticFilesStorage):
    def url(self, name):
        url = super().url(name)
        try:
            version = int(os.path.getmtime(self.path(name)))
        except (OSError, ValueError, NotImplementedError):
            return url  # sin el archivo en STATIC_ROOT (por ejemplo en desarrollo) queda como antes
        return f"{url}{'&' if '?' in url else '?'}v={version}"
