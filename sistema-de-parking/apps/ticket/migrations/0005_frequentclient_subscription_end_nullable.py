from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0004_add_cochera_rfid_to_frequentclient'),
    ]

    operations = [
        migrations.AlterField(
            model_name='frequentclient',
            name='subscription_end',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
