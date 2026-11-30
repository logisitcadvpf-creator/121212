import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0019_tariff_media_estadia'),
    ]

    operations = [
        migrations.CreateModel(
            name='Discount',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('label', models.CharField(max_length=50, unique=True, verbose_name='Identificador')),
                ('percent', models.DecimalField(decimal_places=2, help_text='Porcentaje de descuento (0 a 100).', max_digits=5, verbose_name='Porcentaje')),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={
                'verbose_name': 'Descuento',
                'verbose_name_plural': 'Descuentos',
                'ordering': ['label'],
            },
        ),
        migrations.AddField(
            model_name='ticket',
            name='discount_percent',
            field=models.DecimalField(blank=True, decimal_places=2, help_text='Snapshot del porcentaje aplicado al cerrar (el preset puede cambiar luego).', max_digits=5, null=True, verbose_name='Porcentaje de descuento'),
        ),
        migrations.AddField(
            model_name='ticket',
            name='discount',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='tickets', to='ticket.discount', verbose_name='Descuento aplicado'),
        ),
    ]
