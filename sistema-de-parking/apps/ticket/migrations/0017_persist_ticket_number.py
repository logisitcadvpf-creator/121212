from django.db import migrations, models


class Migration(migrations.Migration):
    """Persiste ticket_number como campo (antes era una @property derivada del id
    global). Numeración nueva T{AAMMDD}{NNNN} con secuencia que reinicia cada día,
    asignada en Ticket.save() vía TicketDailyCounter.

    La 2.0.0 arranca en una base limpia (otro parking), así que no se rellenan
    tickets viejos: el campo nace vacío y save() lo completa en cada alta.
    """

    dependencies = [
        ("ticket", "0016_frequentclient_cuit_razon_social"),
    ]

    operations = [
        migrations.CreateModel(
            name="TicketDailyCounter",
            fields=[
                ("day", models.DateField(primary_key=True, serialize=False)),
                ("value", models.PositiveIntegerField(default=0)),
            ],
        ),
        migrations.AddField(
            model_name="ticket",
            name="ticket_number",
            field=models.CharField(
                blank=True, db_index=True, editable=False, max_length=20,
                null=True, unique=True,
                help_text="Número de ticket T{AAMMDD}{secuencia diaria}. Se asigna al crear.",
            ),
        ),
    ]
