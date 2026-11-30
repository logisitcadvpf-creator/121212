from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0020_discount'),
    ]

    operations = [
        migrations.AddField(
            model_name='discount',
            name='kind',
            field=models.CharField(
                choices=[('PERCENT', 'Descuento (%)'), ('FIXED', 'Tarifa fija ($)')],
                default='PERCENT', max_length=10, verbose_name='Tipo'
            ),
        ),
        migrations.AddField(
            model_name='discount',
            name='amount',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=10, null=True,
                help_text='Solo para tarifa fija: importe que reemplaza el total.',
                verbose_name='Monto fijo'
            ),
        ),
        migrations.AlterField(
            model_name='discount',
            name='percent',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=5, null=True,
                help_text='Solo para descuento: porcentaje (0 a 100).',
                verbose_name='Porcentaje'
            ),
        ),
        migrations.AlterModelOptions(
            name='discount',
            options={
                'ordering': ['kind', 'label'],
                'verbose_name': 'Tarifa fija / Descuento',
                'verbose_name_plural': 'Tarifas fijas / Descuentos',
            },
        ),
    ]
