"""Control general (#6): el playero recorre la playa con la lista de tickets abiertos,
tilda los que están físicamente y el resto se anula con la razón CONTROL_GENERAL.

La anulación de cada ticket la hace `ActionsTicket.anular_ticket` (misma lógica que
anular desde el panel, incluido el bloqueo por QR en curso). Acá solo se decide
QUÉ tickets se anulan y se registra el `ControlGeneral`.
"""
import logging

from django.db import transaction

from apps.ticket.helpers.actions_ticket import ActionsTicket
from apps.ticket.models import ControlGeneral, Ticket

logger = logging.getLogger(__name__)


def tickets_para_control():
    """Tickets abiertos que muestra la página del control, del más nuevo al más viejo."""
    return (
        Ticket.objects.filter(status="OPEN")
        .select_related("vehicle_type")
        .only("id", "ticket_number", "license_plate", "entry_time", "entry_image",
              "vehicle_type__label")
        .order_by("-entry_time", "-id")
    )


def _ids(valores):
    """Lista de ids enteros sin repetir. Lanza ValueError si algo no es un número."""
    if not isinstance(valores, (list, tuple)):
        raise ValueError("La lista de tickets no es válida.")
    ids = set()
    for v in valores:
        try:
            if isinstance(v, bool):
                raise TypeError
            ids.add(int(v))
        except (TypeError, ValueError):
            raise ValueError("La lista de tickets no es válida.")
    return ids


def hacer_control_general(user, mostrados, presentes, request=None):
    """Registra un control general y anula los tickets que faltan.

    - `mostrados`: ids que la página mostró al cargarse.
    - `presentes`: ids que el playero tildó como presentes.

    Solo se anulan los tickets que estaban en `mostrados`, siguen OPEN y no se
    tildaron. Un ticket creado después de cargar la página no está en `mostrados`
    y uno cobrado o anulado en el medio ya no está OPEN: ninguno se toca.

    Devuelve un dict con el control y el resumen:
    {"control": ControlGeneral, "presentes": [...], "anulados": [...],
     "no_anulables": [{"id","numero","patente","motivo"}], "ya_cerrados": int,
     "inexistentes": int}
    `ya_cerrados` cuenta los mostrados que existen pero ya no están OPEN (se cobraron
    o anularon en el medio); `inexistentes`, los ids que no son de ningún ticket.
    Lanza ValueError si las listas no son válidas.
    """
    mostrados = _ids(mostrados)
    presentes = _ids(presentes) & mostrados
    if not mostrados:
        raise ValueError("No hay tickets para controlar.")

    with transaction.atomic():
        # Se bloquean todos juntos (orden fijo) para que nadie los cobre ni anule
        # mientras se recorre la lista.
        abiertos = list(
            Ticket.objects.select_for_update()
            .filter(pk__in=mostrados, status="OPEN")
            .order_by("pk")
        )
        existentes = set(Ticket.objects.filter(pk__in=mostrados).values_list("pk", flat=True))
        en_plaza = [t for t in abiertos if t.pk in presentes]
        faltantes = [t for t in abiertos if t.pk not in presentes]

        control = ControlGeneral.objects.create(
            created_by=user if getattr(user, "is_authenticated", False) else None,
            total_abiertos=len(abiertos),
            presentes=len(en_plaza),
            anulados=0,
        )

        anulados, no_anulables = [], []
        for ticket in faltantes:
            resultado = ActionsTicket.anular_ticket(
                ticket, user, "CONTROL_GENERAL", control=control, request=request
            )
            if resultado.get("success"):
                anulados.append(ticket)
            else:
                motivo = resultado.get("message", "")
                if "QR en curso" in motivo:
                    motivo = "pago QR en curso"
                no_anulables.append({
                    "id": ticket.pk,
                    "numero": ticket.ticket_number,
                    "patente": ticket.license_plate or "",
                    "motivo": motivo,
                })

        if anulados:
            control.anulados = len(anulados)
            control.save(update_fields=["anulados"])

    logger.info(
        f"Control general {control.pk} por {getattr(user, 'username', '?')}: "
        f"{len(en_plaza)} presentes, {len(anulados)} anulados, {len(no_anulables)} no anulables"
    )
    return {
        "control": control,
        "presentes": en_plaza,
        "anulados": anulados,
        "no_anulables": no_anulables,
        "ya_cerrados": len(existentes) - len(abiertos),
        "inexistentes": len(mostrados) - len(existentes),
    }
