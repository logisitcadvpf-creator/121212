from django.contrib import admin
from .models import UserProfile, HardwareDevice, ParkingSettings, OCRSystemStatus, ImageCleanupSettings, OCRCamera, OCRRole, Pedestal, SystemModule

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'phone_number', 'is_active', 'hide_gratification',
                    'can_void_tickets', 'can_general_control')
    list_filter = ('role', 'is_active', 'hide_gratification', 'can_void_tickets', 'can_general_control')
    list_editable = ('hide_gratification', 'can_void_tickets', 'can_general_control')
    search_fields = ('user__username', 'user__email', 'phone_number')


@admin.register(HardwareDevice)
class HardwareDeviceAdmin(admin.ModelAdmin):
    list_display = ('name', 'device_type', 'ip_address', 'is_active', 'last_check')
    list_filter = ('device_type', 'is_active')
    search_fields = ('name', 'ip_address', 'serial_number')
    readonly_fields = ('last_check',)


@admin.register(ParkingSettings)
class ParkingSettingsAdmin(admin.ModelAdmin):
    fieldsets = (
        ('Información General', {
            'fields': ('parking_name', 'parking_address', 'phone_number', 'email', 'logo')
        }),
        ('Configuración Operativa', {
            'fields': ('total_spaces', 'operates_24_7', 'opening_time', 'closing_time')
        }),
        ('Configuración de Tickets', {
            'fields': ('ticket_prefix', 'auto_print_ticket', 'send_email_receipt')
        }),
        ('Alertas', {
            'fields': ('alert_when_full', 'alert_threshold')
        }),
    )
    readonly_fields = ('updated_at',)


@admin.register(OCRSystemStatus)
class OCRSystemStatusAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'is_connected', 'last_heartbeat')
    readonly_fields = ('is_connected', 'last_heartbeat', 'cameras_status', 'created_at', 'updated_at')

    def has_add_permission(self, request):
        # Solo permitir una instancia (singleton)
        return not OCRSystemStatus.objects.exists()

    def has_delete_permission(self, request, obj=None):
        # No permitir eliminar la única instancia
        return False


@admin.register(OCRCamera)
class OCRCameraAdmin(admin.ModelAdmin):
    list_display = ('name', 'role', 'is_active', 'description', 'updated_at')
    list_filter = ('is_active', 'role')
    list_editable = ('role', 'is_active')
    search_fields = ('name', 'description')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(OCRRole)
class OCRRoleAdmin(admin.ModelAdmin):
    list_display = ('label', 'key', 'is_active', 'is_system', 'order', 'updated_at')
    list_filter = ('is_active', 'is_system')
    list_editable = ('is_active', 'order')
    search_fields = ('label', 'key', 'description')
    readonly_fields = ('created_at', 'updated_at')


@admin.register(Pedestal)
class PedestalAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'kind', 'is_active', 'is_default', 'barrier_device_id', 'printer_station_id', 'camera_patente', 'updated_at')
    list_filter = ('kind', 'is_active', 'is_default')
    list_editable = ('is_active', 'is_default')
    search_fields = ('name', 'slug', 'barrier_device_id', 'camera_patente', 'camera_categoria')
    prepopulated_fields = {'slug': ('name',)}
    readonly_fields = ('created_at', 'updated_at', 'channel_events', 'channel_barrier_event', 'channel_latest_detection')
    fieldsets = (
        ('Identidad', {
            'fields': ('name', 'slug', 'kind', 'is_active', 'is_default'),
        }),
        ('Barrera', {
            'fields': ('barrier_device_id', 'barrier_device_id_exit', 'barrier_relay', 'barrier_command_channel'),
            'description': 'El device_id debe coincidir con exa_io_config.json del pedestal físico.',
        }),
        ('Impresora (solo entradas)', {
            'fields': ('printer_station_id',),
            'description': 'El station_id debe coincidir con printer_config.json del pedestal.',
        }),
        ('Cámaras OCR', {
            'fields': ('camera_patente', 'camera_categoria'),
            'description': 'Los nombres deben coincidir con los que reporta el OCR.',
        }),
        ('Canales Redis (derivados del slug, solo lectura)', {
            'fields': ('channel_events', 'channel_barrier_event', 'channel_latest_detection'),
            'classes': ('collapse',),
        }),
        ('Auditoría', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',),
        }),
    )


@admin.register(SystemModule)
class SystemModuleAdmin(admin.ModelAdmin):
    """Panel ADMIN (superusuario) para activar/desactivar módulos opcionales.
    Separado del panel del operador. Los módulos base no se pueden apagar."""
    list_display = ('name', 'key', 'is_active', 'is_core', 'order')
    list_editable = ('is_active', 'order')
    list_filter = ('is_active', 'is_core')
    search_fields = ('key', 'name', 'description')

    def get_readonly_fields(self, request, obj=None):
        # La clave y el flag base no se editan; los base quedan siempre activos.
        ro = ['key', 'is_core']
        if obj and obj.is_core:
            ro.append('is_active')
        return ro

    def has_add_permission(self, request):
        # Los módulos se siembran por código (DEFAULTS); no se crean a mano.
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ImageCleanupSettings)
class ImageCleanupSettingsAdmin(admin.ModelAdmin):
    fieldsets = (
        ('Configuración de Retención', {
            'fields': ('is_enabled', 'retention_days'),
            'description': 'Configure el tiempo de retención de las fotos de tickets cerrados'
        }),
        ('Estadísticas', {
            'fields': ('last_cleanup', 'last_cleanup_count', 'total_cleaned'),
            'description': 'Información sobre las ejecuciones del proceso de limpieza'
        }),
    )
    readonly_fields = ('last_cleanup', 'last_cleanup_count', 'total_cleaned', 'created_at', 'updated_at')

    def has_add_permission(self, request):
        # Solo permitir una instancia (singleton)
        return not ImageCleanupSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        # No permitir eliminar la única instancia
        return False
