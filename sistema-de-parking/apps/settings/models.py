from django.db import models
from django.contrib.auth.models import User
from django.utils.timezone import now


class UserProfile(models.Model):
    """
    Perfil extendido de usuario con roles para el sistema de parking
    """
    ROLE_CHOICES = [
        ('ADMIN', 'Administrador'),
        ('CAJERO', 'Cajero'),
        ('CONVENIO', 'Convenio'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='CAJERO')
    hide_gratification = models.BooleanField(
        default=False,
        verbose_name='Ocultar gratificación',
        help_text='Si está activo, este usuario no ve el método de pago "Gratificación" '
                  'en ningún lado (caja, dashboard, reportes): ni al cerrar tickets ni en el '
                  'histórico, como si no existiera.'
    )
    # Permisos por usuario (se tildan en Configuración → Usuarios). El superusuario siempre puede.
    can_void_tickets = models.BooleanField(default=True, db_default=True, verbose_name='Puede anular tickets')
    can_general_control = models.BooleanField(default=True, db_default=True, verbose_name='Puede hacer control general')
    # Rol CONVENIO: descuento que este usuario pre-marca en los tickets (ej. una universidad).
    convenio_discount = models.ForeignKey(
        'ticket.Discount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='convenio_users', verbose_name='Descuento del convenio'
    )
    phone_number = models.CharField(max_length=15, blank=True, null=True)
    avatar = models.ImageField(upload_to='avatars/', blank=True, null=True)
    is_active = models.BooleanField(default=True)
    deleted_at = models.DateTimeField(null=True, blank=True, verbose_name='Fecha de eliminación')
    deleted_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='deleted_profiles',
        verbose_name='Eliminado por'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Perfil de Usuario'
        verbose_name_plural = 'Perfiles de Usuarios'
        permissions = [
            ('view_all_users', 'Puede ver todos los usuarios'),
            ('manage_users', 'Puede gestionar usuarios'),
            ('delete_users', 'Puede eliminar usuarios'),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.get_role_display()}"

    def is_admin(self):
        """Verifica si el usuario es administrador"""
        return self.role == 'ADMIN'

    def is_cajero(self):
        """Verifica si el usuario es cajero"""
        return self.role == 'CAJERO'

    def is_convenio(self):
        """Usuario de un convenio (ej. una universidad): solo pre-marca su descuento en tickets."""
        return self.role == 'CONVENIO'

    def soft_delete(self, deleted_by_user=None):
        """Realiza un soft delete del usuario"""
        self.is_active = False
        self.deleted_at = now()
        self.deleted_by = deleted_by_user
        self.user.is_active = False
        self.save()
        self.user.save()

    def restore(self):
        """Restaura un usuario eliminado"""
        self.is_active = True
        self.deleted_at = None
        self.deleted_by = None
        self.user.is_active = True
        self.save()
        self.user.save()


class HardwareDevice(models.Model):
    """
    Registro de dispositivos de hardware conectados al sistema
    Soporta múltiples dispositivos OCR, pedestales, impresoras, etc.
    """
    DEVICE_TYPES = [
        ('SENSOR', 'Sensor'),
        ('CAMERA', 'Cámara IP'),
        ('OCR', 'OCR/ANPR'),
        ('QR_READER', 'Lector QR'),
        ('PRINTER', 'Impresora'),
        ('BARRIER', 'Barrera'),
        ('DISPLAY', 'Display'),
        ('PEDESTAL', 'Pedestal/Kiosco'),
    ]

    STATUS_CHOICES = [
        ('ONLINE', 'En línea'),
        ('OFFLINE', 'Fuera de línea'),
        ('ERROR', 'Con error'),
        ('MAINTENANCE', 'En mantenimiento'),
    ]

    # Identificación única del dispositivo (clave bidireccional)
    device_id = models.SlugField(
        max_length=50,
        unique=True,
        verbose_name='ID del dispositivo',
        help_text='Identificador único usado para comunicación Redis (ej: ocr_entrada_01, pedestal_piso1)'
    )

    # Información básica
    name = models.CharField(max_length=100, verbose_name='Nombre')
    device_type = models.CharField(max_length=20, choices=DEVICE_TYPES, verbose_name='Tipo de dispositivo')
    ip_address = models.GenericIPAddressField(blank=True, null=True, verbose_name='Dirección IP')
    port = models.IntegerField(blank=True, null=True, verbose_name='Puerto')
    serial_number = models.CharField(max_length=100, blank=True, null=True, verbose_name='Número de serie')
    manufacturer = models.CharField(max_length=100, blank=True, null=True, verbose_name='Fabricante')
    model = models.CharField(max_length=100, blank=True, null=True, verbose_name='Modelo')
    location = models.CharField(max_length=200, blank=True, null=True, verbose_name='Ubicación')
    description = models.TextField(blank=True, null=True, verbose_name='Descripción')

    # Estado y monitoreo
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='OFFLINE', verbose_name='Estado')
    is_active = models.BooleanField(default=True, verbose_name='Activo')
    last_check = models.DateTimeField(default=now, verbose_name='Última verificación')
    last_heartbeat = models.DateTimeField(null=True, blank=True, verbose_name='Último heartbeat recibido')

    # Datos específicos del dispositivo (JSON flexible)
    device_data = models.JSONField(
        default=dict,
        blank=True,
        verbose_name='Datos del dispositivo',
        help_text='Datos específicos según tipo: estado de cámaras (OCR), nivel de papel (impresora), etc.'
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Campos legacy específicos (mantener por compatibilidad, deprecar gradualmente)
    camera_stream_url = models.URLField(blank=True, null=True, verbose_name='URL de stream (cámara)')
    ocr_confidence_threshold = models.FloatField(default=0.8, verbose_name='Umbral de confianza OCR')
    printer_paper_status = models.CharField(max_length=50, blank=True, null=True, verbose_name='Estado del papel')

    class Meta:
        verbose_name = 'Dispositivo de Hardware'
        verbose_name_plural = 'Dispositivos de Hardware'
        ordering = ['device_type', 'name']

    def __str__(self):
        return f"{self.get_device_type_display()} - {self.name}"

    def is_online(self):
        """Verifica si el dispositivo está en línea"""
        return self.status == 'ONLINE'

    def update_status(self, new_status):
        """Actualiza el estado del dispositivo"""
        self.status = new_status
        self.last_check = now()
        self.save(update_fields=['status', 'last_check'])

    def is_alive(self, timeout_seconds=10):
        """
        Verifica si el dispositivo está vivo basándose en el último heartbeat

        Args:
            timeout_seconds: Tiempo máximo sin heartbeat antes de considerar muerto

        Returns:
            bool: True si el último heartbeat fue hace menos de timeout_seconds
        """
        if not self.last_heartbeat:
            return False
        from django.utils.timezone import now
        time_since_heartbeat = (now() - self.last_heartbeat).total_seconds()
        return time_since_heartbeat < timeout_seconds

    def update_heartbeat(self, timestamp=None, device_data=None, status='ONLINE'):
        """
        Actualiza el heartbeat y datos del dispositivo

        Args:
            timestamp: Timestamp del heartbeat (si None, usa now())
            device_data: Datos específicos del dispositivo (dict)
            status: Nuevo estado del dispositivo
        """
        self.last_heartbeat = timestamp or now()
        self.status = status
        self.last_check = now()

        if device_data is not None:
            self.device_data = device_data

        self.save(update_fields=['last_heartbeat', 'status', 'last_check', 'device_data', 'updated_at'])

    @classmethod
    def get_by_device_id(cls, device_id):
        """
        Obtiene un dispositivo por su device_id

        Args:
            device_id: ID único del dispositivo

        Returns:
            HardwareDevice o None si no existe
        """
        try:
            return cls.objects.get(device_id=device_id)
        except cls.DoesNotExist:
            return None


class ParkingSettings(models.Model):
    """
    Configuraciones generales del parking (Singleton pattern)
    """
    # Información general
    parking_name = models.CharField(max_length=200, default='Mi Parking', verbose_name='Nombre del parking')
    parking_address = models.TextField(blank=True, null=True, verbose_name='Dirección')
    phone_number = models.CharField(max_length=15, blank=True, null=True, verbose_name='Teléfono')
    email = models.EmailField(blank=True, null=True, verbose_name='Email')

    # Configuración operativa
    total_spaces = models.IntegerField(default=100, verbose_name='Espacios totales')
    opening_time = models.TimeField(blank=True, null=True, verbose_name='Hora de apertura')
    closing_time = models.TimeField(blank=True, null=True, verbose_name='Hora de cierre')
    operates_24_7 = models.BooleanField(default=True, verbose_name='Opera 24/7')

    # Configuración de tickets
    ticket_prefix = models.CharField(max_length=10, default='PKG', verbose_name='Prefijo de tickets')
    auto_print_ticket = models.BooleanField(default=True, verbose_name='Imprimir ticket automáticamente')
    send_email_receipt = models.BooleanField(default=False, verbose_name='Enviar recibo por email')

    # Contenido del ticket impreso (ESC/POS) — editable por parking, sin tocar código
    TICKET_CODE_QR = 'QR'
    TICKET_CODE_BARCODE = 'BARCODE'
    TICKET_CODE_NONE = 'NONE'
    TICKET_CODE_CHOICES = [
        (TICKET_CODE_QR, 'Código QR'),
        (TICKET_CODE_BARCODE, 'Código de barras'),
        (TICKET_CODE_NONE, 'Ninguno'),
    ]
    ticket_header = models.CharField(
        max_length=60, default='Bienvenidos a', blank=True,
        verbose_name='Encabezado del ticket',
        help_text='Línea sobre el nombre del parking (ej. "Bienvenidos a").'
    )
    ticket_instructions = models.TextField(
        blank=True,
        default='ABONE SU TICKET ANTES DE RETIRAR\nEL VEHICULO, TOLERANCIA PARA\nSALIR LUEGO DE ABONAR 15 MINUTOS',
        verbose_name='Instrucciones del ticket',
        help_text='Texto de instrucciones. Una línea por renglón.'
    )
    ticket_legal_text = models.TextField(
        blank=True,
        default='La empresa no se responsabiliza\npor robo o dano de los vehiculos\nestacionados en la playa asi\ntampoco de los objetos dejados\nen los mismos',
        verbose_name='Texto legal del ticket',
        help_text='Texto legal al pie. Una línea por renglón.'
    )
    ticket_footer = models.CharField(
        max_length=60, blank=True, default='',
        verbose_name='Pie del ticket (web)',
        help_text='Última línea destacada (ej. sitio web). Vacío = no se imprime.'
    )
    ticket_code_type = models.CharField(
        max_length=10, choices=TICKET_CODE_CHOICES, default=TICKET_CODE_QR,
        verbose_name='Código en el ticket',
        help_text='Qué código imprimir para la salida: QR, código de barras o ninguno.'
    )

    # Configuración de alertas
    alert_when_full = models.BooleanField(default=True, verbose_name='Alertar cuando esté lleno')
    alert_threshold = models.IntegerField(default=95, verbose_name='Umbral de alerta (%)')

    # Logo y branding
    logo = models.ImageField(upload_to='branding/', blank=True, null=True, verbose_name='Logo')

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Configuración del Parking'
        verbose_name_plural = 'Configuraciones del Parking'

    def __str__(self):
        return self.parking_name

    def save(self, *args, **kwargs):
        # Singleton pattern - solo una instancia
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        """Carga la configuración única del parking"""
        obj, created = cls.objects.get_or_create(pk=1)
        return obj


class OCRSystemStatus(models.Model):
    """
    Estado del sistema OCR externo (aplicación PyQt5)
    Solo guarda si está conectado y el último heartbeat
    """
    is_connected = models.BooleanField(default=False, verbose_name='¿Está conectado?')
    last_heartbeat = models.DateTimeField(null=True, blank=True, verbose_name='Último heartbeat')
    cameras_status = models.JSONField(default=dict, blank=True, verbose_name='Estado de cámaras')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Estado del Sistema OCR'
        verbose_name_plural = 'Estado del Sistema OCR'

    def __str__(self):
        status = "Conectado" if self.is_connected else "Desconectado"
        return f"Sistema OCR - {status}"

    def save(self, *args, **kwargs):
        # Singleton pattern - solo una instancia
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_status(cls):
        """Obtiene el estado actual del sistema OCR"""
        obj, created = cls.objects.get_or_create(pk=1)
        return obj

    def is_alive(self, timeout_seconds=10):
        """
        Verifica si el sistema está vivo basándose en el último heartbeat
        Retorna True si el último heartbeat fue hace menos de timeout_seconds
        """
        if not self.last_heartbeat:
            return False
        from django.utils.timezone import now
        time_since_heartbeat = (now() - self.last_heartbeat).total_seconds()
        return time_since_heartbeat < timeout_seconds


class ImageCleanupSettings(models.Model):
    """
    Configuración para la limpieza automática de imágenes de tickets cerrados
    Singleton pattern - solo una instancia
    """
    RETENTION_CHOICES = [
        (7, '7 días (1 semana)'),
        (30, '30 días (1 mes)'),
    ]

    retention_days = models.IntegerField(
        choices=RETENTION_CHOICES,
        default=30,
        verbose_name='Días de retención',
        help_text='Tiempo que se mantienen las fotos de tickets cerrados antes de ser eliminadas'
    )
    is_enabled = models.BooleanField(
        default=True,
        verbose_name='Limpieza activada',
        help_text='Activa o desactiva el proceso automático de limpieza de imágenes'
    )
    last_cleanup = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name='Última limpieza',
        help_text='Fecha y hora de la última ejecución del proceso de limpieza'
    )
    last_cleanup_count = models.IntegerField(
        default=0,
        verbose_name='Imágenes eliminadas (última ejecución)',
        help_text='Cantidad de imágenes eliminadas en la última ejecución'
    )
    total_cleaned = models.IntegerField(
        default=0,
        verbose_name='Total de imágenes eliminadas',
        help_text='Contador total de imágenes eliminadas desde el inicio'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Configuración de Limpieza de Imágenes'
        verbose_name_plural = 'Configuración de Limpieza de Imágenes'

    def __str__(self):
        status = "Activada" if self.is_enabled else "Desactivada"
        return f"Limpieza de Imágenes - {status} ({self.retention_days} días)"

    def save(self, *args, **kwargs):
        # Singleton pattern - solo una instancia
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        """Carga la configuración única de limpieza de imágenes"""
        obj, created = cls.objects.get_or_create(pk=1)
        return obj


class OCRCamera(models.Model):
    """
    Cámara del OCR registrada en el sistema.

    Se agregan/editan/borran libremente desde el panel (/settings/ocr/): la
    cantidad de cámaras depende del OCR conectado, no está fija. Cada cámara
    OPCIONALMENTE cumple un rol del flujo del parking (patente de entrada,
    categorización, entrada/salida de abonados) o ninguno (solo monitoreo).

    Los roles son fijos porque el código del parking los necesita como puntos de
    integración; las CÁMARAS son dinámicas. Si ningún registro activo cubre un rol,
    se usa el default de settings (OCR_CAMERA_*), así el sistema funciona sin
    configurar nada.

    Lo consume apps/ticket/ocr_enrichment.resolve_camera().
    """
    ROLE_NONE = ''
    ROLE_ENTRY_PLATE = 'ENTRY_PLATE'
    ROLE_ENTRY_CATEGORY = 'ENTRY_CATEGORY'
    ROLE_SUBSCRIBER_ENTRY = 'SUBSCRIBER_ENTRY'
    ROLE_SUBSCRIBER_EXIT = 'SUBSCRIBER_EXIT'

    ROLE_CHOICES = [
        (ROLE_NONE, 'Sin rol (solo monitoreo)'),
        (ROLE_ENTRY_PLATE, 'Patente — pedestal de entrada por hora'),
        (ROLE_ENTRY_CATEGORY, 'Categorización de vehículo'),
        (ROLE_SUBSCRIBER_ENTRY, 'Entrada de abonados'),
        (ROLE_SUBSCRIBER_EXIT, 'Salida de abonados'),
    ]

    # Solo los roles "reales" del flujo (excluye Sin rol) — para selectores y validación.
    FLOW_ROLES = [c for c in ROLE_CHOICES if c[0]]

    # Rol -> setting con el valor por defecto (fallback cuando no hay cámara asignada)
    _SETTINGS_KEY = {
        ROLE_ENTRY_PLATE: 'OCR_CAMERA_ENTRY_PLATE',
        ROLE_ENTRY_CATEGORY: 'OCR_CAMERA_ENTRY_CATEGORY',
        ROLE_SUBSCRIBER_ENTRY: 'OCR_CAMERA_SUBSCRIBER_ENTRY',
        ROLE_SUBSCRIBER_EXIT: 'OCR_CAMERA_SUBSCRIBER_EXIT',
    }

    name = models.CharField(
        max_length=100, unique=True, verbose_name='Nombre de la cámara',
        help_text='Nombre exacto tal como lo reporta el OCR (ej: "ocr 1").'
    )
    # La key del rol (catálogo OCRRole). Sin choices fijas: el set de roles es
    # dinámico (ver OCRRole). Vacío = sin rol (solo monitoreo).
    role = models.CharField(
        max_length=40, blank=True, default=ROLE_NONE,
        verbose_name='Rol en el parking',
        help_text='Key del rol del catálogo. Vacío = solo monitoreo.'
    )
    is_active = models.BooleanField(default=True, verbose_name='Activa')
    description = models.CharField(max_length=200, blank=True, verbose_name='Descripción')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Cámara OCR'
        verbose_name_plural = 'Cámaras OCR'
        ordering = ['name']

    def __str__(self):
        suffix = f" [{self.get_role_display()}]" if self.role else ''
        return f"{self.name}{suffix}"

    @classmethod
    def default_for(cls, role):
        """Cámara por defecto del rol (desde settings.OCR_CAMERA_*)."""
        from django.conf import settings
        return getattr(settings, cls._SETTINGS_KEY.get(role, ''), None)

    @classmethod
    def get_camera(cls, role):
        """
        Nombre de la cámara que cumple un rol: 1ª cámara activa con ese rol en BD →
        default de settings.

        Robusto: si la tabla aún no existe (sin migrar) o hay error de BD, cae al
        default de settings. Nunca rompe el flujo de creación de tickets.
        """
        try:
            cam = cls.objects.filter(role=role, is_active=True).first()
            if cam and cam.name.strip():
                return cam.name.strip()
        except Exception:
            pass
        return cls.default_for(role)


class OCRRole(models.Model):
    """
    Catálogo de roles del OCR (las "funciones" que una cámara puede cumplir).

    Editable desde el panel: se pueden renombrar, activar/desactivar, reordenar y
    AGREGAR roles propios. Provee las opciones del selector de rol de cada cámara.

    Dos clases de rol:
      - **De sistema** (`is_system=True`): los 4 que el código del parking consulta
        de verdad (ENTRY_PLATE, ENTRY_CATEGORY, SUBSCRIBER_ENTRY, SUBSCRIBER_EXIT).
        No se borran y su `key` es inmutable; sí se puede editar label/activo/orden.
      - **Propios** (`is_system=False`): los agrega el usuario. Quedan disponibles
        para asignar a cámaras, pero NO tienen efecto en el flujo hasta que haya
        código que los consulte (vía ocr_enrichment.resolve_camera(key)).

    `key` es el identificador estable que guardan OCRCamera.role y el código.
    """
    # Roles cableados al código. La key DEBE coincidir con las constantes de
    # apps/ticket/ocr_enrichment.py y OCRCamera._SETTINGS_KEY.
    SYSTEM_ROLES = [
        ('ENTRY_PLATE', 'Patente — pedestal de entrada por hora'),
        ('ENTRY_CATEGORY', 'Categorización de vehículo'),
        ('SUBSCRIBER_ENTRY', 'Entrada de abonados'),
        ('SUBSCRIBER_EXIT', 'Salida de abonados'),
    ]

    key = models.SlugField(
        max_length=40, unique=True, verbose_name='Key',
        help_text='Identificador estable usado por el código. No cambiar en roles de sistema.'
    )
    label = models.CharField(max_length=100, verbose_name='Nombre visible')
    description = models.CharField(max_length=200, blank=True, verbose_name='Descripción')
    is_active = models.BooleanField(default=True, verbose_name='Activo')
    is_system = models.BooleanField(default=False, verbose_name='De sistema')
    order = models.PositiveIntegerField(default=0, verbose_name='Orden')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Rol OCR'
        verbose_name_plural = 'Roles OCR'
        ordering = ['order', 'label']

    def __str__(self):
        return f"{self.label} ({self.key})" + (' [sistema]' if self.is_system else '')

    @classmethod
    def ensure_system_roles(cls):
        """Crea los roles de sistema si faltan (idempotente, NO pisa ediciones).

        Robusto: si la tabla no existe todavía (sin migrar), no rompe.
        """
        try:
            existing = set(cls.objects.values_list('key', flat=True))
            for order, (key, label) in enumerate(cls.SYSTEM_ROLES):
                if key not in existing:
                    cls.objects.create(key=key, label=label, is_system=True, is_active=True, order=order)
                else:
                    # Garantizar marca de sistema sin tocar label/activo editados
                    cls.objects.filter(key=key, is_system=False).update(is_system=True)
        except Exception:
            pass

    @classmethod
    def system_keys(cls):
        return [k for k, _ in cls.SYSTEM_ROLES]


class Pedestal(models.Model):
    """
    Instancia de un pedestal físico con su "cableado" (contratos) configurable.

    Permite tener N pedestales del mismo tipo (ej: 2 de entrada por hora), cada uno
    con su propio device_id de barrera, impresora y canales redis. La vista kiosk se
    identifica por `slug` en la URL (/entrada-por-hora/<slug>) y manda ese slug en cada
    llamada; el backend resuelve el pedestal por request (BD) → cambios aplican con
    un reload del navegador, sin reiniciar la app.

    Los canales redis se derivan del slug (pedestal:<slug>:*). El canal de comandos
    de barrera es compartido ('barrier:command') y se discrimina por device_id, que
    es el que filtra el controlador IO/Arduino (contrato con el hardware).
    """
    KIND_ENTRADA_HORA = 'ENTRADA_HORA'
    KIND_SALIDA_HORA = 'SALIDA_HORA'
    KIND_ABONADOS = 'ABONADOS_BIDIR'
    KIND_ENTRADA_MIXTA = 'ENTRADA_MIXTA'
    KIND_CHOICES = [
        (KIND_ENTRADA_HORA, 'Entrada por hora (emite e imprime ticket)'),
        (KIND_SALIDA_HORA, 'Salida por hora (lee ticket QR/barcode)'),
        (KIND_ABONADOS, 'Abonados (bidireccional)'),
        (KIND_ENTRADA_MIXTA, 'Entrada mixta (ticket por hora + abonados)'),
    ]

    BARRIER_COMMAND_CHANNEL = 'barrier:command'  # compartido; discrimina por device_id

    slug = models.SlugField(
        max_length=50, unique=True, verbose_name='Slug (URL)',
        help_text='ID en la URL del kiosk (ej: entrada-hora-1). Cada dispositivo abre /<vista>/<slug>.'
    )
    name = models.CharField(max_length=100, verbose_name='Nombre')
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, verbose_name='Tipo')
    is_active = models.BooleanField(default=True, verbose_name='Activo')
    is_default = models.BooleanField(
        default=False, verbose_name='Por defecto',
        help_text='Pedestal usado cuando la URL no trae slug. Uno por tipo.'
    )

    # ── Barrera ──
    barrier_device_id = models.CharField(
        max_length=50, verbose_name='device_id de barrera',
        help_text='ID que filtra el controlador IO en barrier:command (ej: PEDESTAL_ENTRADA_HORA).'
    )
    barrier_device_id_exit = models.CharField(
        max_length=50, blank=True, verbose_name='device_id de barrera (salida)',
        help_text='Solo bidireccional: device_id de la barrera de salida.'
    )
    barrier_relay = models.CharField(max_length=10, default='R1', verbose_name='Relay')
    barrier_command_channel = models.CharField(
        max_length=50, default=BARRIER_COMMAND_CHANNEL, verbose_name='Canal Redis de barrera',
        help_text='Canal pub/sub que escucha el controlador IO. Normalmente compartido '
                  '(barrier:command); discrimina por device_id. ⚠ debe coincidir con exa_io_minimal.py.'
    )

    # ── Impresora (solo entradas) ──
    printer_station_id = models.CharField(
        max_length=50, blank=True, verbose_name='station_id de impresora',
        help_text='Estación de impresión para rutear el ticket (solo entradas). '
                  '⚠ debe coincidir con printer_config.json del pedestal.'
    )

    # ── Cámaras OCR (por pedestal) ──
    camera_patente = models.CharField(
        max_length=100, blank=True, verbose_name='Cámara de patente',
        help_text='Cámara doble función: enriquece el ticket por hora y detecta abonados. '
                  '⚠ debe coincidir con el nombre que reporta el OCR.'
    )
    camera_categoria = models.CharField(
        max_length=100, blank=True, verbose_name='Cámara de categoría',
        help_text='Cámara de categorización/clasificación de vehículo (solo entradas). '
                  '⚠ debe coincidir con el nombre que reporta el OCR.'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    # Defaults del layout 2.0: 2 entradas mixtas + 1 salida (editables por form).
    DEFAULTS = [
        dict(slug='entrada-1', name='Entrada 1', kind=KIND_ENTRADA_MIXTA,
             barrier_device_id='PEDESTAL_ENTRADA_1', printer_station_id='PEDESTAL_ENTRADA_1',
             is_default=True),
        dict(slug='entrada-2', name='Entrada 2', kind=KIND_ENTRADA_MIXTA,
             barrier_device_id='PEDESTAL_ENTRADA_2', printer_station_id='PEDESTAL_ENTRADA_2'),
        dict(slug='salida', name='Salida', kind=KIND_SALIDA_HORA,
             barrier_device_id='PEDESTAL_SALIDA', is_default=True),
    ]

    class Meta:
        verbose_name = 'Pedestal'
        verbose_name_plural = 'Pedestales'
        ordering = ['kind', 'name']

    def __str__(self):
        return f"{self.name} [{self.slug}]"

    # ── Canales redis derivados del slug (per-instancia) ──
    @property
    def channel_events(self):
        return f'pedestal:{self.slug}:events'

    @property
    def channel_barrier_event(self):
        return f'pedestal:{self.slug}:barrier_event'

    @property
    def channel_latest_detection(self):
        return f'pedestal:{self.slug}:latest_detection'

    def as_config(self):
        """Config segura para inyectar en la página kiosk / consumir por la API."""
        return {
            'slug': self.slug,
            'name': self.name,
            'kind': self.kind,
            'barrier_device_id': self.barrier_device_id,
            'barrier_device_id_exit': self.barrier_device_id_exit,
            'barrier_relay': self.barrier_relay,
            'barrier_command_channel': self.barrier_command_channel,
            'printer_station_id': self.printer_station_id,
            'camera_patente': self.camera_patente,
            'camera_categoria': self.camera_categoria,
            'channel_events': self.channel_events,
            'channel_barrier_event': self.channel_barrier_event,
            'channel_latest_detection': self.channel_latest_detection,
        }

    @classmethod
    def ensure_defaults(cls):
        """Crea los pedestales por defecto si faltan (idempotente, NO pisa ediciones).

        Reproducen el cableado actual → instalaciones de un solo pedestal por tipo
        siguen andando igual. Robusto si la tabla no existe (sin migrar).
        """
        try:
            existing = set(cls.objects.values_list('slug', flat=True))
            for d in cls.DEFAULTS:
                if d['slug'] not in existing:
                    params = dict(d)
                    params.setdefault('is_default', False)
                    cls.objects.create(is_active=True, **params)
        except Exception:
            pass

    @classmethod
    def resolve(cls, slug=None, kind=None):
        """Resuelve un pedestal por slug; si no hay slug, el default del tipo.

        Robusto: ante cualquier error (tabla inexistente, no encontrado) devuelve
        None y el caller usa sus defaults hardcodeados. Nunca rompe el flujo.
        """
        try:
            if slug:
                return cls.objects.filter(slug=slug, is_active=True).first()
            if kind:
                return (cls.objects.filter(kind=kind, is_active=True, is_default=True).first()
                        or cls.objects.filter(kind=kind, is_active=True).first())
        except Exception:
            pass
        return None


class SystemModule(models.Model):
    """Módulos del sistema (feature flags).

    Los módulos BASE (is_core) están siempre activos y no se pueden apagar. Los
    OPCIONALES (ej. lavadero) los activa el ADMIN desde el panel de Django admin
    (superusuario) — NO desde el panel del operador que usa cada negocio. Cuando
    un módulo se desactiva, sus reportes / config / navegación dejan de mostrarse.
    """
    key = models.SlugField('Clave', max_length=40, unique=True)
    name = models.CharField('Nombre', max_length=80)
    description = models.CharField('Descripción', max_length=200, blank=True, default='')
    is_active = models.BooleanField('Activo', default=False)
    is_core = models.BooleanField('Módulo base', default=False,
                                  help_text='Los módulos base están siempre activos.')
    order = models.PositiveIntegerField('Orden', default=100)

    class Meta:
        ordering = ['order', 'name']
        verbose_name = 'Módulo del sistema'
        verbose_name_plural = 'Módulos del sistema'

    def __str__(self):
        state = 'core' if self.is_core else ('on' if self.is_active else 'off')
        return f"{self.name} ({state})"

    @property
    def enabled(self):
        return self.is_core or self.is_active

    # key, name, descripción, is_core, order
    DEFAULTS = [
        ('parking',  'Estacionamiento', 'Tickets, barreras y cobro (paquete base).', True, 10),
        ('reports',  'Reportes',        'Reportes e informes del sistema.',          True, 20),
        ('cashier',  'Caja',            'Turnos, arqueos y movimientos de caja.',     True, 30),
        ('billing',  'Facturación',     'Comprobantes fiscales AFIP.',                True, 40),
        ('lavadero', 'Lavadero',        'Módulo de lavadero (autónomo, opcional).',  False, 100),
    ]

    @classmethod
    def ensure_defaults(cls):
        """Siembra los módulos conocidos (idempotente). No pisa is_active del admin."""
        try:
            for key, name, desc, is_core, order in cls.DEFAULTS:
                obj, created = cls.objects.get_or_create(
                    key=key,
                    defaults={'name': name, 'description': desc, 'is_core': is_core,
                              'is_active': is_core, 'order': order},
                )
                if not created and obj.is_core != is_core:
                    obj.is_core = is_core
                    obj.save(update_fields=['is_core'])
        except Exception:
            pass


# Roles que pueden tener los permisos de anular y de control general. Cualquier
# otro rol (en especial CONVENIO) no los tiene aunque el tilde quede marcado.
ROLES_CON_PERMISOS_DE_CAJA = ('ADMIN', 'CAJERO')


def _permiso_de_perfil(user, campo):
    """Lee un permiso booleano del perfil. Superusuario: siempre. Anónimo: nunca.
    Un usuario sin perfil toma el valor por defecto del campo (True).
    Un rol que no sea ADMIN ni CAJERO (ej. CONVENIO): nunca, sin mirar el tilde."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    profile = getattr(user, 'profile', None)
    if profile is None:
        return UserProfile._meta.get_field(campo).default
    if profile.role not in ROLES_CON_PERMISOS_DE_CAJA:
        return False
    return bool(getattr(profile, campo))


def es_usuario_convenio(user):
    """True si el usuario tiene rol CONVENIO (ej. una universidad): solo puede usar /convenio/.

    El superusuario nunca queda restringido. Seguro ante anónimos y usuarios sin perfil."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return False
    try:
        profile = user.profile
    except UserProfile.DoesNotExist:
        return False
    return profile.role == 'CONVENIO'


def puede_anular(user):
    """True si el usuario puede anular tickets."""
    return _permiso_de_perfil(user, 'can_void_tickets')


def puede_control_general(user):
    """True si el usuario puede hacer el control general."""
    return _permiso_de_perfil(user, 'can_general_control')


def user_hides_gratification(user):
    """True si el usuario debe ocultar el método de pago "Gratificación".

    Seguro ante usuarios anónimos o sin perfil (devuelve False). Fuente única
    usada por caja, dashboard y el context processor."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    profile = getattr(user, 'profile', None)
    return bool(profile and profile.hide_gratification)
