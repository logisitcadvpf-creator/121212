from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0012_frequentclientevent_new_event_types'),
    ]

    operations = [
        migrations.AddField(
            model_name='frequentclientevent',
            name='capture_image_secondary',
            field=models.ImageField(
                blank=True,
                null=True,
                upload_to='pedestal_captures/%Y/%m/%d/',
                help_text='Segunda cámara (cámara opuesta, solo en aperturas manuales)',
            ),
        ),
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
                    ('ENTRY_EXPIRED', 'Entrada con abono vencido - abre con aviso'),
                    ('EXIT_EXPIRED', 'Salida bloqueada - Abono vencido'),
                    ('EXIT_OPEN_TICKET_DENIED', 'Salida bloqueada - Ticket sin cerrar'),
                ],
                db_index=True,
                max_length=30,
            ),
        ),
    ]
