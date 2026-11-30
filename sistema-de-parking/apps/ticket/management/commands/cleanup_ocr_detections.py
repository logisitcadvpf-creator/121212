"""
Comando de Django para limpiar detecciones OCR antiguas y liberar espacio en disco.

Uso:
    python manage.py cleanup_ocr_detections
    python manage.py cleanup_ocr_detections --days=30  # Personalizar días de antigüedad
"""

from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.ticket.models import OCRDetectionImage


class Command(BaseCommand):
    help = 'Limpia detecciones OCR antiguas para liberar espacio en disco'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=7,
            help='Número de días de antigüedad para considerar una detección como antigua (default: 7)'
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Simula la limpieza sin eliminar realmente los archivos'
        )

    def handle(self, *args, **options):
        days = options['days']
        dry_run = options['dry_run']

        self.stdout.write(f'Buscando detecciones OCR con más de {days} días de antigüedad...')

        if dry_run:
            self.stdout.write(self.style.WARNING('MODO DRY-RUN: No se eliminarán archivos realmente'))

        cutoff_date = timezone.now() - timezone.timedelta(days=days)
        old_detections = OCRDetectionImage.objects.filter(detection_timestamp__lt=cutoff_date)
        count = old_detections.count()

        if count == 0:
            self.stdout.write(self.style.SUCCESS('No se encontraron detecciones antiguas para eliminar'))
            return

        self.stdout.write(f'Se encontraron {count} detecciones antiguas')

        if not dry_run:
            # Eliminar archivos de imagen antes de borrar registros
            deleted_files = 0
            for detection in old_detections:
                if detection.image:
                    try:
                        detection.image.delete(save=False)
                        deleted_files += 1
                    except Exception as e:
                        self.stdout.write(
                            self.style.WARNING(f'Error al eliminar archivo {detection.image.name}: {str(e)}')
                        )

            # Eliminar registros de la base de datos
            old_detections.delete()

            self.stdout.write(
                self.style.SUCCESS(f'✓ Limpieza completada: {count} registros y {deleted_files} archivos eliminados')
            )
        else:
            # Mostrar información sin eliminar
            self.stdout.write(f'Se eliminarían {count} registros:')
            for detection in old_detections[:10]:  # Mostrar solo los primeros 10
                self.stdout.write(
                    f'  - {detection.license_plate} ({detection.detection_timestamp.strftime("%Y-%m-%d %H:%M")})'
                )
            if count > 10:
                self.stdout.write(f'  ... y {count - 10} más')

            self.stdout.write(self.style.WARNING('Ejecuta sin --dry-run para realizar la limpieza'))
