# Pendientes - Sistema RFID Entrada Abonados

## ✅ Completado

- [x] API endpoint para procesar lectura RFID (`/api/ticket/rfid/subscriber-entry/`)
- [x] Interfaz HTML con captura automática de tarjetas
- [x] Integración con Redis para abrir barrera
- [x] Configuración de `exa_io_guif.py` documentada

---

## 📋 Tareas Pendientes

### 1. Validación de Abonados en Base de Datos

**Objetivo:** Verificar que la tarjeta RFID pertenezca a un abonado activo antes de abrir la barrera.

#### 1.1 Modificar modelo FrequentClient

**Archivo:** `apps/ticket/models.py`

Agregar campo para almacenar UID de tarjeta RFID:

```python
# En la clase FrequentClient, después de phone_number:
rfid_card_uid = models.CharField(
    max_length=50, null=True, blank=True, unique=True
)  # UID de la tarjeta RFID (opcional, único)
```

#### 1.2 Crear migración

```bash
cd C:\Users\Administrador\parking
python manage.py makemigrations ticket
python manage.py migrate
```

#### 1.3 Modificar API endpoint

**Archivo:** `apps/ticket/api/views.py`

En la función `process_rfid_subscriber_entry`, después de normalizar el UID (línea ~598), agregar validación:

```python
# Normalizar UID (mayúsculas, sin espacios)
rfid_uid = rfid_uid.replace(' ', '').upper().strip()

# AGREGAR VALIDACIÓN AQUÍ:
try:
    from apps.ticket.models import FrequentClient

    # Buscar abonado por UID de tarjeta
    client = FrequentClient.objects.get(rfid_card_uid=rfid_uid)

    # Verificar que la suscripción esté activa
    if not client.is_active_subscription():
        return Response({
            'error': 'Suscripción vencida',
            'message': 'Su suscripción ha vencido. Por favor, renuévela en recepción.',
            'client_name': client.full_name,
            'subscription_end': client.subscription_end.isoformat()
        }, status=status.HTTP_403_FORBIDDEN)

    # Suscripción activa - continuar con apertura
    client_name = client.full_name
    license_plate = client.license_plate

except FrequentClient.DoesNotExist:
    return Response({
        'error': 'Tarjeta no autorizada',
        'message': 'Esta tarjeta no está registrada. Consulte en recepción.',
        'rfid_uid': rfid_uid
    }, status=status.HTTP_404_NOT_FOUND)

# El resto del código continúa igual (abrir barrera)...
```

#### 1.4 Registrar eventos de entrada

Agregar logging de entradas de abonados para auditoría:

```python
# Después de abrir barrera exitosamente, agregar:
from apps.audit.models import AuditLog
from django.contrib.auth.models import User

try:
    sistema_user = User.objects.get(username='sistema_abonados')

    # Crear registro de entrada
    AuditLog.log_change(
        instance=client,
        user=sistema_user,
        action='ENTRY',
        changes={
            'rfid_uid': rfid_uid,
            'license_plate': license_plate,
            'entry_time': now().isoformat()
        },
        reason=f'Entrada de abonado vía RFID - {client_name}',
        request=None
    )
except Exception as e:
    print(f"⚠ Error registrando auditoría: {e}")
```

---

### 2. Configuración de Pedestal de Abonados

#### 2.1 Configurar exa_io_guif.py en el pedestal

**Ubicación:** PC del pedestal de entrada de abonados

1. Crear archivo `C:\parking_io\exa_io_config.json`:

```json
{
  "device_id": "PEDESTAL_ABONADOS_INGRESO",
  "serial_port": "COM5",
  "serial_baudrate": 9600,
  "redis_host": "192.168.1.100",
  "redis_port": 6379,
  "redis_password": "CAMBIAR_CLAVE",
  "redis_db": 1,
  "relay_count": 3,
  "autoconnect": true
}
```

2. Copiar `exa_io_guif.py` al pedestal
3. Ejecutar al iniciar el sistema:

```bash
python C:\parking_io\exa_io_guif.py
```

#### 2.2 Configurar inicio automático (Windows)

Crear archivo `iniciar_pedestal_abonados.bat`:

```batch
@echo off
cd C:\parking_io
python exa_io_guif.py
pause
```

Agregar acceso directo en:
- `C:\Users\[Usuario]\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup`

---

### 3. Administración de Tarjetas RFID

#### 3.1 Actualizar Admin de Django

**Archivo:** `apps/ticket/admin.py`

Modificar `FrequentClientAdmin` para incluir el campo RFID:

```python
class FrequentClientAdmin(admin.ModelAdmin):
    list_display = (
        'full_name', 'license_plate', 'rfid_card_uid', 'vehicle_type',
        'subscription_start', 'subscription_end', 'is_active', 'is_active_subscription'
    )
    search_fields = ('full_name', 'license_plate', 'rfid_card_uid')
    list_filter = ('vehicle_type', 'is_active')
    readonly_fields = ('is_active_subscription',)

    fieldsets = (
        ('Información del Cliente', {
            'fields': ('full_name', 'email', 'phone_number')
        }),
        ('Vehículo', {
            'fields': ('license_plate', 'vehicle_type')
        }),
        ('Tarjeta RFID', {
            'fields': ('rfid_card_uid',),
            'description': 'UID de la tarjeta RFID para acceso automático'
        }),
        ('Suscripción', {
            'fields': ('subscription_start', 'subscription_end', 'is_active')
        }),
    )
```

#### 3.2 Crear vista para registrar tarjetas

Crear vista en el panel para facilitar el registro de nuevas tarjetas:

1. Usuario acerca tarjeta al lector
2. Sistema captura UID
3. Se asocia con el cliente en la BD

---

### 4. Mejoras Opcionales

#### 4.1 Dashboard de entradas en tiempo real

- Mostrar últimas entradas de abonados
- Gráfico de uso por horario
- Alertas de suscripciones próximas a vencer

#### 4.2 Notificaciones por correo

Enviar email cuando:
- Suscripción próxima a vencer (7 días antes)
- Tarjeta no autorizada intenta acceder (seguridad)
- Primera entrada del mes (bienvenida)

#### 4.3 Modo sin conexión

- Cache local de tarjetas autorizadas
- Sincronización cuando se recupere conexión
- Logs locales de entradas

#### 4.4 Integración con cámaras

- Capturar foto del vehículo al entrar
- Asociar con el registro de entrada
- Verificación de patente vs. registrada

#### 4.5 Reporte de uso para abonados

- Portal web donde el abonado ve su historial
- Horarios de entrada/salida
- Estadísticas de uso mensual

---

## 🧪 Testing

### Checklist de pruebas

- [ ] Tarjeta registrada y activa → Abre barrera
- [ ] Tarjeta registrada y vencida → Rechaza con mensaje claro
- [ ] Tarjeta no registrada → Rechaza con mensaje claro
- [ ] Múltiples lecturas rápidas → No procesa duplicados
- [ ] Error de red/Redis → Muestra error sin crashes
- [ ] Logs se guardan correctamente en BD
- [ ] Interfaz se recupera después de error
- [ ] Auto-focus funciona después de cada lectura

---

## 📝 Notas Importantes

### Configuración del Lector RFID R20C-USB-14H

- **Modo:** Keyboard wedge (HID)
- **Formato de salida:** 14H (14 dígitos hexadecimales)
- **Enter automático:** Sí (configurable via software del fabricante)
- **Distancia de lectura:** 0-100mm
- **Frecuencia:** 13.56MHz (ISO14443A)

### Seguridad

- **No guardar UIDs en texto plano en logs públicos**
- **Considerar encriptación** para UIDs en base de datos (futuro)
- **Rate limiting** para evitar ataques de fuerza bruta
- **Alertas** si se detectan intentos repetidos fallidos

### Mantenimiento

- Revisar logs diariamente: `exa_io_debug.log`
- Backup semanal de base de datos de abonados
- Actualizar lista de tarjetas cuando se den de baja
- Limitar cantidad de intentos fallidos antes de bloquear temporalmente

---

## 🆘 Troubleshooting

### Barrera no abre

1. Verificar que `exa_io_guif.py` esté corriendo
2. Revisar conexión Redis (ping al servidor)
3. Verificar que `device_id` coincida: `PEDESTAL_ABONADOS_INGRESO`
4. Revisar puerto serial: `COM5`
5. Verificar logs en `exa_io_debug.log`

### Lector RFID no lee

1. Verificar conexión USB del lector
2. Probar en Notepad (debería escribir automáticamente)
3. Verificar auto-focus del campo oculto en HTML
4. Ver consola del navegador (F12) para errores JS

### Tarjeta no se reconoce

1. Verificar que el UID esté en la base de datos
2. Verificar que el campo `rfid_card_uid` coincida exactamente
3. Verificar que `is_active` sea `True`
4. Verificar fecha de `subscription_end`

---

**Última actualización:** 2026-01-09
