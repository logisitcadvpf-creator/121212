# Generated manually on 2026-03-19

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0010_frequentclientevent_opened_by'),
    ]

    operations = [
        migrations.AlterField(
            model_name='frequentclientevent',
            name='license_plate',
            field=models.CharField(
                blank=True,
                db_index=True,
                max_length=20,
                null=True,
                help_text='Patente detectada (puede ser null en aperturas manuales)'
            ),
        ),
    ]
