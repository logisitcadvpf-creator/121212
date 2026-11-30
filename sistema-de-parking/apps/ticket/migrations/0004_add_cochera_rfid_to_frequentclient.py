from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('ticket', '0003_add_ticket_indexes'),
    ]

    operations = [
        migrations.AddField(
            model_name='frequentclient',
            name='cochera',
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='frequentclient',
            name='rfid_uid',
            field=models.CharField(blank=True, max_length=64, null=True, unique=True),
        ),
    ]
