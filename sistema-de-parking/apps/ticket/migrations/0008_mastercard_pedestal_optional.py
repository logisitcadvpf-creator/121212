from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0007_add_mastercard'),
    ]

    operations = [
        migrations.AlterField(
            model_name='mastercard',
            name='pedestal',
            field=models.CharField(
                blank=True,
                choices=[('ENTRADA_HORA', 'Entrada por hora'), ('ENTRADA_ABONADOS', 'Entrada abonados'), ('SALIDA', 'Salida')],
                help_text='Dejar vacío para que abra todos los pedestales',
                max_length=30,
                null=True,
            ),
        ),
    ]
