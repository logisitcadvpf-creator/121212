from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0015_alter_ticket_payment_method'),
    ]

    operations = [
        migrations.AddField(
            model_name='frequentclient',
            name='cuit',
            field=models.CharField(
                blank=True, db_index=True, max_length=13, null=True,
                help_text='CUIT/CUIL del cliente (con o sin guiones, ej: 20-12345678-9)'
            ),
        ),
        migrations.AddField(
            model_name='frequentclient',
            name='razon_social',
            field=models.CharField(
                blank=True, max_length=200, null=True,
                help_text='Razón social o nombre fiscal. Puede cambiar sin afectar comprobantes ya emitidos.'
            ),
        ),
    ]
