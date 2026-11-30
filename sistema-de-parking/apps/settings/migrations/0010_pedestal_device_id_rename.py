from django.db import migrations


# Renombrado de device_id de barrera a un esquema autodescriptivo (1:1 con el tipo).
# Se actualiza por slug y SOLO si la fila aun tiene el valor viejo, para no pisar
# ediciones manuales. Reversible.
#   (slug, campo, viejo, nuevo)
RENAMES = [
    ('entrada-hora', 'barrier_device_id',      'PEDESTAL_IO',              'PEDESTAL_ENTRADA_HORA'),
    ('salida-hora',  'barrier_device_id',      'PEDESTAL_ABONADOS_SALIDA', 'PEDESTAL_SALIDA_HORA'),
    ('abonados',     'barrier_device_id',      'PEDESTAL_ABONADOS_INGRESO', 'PEDESTAL_ABONADOS'),
    ('abonados',     'barrier_device_id_exit', 'PEDESTAL_ABONADOS_SALIDA', 'PEDESTAL_ABONADOS'),
]


def _apply(apps, mapping):
    Pedestal = apps.get_model('settings', 'Pedestal')
    for slug, field, src, dst in mapping:
        for ped in Pedestal.objects.filter(slug=slug, **{field: src}):
            setattr(ped, field, dst)
            ped.save(update_fields=[field])


def forwards(apps, schema_editor):
    _apply(apps, [(s, f, old, new) for (s, f, old, new) in RENAMES])


def backwards(apps, schema_editor):
    _apply(apps, [(s, f, new, old) for (s, f, old, new) in RENAMES])


class Migration(migrations.Migration):

    dependencies = [
        ('settings', '0009_systemmodule'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
