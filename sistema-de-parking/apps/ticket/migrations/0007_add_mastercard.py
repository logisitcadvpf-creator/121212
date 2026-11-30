from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0006_add_monthly_amount_to_frequentclient'),
    ]

    operations = [
        migrations.CreateModel(
            name='MasterCard',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('rfid_uid', models.CharField(max_length=64, unique=True)),
                ('pedestal', models.CharField(choices=[('ENTRADA_HORA', 'Entrada por hora'), ('ENTRADA_ABONADOS', 'Entrada abonados'), ('SALIDA', 'Salida')], max_length=30)),
                ('label', models.CharField(blank=True, max_length=100)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={
                'verbose_name': 'Tarjeta Maestra',
                'verbose_name_plural': 'Tarjetas Maestras',
            },
        ),
    ]
