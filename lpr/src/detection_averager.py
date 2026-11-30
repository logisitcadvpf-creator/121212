"""
Promediado de lecturas (búfer) con vencimiento por silencio.

El búfer junta N lecturas seguidas de una cámara y publica la más repetida
("moda"). El problema que resuelve este módulo: antes el búfer no vencía nunca,
así que las lecturas que le sobraban a un auto quedaban guardadas y se
publicaban cuando llegaba EL SIGUIENTE. En una salida, eso abre la barrera con
la patente del auto anterior (visto en producción en octubre de 2026: tres autos
salieron con la lectura de un auto que se había ido minutos antes).

Regla nueva: si pasó más de `max_gap_seconds` desde la última lectura, lo que
quedaba en el búfer es de otro auto y se descarta antes de sumar la nueva.

Sin dependencias (ni Qt ni OpenCV) para poder probarlo solo.
"""
import time
from collections import Counter

DEFAULT_BUFFER_SIZE = 3
DEFAULT_MAX_GAP_SECONDS = 4.0
DEFAULT_MIN_VOTES = 1


def _as_int(value, default, minimum):
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


def _as_float(value, default, minimum):
    try:
        return max(minimum, float(value))
    except (TypeError, ValueError):
        return default


class DetectionAverager:
    """Búfer de lecturas de UNA cámara.

    add(text) devuelve la lectura a publicar cuando el búfer se llena, o None.
    """

    def __init__(self, buffer_size=DEFAULT_BUFFER_SIZE, max_gap_seconds=DEFAULT_MAX_GAP_SECONDS,
                 min_votes=DEFAULT_MIN_VOTES, clock=time.monotonic):
        self.buffer_size = _as_int(buffer_size, DEFAULT_BUFFER_SIZE, 1)
        # 0 = sin vencimiento (comportamiento anterior)
        self.max_gap_seconds = _as_float(max_gap_seconds, DEFAULT_MAX_GAP_SECONDS, 0.0)
        self.min_votes = min(_as_int(min_votes, DEFAULT_MIN_VOTES, 1), self.buffer_size)
        self._clock = clock
        self._items = []          # [(texto, t)]
        self.discarded_stale = 0  # lecturas descartadas por viejas (para el log)
        self.rejected_votes = 0   # búferes llenos sin los votos mínimos

    @classmethod
    def from_performance(cls, performance):
        performance = performance or {}
        return cls(
            buffer_size=performance.get('averaging_buffer_size', DEFAULT_BUFFER_SIZE),
            max_gap_seconds=performance.get('averaging_max_gap_seconds', DEFAULT_MAX_GAP_SECONDS),
            min_votes=performance.get('averaging_min_votes', DEFAULT_MIN_VOTES),
        )

    def __len__(self):
        return len(self._items)

    def clear(self):
        self._items = []

    def add(self, text):
        """Suma una lectura. Devuelve el texto ganador si el búfer se llenó; si no, None."""
        now = self._clock()
        if self._items and self.max_gap_seconds > 0 and now - self._items[-1][1] > self.max_gap_seconds:
            # Hubo silencio: lo guardado es de un auto que ya se fue.
            self.discarded_stale += len(self._items)
            self._items = []
        self._items.append((text, now))
        if len(self._items) < self.buffer_size:
            return None

        counts = Counter(t for t, _ in self._items)
        top = max(counts.values())
        # Ante empate gana la lectura MÁS RECIENTE (antes ganaba la más vieja,
        # que es justamente la que puede ser de otro auto).
        winner = next(t for t, _ in reversed(self._items) if counts[t] == top)
        self._items = []
        if top < self.min_votes:
            self.rejected_votes += 1
            return None
        return winner
