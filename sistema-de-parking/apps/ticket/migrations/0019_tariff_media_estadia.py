from django.db import migrations, models


def preserve_current_behavior(apps, schema_editor):
    """Las tarifas existentes deben seguir comportándose como hasta hoy: sin media
    estadía y con estadía completa a partir de las 5h (300 min). El default del
    campo (720 = 12h) aplica solo a tarifas nuevas."""
    Tariff = apps.get_model('ticket', 'Tariff')
    Tariff.objects.update(
        half_day_enabled=False,
        half_day_rate=None,
        half_day_from_minutes=None,
        full_day_from_minutes=300,
    )


def noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0018_alter_mastercard_pedestal'),
    ]

    operations = [
        migrations.AddField(
            model_name='tariff',
            name='half_day_enabled',
            field=models.BooleanField(default=False, help_text='Si está activo, se aplica el escalón de media estadía.'),
        ),
        migrations.AddField(
            model_name='tariff',
            name='half_day_rate',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Media estadía (Estadía 12hs). Solo se usa si media estadía está activa.', max_digits=15, null=True),
        ),
        migrations.AddField(
            model_name='tariff',
            name='half_day_from_minutes',
            field=models.PositiveIntegerField(blank=True, help_text='Minutos desde la entrada a partir de los cuales se cobra media estadía (ej. 200 = 3h20).', null=True),
        ),
        migrations.AddField(
            model_name='tariff',
            name='full_day_from_minutes',
            field=models.PositiveIntegerField(default=720, help_text='Minutos desde la entrada a partir de los cuales se cobra estadía completa (ej. 720 = 12h).'),
        ),
        migrations.AlterField(
            model_name='tariff',
            name='daily_rate',
            field=models.DecimalField(decimal_places=2, help_text='Estadía completa (Estadía 24hs).', max_digits=15),
        ),
        migrations.RunPython(preserve_current_behavior, noop),
    ]
