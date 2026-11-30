# Generated manually on 2026-03-19

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0009_add_frequent_client_event'),
    ]

    operations = [
        migrations.AddField(
            model_name='frequentclientevent',
            name='opened_by',
            field=models.CharField(
                choices=[
                    ('ocr', 'OCR automático'),
                    ('rfid_master', 'Tarjeta maestra'),
                    ('manual_button', 'Botón manual')
                ],
                default='ocr',
                help_text='Método de apertura de barrera',
                max_length=20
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
                    ('EXIT_MANUAL', 'Salida - Apertura manual')
                ],
                db_index=True,
                max_length=30
            ),
        ),
    ]
