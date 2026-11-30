from django.db import migrations, models


class Migration(migrations.Migration):
    """Campos de contenido del ticket impreso en ParkingSettings, editables desde
    el panel /settings/ticket/ (encabezado, instrucciones, texto legal, pie y tipo
    de código QR/barcode/ninguno)."""

    dependencies = [
        ("settings", "0007_pedestal"),
    ]

    operations = [
        migrations.AddField(
            model_name="parkingsettings",
            name="ticket_header",
            field=models.CharField(
                blank=True, default="Bienvenidos a", max_length=60,
                help_text='Línea sobre el nombre del parking (ej. "Bienvenidos a").',
                verbose_name="Encabezado del ticket",
            ),
        ),
        migrations.AddField(
            model_name="parkingsettings",
            name="ticket_instructions",
            field=models.TextField(
                blank=True,
                default="ABONE SU TICKET ANTES DE RETIRAR\nEL VEHICULO, TOLERANCIA PARA\nSALIR LUEGO DE ABONAR 10 MINUTOS",
                help_text="Texto de instrucciones. Una línea por renglón.",
                verbose_name="Instrucciones del ticket",
            ),
        ),
        migrations.AddField(
            model_name="parkingsettings",
            name="ticket_legal_text",
            field=models.TextField(
                blank=True,
                default="La empresa no se responsabiliza\npor robo o dano de los vehiculos\nestacionados en la playa asi\ntampoco de los objetos dejados\nen los mismos",
                help_text="Texto legal al pie. Una línea por renglón.",
                verbose_name="Texto legal del ticket",
            ),
        ),
        migrations.AddField(
            model_name="parkingsettings",
            name="ticket_footer",
            field=models.CharField(
                blank=True, default="", max_length=60,
                help_text="Última línea destacada (ej. sitio web). Vacío = no se imprime.",
                verbose_name="Pie del ticket (web)",
            ),
        ),
        migrations.AddField(
            model_name="parkingsettings",
            name="ticket_code_type",
            field=models.CharField(
                choices=[("QR", "Código QR"), ("BARCODE", "Código de barras"), ("NONE", "Ninguno")],
                default="QR", max_length=10,
                help_text="Qué código imprimir para la salida: QR, código de barras o ninguno.",
                verbose_name="Código en el ticket",
            ),
        ),
    ]
