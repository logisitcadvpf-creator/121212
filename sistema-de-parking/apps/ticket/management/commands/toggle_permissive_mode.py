"""
Comando para activar/desactivar el modo permisivo del pedestal de abonados.

Modo permisivo: abre barrera con cualquier lectura OCR sin validar contra DB
Modo normal: valida patente contra cache y DB de abonados

Uso:
    python manage.py toggle_permissive_mode on    # Activar modo permisivo
    python manage.py toggle_permissive_mode off   # Desactivar modo permisivo
    python manage.py toggle_permissive_mode       # Mostrar estado actual
"""

from django.core.management.base import BaseCommand
from core.redis_pool import get_redis


class Command(BaseCommand):
    help = 'Activa/desactiva el modo permisivo del pedestal de abonados'

    def add_arguments(self, parser):
        parser.add_argument(
            'action',
            nargs='?',
            type=str,
            choices=['on', 'off'],
            help='Acción: on (activar) o off (desactivar). Sin argumento muestra el estado actual.'
        )

    def handle(self, *args, **options):
        action = options.get('action')

        # Conectar a Redis (cliente reutilizado vía fábrica central)
        try:
            r = get_redis()
            r.ping()
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'Error conectando a Redis: {e}'))
            return

        key = 'pedestal_abonados:permissive_mode'

        # Si no hay argumento, mostrar estado actual
        if action is None:
            current = r.get(key)
            if current == '1':
                self.stdout.write(self.style.WARNING('⚠️  Modo permisivo: ACTIVADO'))
                self.stdout.write('   La barrera abre con cualquier lectura OCR sin validar abonado')
            else:
                self.stdout.write(self.style.SUCCESS('✓ Modo normal: ACTIVADO'))
                self.stdout.write('   La barrera valida patentes contra cache/DB de abonados')
            return

        # Activar/desactivar según acción
        if action == 'on':
            r.set(key, '1')
            self.stdout.write(self.style.WARNING('⚠️  Modo permisivo ACTIVADO'))
            self.stdout.write('   La barrera abrirá con cualquier lectura OCR')
            self.stdout.write('   Para desactivar: python manage.py toggle_permissive_mode off')
        else:  # off
            r.delete(key)
            self.stdout.write(self.style.SUCCESS('✓ Modo permisivo DESACTIVADO'))
            self.stdout.write('   La barrera validará patentes contra DB de abonados')
