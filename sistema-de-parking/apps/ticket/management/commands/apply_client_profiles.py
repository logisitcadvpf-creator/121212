"""Aplica el perfil (propietario / cliente frecuente / autorizado) a los
FrequentClient existentes, a partir del JSON derivado del backup del sistema
anterior (ver scripts/export_perfiles_backup.py).

Uso:
    python manage.py apply_client_profiles                 # dry-run (no escribe)
    python manage.py apply_client_profiles --commit        # aplica los cambios
    python manage.py apply_client_profiles --json <ruta>   # JSON alternativo
"""
import json
import os

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from apps.ticket.models import FrequentClient

DEFAULT_JSON = os.path.join(settings.BASE_DIR, "scripts", "perfiles_clientes.json")
VALID = {c[0] for c in FrequentClient.PROFILE_CHOICES}


def norm(plate):
    return (plate or "").strip().upper().replace(" ", "")


class Command(BaseCommand):
    help = "Asigna profile_type a FrequentClient desde el JSON de perfiles del backup."

    def add_arguments(self, parser):
        parser.add_argument("--json", default=DEFAULT_JSON, help="Ruta al JSON de perfiles.")
        parser.add_argument("--commit", action="store_true", help="Escribe los cambios (por defecto es dry-run).")

    def handle(self, *args, **opts):
        path = opts["json"]
        if not os.path.exists(path):
            raise CommandError(f"No existe el JSON: {path}")

        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)

        # patente -> perfil
        perfil_por_patente = {}
        for rec in data:
            perfil = rec.get("profile_type")
            if perfil not in VALID:
                raise CommandError(f"Perfil inválido en JSON: {perfil!r}")
            perfil_por_patente[norm(rec["license_plate"])] = perfil

        commit = opts["commit"]
        updated = unchanged = not_found = 0
        por_perfil = {v: 0 for v in VALID}
        to_save = []

        clients = {norm(c.license_plate): c for c in FrequentClient.objects.all()}
        for plate, perfil in perfil_por_patente.items():
            client = clients.get(plate)
            if client is None:
                not_found += 1
                continue
            por_perfil[perfil] += 1
            if client.profile_type == perfil:
                unchanged += 1
            else:
                client.profile_type = perfil
                to_save.append(client)
                updated += 1

        if commit and to_save:
            FrequentClient.objects.bulk_update(to_save, ["profile_type"], batch_size=500)

        self.stdout.write(self.style.MIGRATE_HEADING("Perfiles de clientes"))
        self.stdout.write(f"  patentes en JSON        : {len(perfil_por_patente)}")
        self.stdout.write(f"  FrequentClient en base  : {len(clients)}")
        for v, n in sorted(por_perfil.items()):
            self.stdout.write(f"  -> {v:<12}: {n}")
        self.stdout.write(f"  a actualizar            : {updated}")
        self.stdout.write(f"  ya correctos            : {unchanged}")
        self.stdout.write(f"  en JSON sin match en base: {not_found}")
        if commit:
            self.stdout.write(self.style.SUCCESS(f"OK — {len(to_save)} registros actualizados."))
        else:
            self.stdout.write(self.style.WARNING("DRY-RUN — no se escribió nada. Reejecutá con --commit para aplicar."))
