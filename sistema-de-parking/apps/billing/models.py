import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()


# Storage PRIVADO para los certificados AFIP: carpeta fuera de MEDIA_ROOT/STATIC,
# así los archivos (incluida la clave privada) NO son accesibles por URL.
# Es un callable (no instancia) para que las migraciones serialicen la referencia
# y no hardcodeen una ruta absoluta por máquina.
def afip_certs_storage():
    return FileSystemStorage(
        location=getattr(settings, 'AFIP_CERTS_DIR', os.path.join(settings.BASE_DIR, 'afip', 'certs'))
    )


class FiscalConfig(models.Model):
    """Configuración fiscal del emisor (datos de negocio + certificados AFIP),
    editable por panel. Singleton (pk=1). Reemplaza la config por settings/.env
    para que armar el setup en cada máquina sea: cargar datos + subir cert/clave.
    """
    ENV_CHOICES = [
        ('homo', 'Homologación (pruebas)'),
        ('prod', 'Producción'),
    ]

    # — Datos de negocio (emisor) —
    company_name = models.CharField('Razón social', max_length=120, blank=True, default='')
    owner_name = models.CharField('Titular', max_length=120, blank=True, default='')
    cuit = models.CharField('CUIT', max_length=13, blank=True, default='', help_text='Solo números o con guiones.')
    ing_brutos = models.CharField('Ingresos Brutos', max_length=30, blank=True, default='')
    address = models.CharField('Dirección', max_length=160, blank=True, default='')
    city = models.CharField('Localidad', max_length=80, blank=True, default='')
    start_date = models.CharField('Inicio de actividades', max_length=20, blank=True, default='', help_text='Formato dd/mm/aaaa.')
    iva_condition = models.CharField('Condición IVA', max_length=60, blank=True, default='')

    # — Parámetros AFIP —
    # Vacío/None = "no configurado en el panel" → se usa el valor del .env (fallback).
    punto_venta = models.PositiveIntegerField('Punto de venta', null=True, blank=True, default=None,
                                              help_text='Vacío = usar el valor del .env (AFIP_PV).')
    environment = models.CharField('Entorno AFIP', max_length=4, choices=ENV_CHOICES, blank=True, default='',
                                   help_text='Vacío = usar el valor del .env (AFIP_ENV).')
    mock_mode = models.BooleanField('Modo simulado (sin AFIP real)', default=False,
                                    help_text='Genera CAE ficticio para pruebas. No llama a AFIP.')

    # — Certificados (storage privado, no servible por web) —
    cert_file = models.FileField('Certificado AFIP', storage=afip_certs_storage, upload_to='',
                                 blank=True, null=True, help_text='Archivo .crt / .pem emitido por AFIP.')
    key_file = models.FileField('Clave privada AFIP', storage=afip_certs_storage, upload_to='',
                                blank=True, null=True, help_text='Archivo .key / .pem de la clave privada.')

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Configuración Fiscal'
        verbose_name_plural = 'Configuración Fiscal'

    def __str__(self):
        return self.company_name or 'Configuración Fiscal'

    def save(self, *args, **kwargs):
        self.pk = 1  # Singleton
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


CBTE_TIPO_CHOICES = [
    (6,  'FACTURA B (Consumidor Final)'),
    (1,  'FACTURA A (Resp. Inscripto)'),
]

DOC_TIPO_CHOICES = [
    (99, 'Sin identificar / Consumidor Final'),
    (80, 'CUIT'),
    (86, 'CUIL'),
    (96, 'DNI'),
    (87, 'CDI'),
]

PAYMENT_METHOD_CHOICES = [
    ('EFECTIVO',    'Efectivo'),
    ('TARJETA',     'Tarjeta'),
    ('DEBITO',      'Débito'),
    ('MERCADOPAGO', 'MercadoPago'),
    ('OTRO',        'Otro'),
]

CBTE_TIPO_LABELS = {
    6:  'FACTURA B',
    1:  'FACTURA A',
    8:  'NOTA DE CRÉDITO B',
    3:  'NOTA DE CRÉDITO A',
}

# Nota de crédito que espeja cada tipo de factura (Factura A→NC A, Factura B→NC B).
NOTA_CREDITO_TIPO = {
    1: 3,   # Factura A → Nota de Crédito A
    6: 8,   # Factura B → Nota de Crédito B
}

# Tipos de comprobante que son notas de crédito (restan en los reportes de ingreso).
NC_CBTE_TIPOS = frozenset(NOTA_CREDITO_TIPO.values())   # {3, 8}

# Factura base a la que netea cada tipo (para reportes agrupados por tipo).
NC_BASE_TIPO = {1: 1, 3: 1, 6: 6, 8: 6}


class Factura(models.Model):
    # Vinculación opcional con ticket de parking
    ticket = models.ForeignKey(
        'ticket.Ticket',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='facturas',
    )

    # Turno de caja en que se emitió (para el arqueo/cierre del cajero). Nullable
    # porque una factura puede emitirse sin turno abierto (reimpresión, backoffice).
    shift = models.ForeignKey(
        'cashier.Shift',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='facturas',
        verbose_name='Turno',
    )

    # Renovación de abono: el abonado que renueva, como `ticket` para un estacionamiento.
    abonado = models.ForeignKey(
        'ticket.FrequentClient',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='facturas_abono',
    )
    # "Nombre (PATENTE)" al momento de renovar: el comprobante sigue diciendo de quién
    # fue aunque después se borre el cliente, igual que customer_name con el receptor.
    abono_de = models.CharField(max_length=300, blank=True, default='')

    # Emitido antes de existir abono_de: no se sabe de qué fue, así que se deduce del
    # texto, el receptor y el importe (ver conceptos.py). Los nuevos nunca se deducen.
    historico = models.BooleanField(default=False, editable=False)

    # Tipo de comprobante AFIP
    cbte_tipo = models.IntegerField(choices=CBTE_TIPO_CHOICES, default=6)
    pv = models.IntegerField()             # Punto de venta
    number = models.IntegerField()         # Número de comprobante (auto desde AFIP)

    # Receptor
    doc_tipo = models.IntegerField(choices=DOC_TIPO_CHOICES, default=99)
    doc_nro = models.CharField(max_length=20, default='0')
    customer_name = models.CharField(max_length=200, blank=True)

    # Importes
    total = models.DecimalField(max_digits=12, decimal_places=2)
    imp_neto = models.DecimalField(max_digits=12, decimal_places=2)
    imp_iva = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    imp_op_ex = models.DecimalField(max_digits=12, decimal_places=2, default=0)  # IVA Exento
    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHOD_CHOICES,
        default='EFECTIVO',
    )

    # Ítems: lista de {"description": str, "amount": str}
    items = models.JSONField(default=list)

    # Comprobante asociado: para notas de crédito, la factura original que anulan.
    comprobante_asociado = models.ForeignKey(
        'self',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='notas_credito',
        help_text='Factura original que anula esta nota de crédito.',
    )

    # CAE de AFIP
    cae = models.CharField(max_length=30, blank=True)
    cae_expiry = models.DateField(null=True, blank=True)
    afip_error = models.TextField(blank=True)

    # Auditoría
    date = models.DateTimeField(auto_now_add=True)
    cashier = models.ForeignKey(
        User,
        on_delete=models.PROTECT,
        related_name='facturas',
    )
    station_id = models.CharField(max_length=50, default='CAJA_01')

    class Meta:
        ordering = ['-date']
        indexes = [
            models.Index(fields=['date']),
            models.Index(fields=['cbte_tipo', 'pv', 'number']),
            models.Index(fields=['cae']),
        ]

    def __str__(self):
        label = CBTE_TIPO_LABELS.get(self.cbte_tipo, str(self.cbte_tipo))
        return f"{label} {self.pv:05d}-{self.number:08d}"

    @property
    def cbte_tipo_label(self):
        return CBTE_TIPO_LABELS.get(self.cbte_tipo, str(self.cbte_tipo))
