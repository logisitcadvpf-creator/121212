"""
Comando de Django para limpiar imágenes de tickets cerrados antiguos.

Este comando elimina las fotos de tickets cerrados o anulados que superen el
tiempo de retención configurado en ImageCleanupSettings: foto de entrada (OCR),
foto de categoría y foto de salida por barrera. Libera espacio en disco sin
eliminar los registros de tickets. Hace lo mismo que la tarea de Celery
cleanup_old_ticket_images (la lógica está en helpers/limpieza_imagenes.py).

Uso:
    python manage.py cleanup_ticket_images
    python manage.py cleanup_ticket_images --dry-run  # Simular sin borrar
    python manage.py cleanup_ticket_images --force-days=60  # Sobrescribir configuración
"""

from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.settings.models import ImageCleanupSettings
from apps.ticket.helpers.limpieza_imagenes import (
    CAMPOS_FOTO, fecha_de_corte, limpiar_fotos_viejas, tickets_con_fotos_viejas,
)


class Command(BaseCommand):
    help = 'Limpia imágenes de tickets cerrados antiguos para liberar espacio en disco'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simula la limpieza sin eliminar realmente las imágenes'
        )
        parser.add_argument(
            '--force-days',
            type=int,
            default=None,
            help='Sobrescribe la configuración de retención con un número específico de días'
        )
        parser.add_argument(
            '--verbose',
            action='store_true',
            help='Muestra información detallada de cada imagen procesada'
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        force_days = options['force_days']
        verbose = options['verbose']

        # Cargar configuración
        cleanup_settings = ImageCleanupSettings.load()

        # Verificar si la limpieza está habilitada
        if not cleanup_settings.is_enabled and force_days is None:
            self.stdout.write(
                self.style.WARNING(
                    'La limpieza automática está deshabilitada en la configuración. '
                    'Usa --force-days para ejecutar de todos modos.'
                )
            )
            return

        # Determinar días de retención
        retention_days = force_days if force_days is not None else cleanup_settings.retention_days

        self.stdout.write('=' * 70)
        self.stdout.write(f'LIMPIEZA DE IMÁGENES DE TICKETS CERRADOS')
        self.stdout.write('=' * 70)
        self.stdout.write(f'Tiempo de retención: {retention_days} días')

        if dry_run:
            self.stdout.write(self.style.WARNING('MODO DRY-RUN: No se eliminarán imágenes realmente'))

        # Calcular fecha de corte
        cutoff_date = fecha_de_corte(retention_days)
        self.stdout.write(f'Buscando tickets cerrados o anulados antes de: {cutoff_date.strftime("%Y-%m-%d %H:%M:%S")}')
        self.stdout.write('')

        count = tickets_con_fotos_viejas(cutoff_date).count()

        if count == 0:
            self.stdout.write(self.style.SUCCESS('OK - No se encontraron imágenes antiguas para eliminar'))
            return

        self.stdout.write(f'Se encontraron {count} tickets con imágenes para limpiar')
        self.stdout.write('')

        muestra = []

        def al_procesar(ticket, antes, resumen):
            borradas = [nombre for campo, nombre in CAMPOS_FOTO
                        if resumen['por_tipo'][campo] > antes[campo]]
            if dry_run:
                if len(muestra) < 10:
                    muestra.append((ticket, borradas))
            elif verbose and borradas:
                self.stdout.write(f'  [OK] Ticket {ticket.ticket_number}: {", ".join(borradas)}')

        resumen = limpiar_fotos_viejas(retention_days, dry_run=dry_run, al_procesar=al_procesar)

        if not dry_run:
            deleted_images = resumen['total']

            # Actualizar estadísticas en la configuración
            cleanup_settings.last_cleanup = timezone.now()
            cleanup_settings.last_cleanup_count = deleted_images
            cleanup_settings.total_cleaned += deleted_images
            cleanup_settings.save()

            # Mostrar resumen
            self.stdout.write('')
            self.stdout.write('=' * 70)
            self.stdout.write(self.style.SUCCESS('LIMPIEZA COMPLETADA'))
            self.stdout.write('=' * 70)
            self.stdout.write(f'Imágenes eliminadas: {deleted_images}')
            self._por_tipo(resumen)
            self.stdout.write(f'Espacio liberado: {resumen["bytes"] / (1024 * 1024):.2f} MB')
            self.stdout.write(f'Tickets procesados: {resumen["tickets"]}')

            fallos = resumen['fallos']
            if fallos:
                self.stdout.write('')
                self.stdout.write(self.style.WARNING(f'Fallos: {len(fallos)}'))
                for f in fallos[:5]:
                    self.stdout.write(f'  - {f["ticket"]} ({f["campo"]}): {f["error"]}')
                if len(fallos) > 5:
                    self.stdout.write(f'  ... y {len(fallos) - 5} más')

            self.stdout.write('')
            self.stdout.write(f'Última ejecución registrada: {cleanup_settings.last_cleanup.strftime("%Y-%m-%d %H:%M:%S")}')
            self.stdout.write(f'Total histórico eliminado: {cleanup_settings.total_cleaned} imágenes')

        else:
            # Modo dry-run: mostrar información sin eliminar
            if muestra:
                self.stdout.write('Muestra de tickets a procesar:')
                for ticket, borradas in muestra:
                    self.stdout.write(
                        f'  - {ticket.ticket_number} | Cerrado: {ticket.exit_time.strftime("%Y-%m-%d")} | '
                        f'{", ".join(borradas)}'
                    )
                if count > 10:
                    self.stdout.write(f'  ... y {count - 10} más')

            self.stdout.write('')
            self.stdout.write('=' * 70)
            self.stdout.write(self.style.WARNING('RESUMEN (DRY-RUN)'))
            self.stdout.write('=' * 70)
            self.stdout.write(f'Se eliminarían {resumen["total"]} imágenes')
            self._por_tipo(resumen)
            self.stdout.write(f'Espacio a liberar: ~{resumen["bytes"] / (1024 * 1024):.2f} MB')
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('Ejecuta sin --dry-run para realizar la limpieza'))

        self.stdout.write('')

    def _por_tipo(self, resumen):
        for campo, nombre in CAMPOS_FOTO:
            self.stdout.write(f'  - {nombre}: {resumen["por_tipo"][campo]}')
