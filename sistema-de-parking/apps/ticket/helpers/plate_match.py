"""
Comparación de una patente leída por el OCR contra patentes conocidas
(abonados, tickets) — "regla C".

Abre si la lectura es EXACTA, o si tiene el MISMO LARGO y difiere en UN SOLO
casillero (posición por posición). Si queda a un casillero de DOS patentes
distintas, no se puede saber cuál es: no hay match.

Reemplaza al parecido por porcentaje (SequenceMatcher >= 75%/80%), que no
distingue un error de lectura de otro auto con letras en común: XYZ984 abría
como XYZ804 (2 caracteres distintos) y ZZ504AN, un auto por hora, como ZZ504NK.
Se midió en sombra sobre datos reales (octubre 2026) antes de activarla.

PLATE_MATCH_RULE en el .env: 'C' (por defecto) o 'SIMILITUD' (regla anterior,
para volver atrás sin tocar código).
"""
from django.conf import settings


def rule_c_enabled():
    return str(getattr(settings, 'PLATE_MATCH_RULE', 'C')).strip().upper() != 'SIMILITUD'


def normalize(plate):
    return ''.join(c for c in (plate or '').upper() if c.isalnum())


def one_position_apart(a, b):
    """Mismo largo y un solo casillero distinto."""
    return len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 1


def match_plate(detected, candidates, key=lambda c: c):
    """Busca la lectura entre los candidatos con la regla C.

    Args:
        detected: patente leída.
        candidates: iterable de candidatos (patentes u objetos); `key` devuelve su patente.
            Si varios candidatos tienen la misma patente, se devuelve el primero.

    Returns:
        (candidato | None, similitud, motivo). Similitud 1.0 si es exacta y
        (n-1)/n si difiere en un casillero; motivo 'exacta', '1 posición
        distinta', 'ambigua: ...' o None si no hay nada parecido.
    """
    detected = normalize(detected)
    if not detected:
        return None, 0.0, None

    near = {}  # patente -> primer candidato con esa patente
    for candidate in candidates:
        plate = normalize(key(candidate))
        if not plate:
            continue
        if plate == detected:
            return candidate, 1.0, 'exacta'
        if plate not in near and one_position_apart(detected, plate):
            near[plate] = candidate

    if len(near) == 1:
        return next(iter(near.values())), (len(detected) - 1) / len(detected), '1 posición distinta'
    if len(near) > 1:
        return None, 0.0, f"ambigua: a 1 posición de {', '.join(sorted(near)[:4])}"
    return None, 0.0, None
