from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0011_alter_frequentclientevent_license_plate'),
    ]

    operations = [
        migrations.AlterField(
            model_name='frequentclientevent',
            name='event_type',
            field=models.CharField(
                choices=[
                    ('ENTRY_SUCCESS', 'Entrada exitosa'),
                    ('EXIT_SUCCESS', 'Salida exitosa'),
                    ('ENTRY_DENIED', 'Entrada denegada'),
                    ('EXIT_DENIED', 'Salida denegada'),
                    ('ENTRY_NO_SUBSCRIBER', 'Entrada - No es abonado'),
                    ('EXIT_NO_SUBSCRIBER', 'Salida - No es abonado'),
                    ('ENTRY_MANUAL', 'Entrada - Apertura manual'),
                    ('EXIT_MANUAL', 'Salida - Apertura manual'),
                    ('ENTRY_OPEN_TICKET', 'Entrada - Vehículo con ticket abierto'),
                    ('ENTRY_EXPIRED', 'Entrada denegada - Abono vencido'),
                ],
                db_index=True,
                max_length=30,
            ),
        ),
    ]
