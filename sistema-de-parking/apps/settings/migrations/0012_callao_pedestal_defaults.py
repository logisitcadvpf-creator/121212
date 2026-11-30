from django.db import migrations


# Layout 2.0: 2 entradas mixtas + 1 salida (reemplaza los defaults legacy).
LEGACY_SLUGS = ['entrada-hora', 'salida-hora', 'abonados']
LAYOUT = [
    dict(slug='entrada-1', name='Entrada 1', kind='ENTRADA_MIXTA',
         barrier_device_id='PEDESTAL_ENTRADA_1', printer_station_id='PEDESTAL_ENTRADA_1', is_default=True),
    dict(slug='entrada-2', name='Entrada 2', kind='ENTRADA_MIXTA',
         barrier_device_id='PEDESTAL_ENTRADA_2', printer_station_id='PEDESTAL_ENTRADA_2', is_default=False),
    dict(slug='salida', name='Salida', kind='SALIDA_HORA',
         barrier_device_id='PEDESTAL_SALIDA', is_default=True),
]


def forwards(apps, schema_editor):
    Pedestal = apps.get_model('settings', 'Pedestal')
    # Quitar los pedestales default legacy (auto-seedeados, no config real del cliente).
    Pedestal.objects.filter(slug__in=LEGACY_SLUGS).delete()
    # Sembrar los 3 del layout si faltan (idempotente).
    for d in LAYOUT:
        defaults = {k: v for k, v in d.items() if k != 'slug'}
        defaults['is_active'] = True
        Pedestal.objects.get_or_create(slug=d['slug'], defaults=defaults)


def backwards(apps, schema_editor):
    Pedestal = apps.get_model('settings', 'Pedestal')
    Pedestal.objects.filter(slug__in=[d['slug'] for d in LAYOUT]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('settings', '0011_pedestal_barrier_command_channel_and_more'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
