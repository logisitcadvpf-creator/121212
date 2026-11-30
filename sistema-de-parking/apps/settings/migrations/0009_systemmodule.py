from django.db import migrations, models


def seed_modules(apps, schema_editor):
    SystemModule = apps.get_model('settings', 'SystemModule')
    defaults = [
        ('parking',  'Estacionamiento', 'Tickets, barreras y cobro (paquete base).', True, 10),
        ('reports',  'Reportes',        'Reportes e informes del sistema.',          True, 20),
        ('cashier',  'Caja',            'Turnos, arqueos y movimientos de caja.',     True, 30),
        ('billing',  'Facturación',     'Comprobantes fiscales AFIP.',                True, 40),
        ('lavadero', 'Lavadero',        'Módulo de lavadero (autónomo, opcional).',  False, 100),
    ]
    for key, name, desc, is_core, order in defaults:
        SystemModule.objects.get_or_create(
            key=key,
            defaults={'name': name, 'description': desc, 'is_core': is_core,
                      'is_active': is_core, 'order': order},
        )


class Migration(migrations.Migration):

    dependencies = [
        ("settings", "0008_parkingsettings_ticket_content"),
    ]

    operations = [
        migrations.CreateModel(
            name="SystemModule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.SlugField(max_length=40, unique=True, verbose_name="Clave")),
                ("name", models.CharField(max_length=80, verbose_name="Nombre")),
                ("description", models.CharField(blank=True, default="", max_length=200, verbose_name="Descripción")),
                ("is_active", models.BooleanField(default=False, verbose_name="Activo")),
                ("is_core", models.BooleanField(default=False, help_text="Los módulos base están siempre activos.", verbose_name="Módulo base")),
                ("order", models.PositiveIntegerField(default=100, verbose_name="Orden")),
            ],
            options={
                "verbose_name": "Módulo del sistema",
                "verbose_name_plural": "Módulos del sistema",
                "ordering": ["order", "name"],
            },
        ),
        migrations.RunPython(seed_modules, migrations.RunPython.noop),
    ]
