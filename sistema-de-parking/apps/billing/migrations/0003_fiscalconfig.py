import apps.billing.models
from django.db import migrations, models


class Migration(migrations.Migration):
    """Singleton FiscalConfig: datos de negocio del emisor + certificados AFIP
    subidos por panel (storage privado fuera de MEDIA_ROOT)."""

    dependencies = [
        ("billing", "0002_add_imp_op_ex"),
    ]

    operations = [
        migrations.CreateModel(
            name="FiscalConfig",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("company_name", models.CharField(blank=True, default="", max_length=120, verbose_name="Razón social")),
                ("owner_name", models.CharField(blank=True, default="", max_length=120, verbose_name="Titular")),
                ("cuit", models.CharField(blank=True, default="", help_text="Solo números o con guiones.", max_length=13, verbose_name="CUIT")),
                ("ing_brutos", models.CharField(blank=True, default="", max_length=30, verbose_name="Ingresos Brutos")),
                ("address", models.CharField(blank=True, default="", max_length=160, verbose_name="Dirección")),
                ("city", models.CharField(blank=True, default="", max_length=80, verbose_name="Localidad")),
                ("start_date", models.CharField(blank=True, default="", help_text="Formato dd/mm/aaaa.", max_length=20, verbose_name="Inicio de actividades")),
                ("iva_condition", models.CharField(blank=True, default="IVA RESPONSABLE INSCRIPTO", max_length=60, verbose_name="Condición IVA")),
                ("punto_venta", models.PositiveIntegerField(default=1, verbose_name="Punto de venta")),
                ("environment", models.CharField(choices=[("homo", "Homologación (pruebas)"), ("prod", "Producción")], default="homo", max_length=4, verbose_name="Entorno AFIP")),
                ("mock_mode", models.BooleanField(default=False, help_text="Genera CAE ficticio para pruebas. No llama a AFIP.", verbose_name="Modo simulado (sin AFIP real)")),
                ("cert_file", models.FileField(blank=True, help_text="Archivo .crt / .pem emitido por AFIP.", null=True, storage=apps.billing.models.afip_certs_storage, upload_to="", verbose_name="Certificado AFIP")),
                ("key_file", models.FileField(blank=True, help_text="Archivo .key / .pem de la clave privada.", null=True, storage=apps.billing.models.afip_certs_storage, upload_to="", verbose_name="Clave privada AFIP")),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "verbose_name": "Configuración Fiscal",
                "verbose_name_plural": "Configuración Fiscal",
            },
        ),
    ]
