# Limpieza Automática de Capturas del Pedestal

## ✅ Sistema Implementado

Se ha configurado una **tarea programada de Celery** para limpiar automáticamente las imágenes de capturas del pedestal de abonados que tengan más de 30 días.

---

## 📋 Configuración Actual

### Tarea: `cleanup_pedestal_captures`

**Ubicación**: `apps/ticket/tasks.py` (línea ~146)

**Programación**:
- ⏰ **Domingos a las 3:30 AM**
- 📅 **Retención**: 30 días (configurable)
- ⚙️ **Reintentos**: Hasta 3 intentos si falla

**Funcionamiento**:
1. Busca todos los archivos `.jpg` en el directorio `captures/`
2. Verifica la fecha de modificación de cada archivo
3. Elimina los archivos con más de 30 días de antigüedad
4. Registra estadísticas en los logs

---

## 🗂️ Archivos Modificados

### 1. `apps/ticket/tasks.py`
✅ **Nueva tarea agregada**: `cleanup_pedestal_captures()`

```python
@shared_task(
    name='apps.ticket.tasks.cleanup_pedestal_captures',
    bind=True,
    max_retries=3,
    default_retry_delay=300
)
def cleanup_pedestal_captures(self, retention_days=30):
    """
    Elimina capturas del pedestal de más de retention_days días
    """
```

### 2. `core/settings.py`
✅ **Nueva entrada en CELERY_BEAT_SCHEDULE**:

```python
'cleanup-pedestal-captures': {
    'task': 'apps.ticket.tasks.cleanup_pedestal_captures',
    'schedule': crontab(hour=3, minute=30, day_of_week=0),  # Domingos 3:30 AM
    'kwargs': {'retention_days': 30},
    'options': {
        'expires': 60 * 60,
    }
},
```

---

## 🚀 Cómo Usar

### Verificar que Celery esté Corriendo

```bash
# Ver workers activos
celery -A core inspect active

# Ver tareas programadas
celery -A core inspect scheduled
```

### Ejecutar Manualmente (Testing)

```python
# Desde shell de Django
python manage.py shell

from apps.ticket.tasks import cleanup_pedestal_captures

# Ejecutar inmediatamente (30 días por defecto)
result = cleanup_pedestal_captures.delay()

# O con custom retention_days
result = cleanup_pedestal_captures.delay(retention_days=7)

# Ver resultado
print(result.get())
```

**Resultado esperado**:
```python
{
    'status': 'success',
    'files_deleted': 15,
    'freed_space_mb': 2.3,
    'total_files': 50,
    'failed_deletions': 0,
    'retention_days': 30,
    'cutoff_date': '2026-02-17T03:30:00'
}
```

---

## 🎫 Fotos de tickets: `cleanup_old_ticket_images`

**Ubicación**: `apps/ticket/tasks.py` (la lógica está en `apps/ticket/helpers/limpieza_imagenes.py`, compartida con el comando manual).

**Programación**: domingos a las 3:00 AM.

**Retención**: la de `ImageCleanupSettings` (Configuración → Limpieza de imágenes): 7 o 30 días contados desde `exit_time` (hora del cobro o de la anulación). Si la limpieza está desactivada, no borra nada.

**Qué borra** de cada ticket CLOSED o ANULADO más viejo que la retención:

| Campo | Qué foto es | Carpeta |
|-------|-------------|---------|
| `entry_image` | Foto del OCR en la entrada | `media/tickets/entry_images/` |
| `entry_image_category` | Foto de la cámara de categoría en la entrada | `media/tickets/entry_images/` |
| `gate_exit_image` | Foto de la salida por la barrera | `media/tickets/exit_images/` |

- Borra el archivo del disco y deja el campo vacío. **El ticket y el resto de sus datos no se tocan** (número, montos, horarios, patente).
- Los tickets OPEN no se tocan nunca.
- Si un archivo ya no está en el disco, vacía el campo igual y sigue con el siguiente.
- Si una foto no se puede borrar, las otras del mismo ticket se borran igual y el fallo queda en el resultado.

**Resultado** (lo guarda Celery y queda en el log):

```python
{
    'status': 'success',
    'images_deleted': 6,
    'images_deleted_by_type': {'entry_image': 3, 'entry_image_category': 2, 'gate_exit_image': 1},
    'freed_space_mb': 1.4,
    'tickets_processed': 3,
    'failed_deletions': 0,
    'retention_days': 30,
    'cutoff_date': '2026-10-11T03:00:00'
}
```

En `ImageCleanupSettings`, `last_cleanup_count` y `total_cleaned` cuentan las fotos de los tres tipos.

**Comando manual** (hace exactamente lo mismo):

```bash
python manage.py cleanup_ticket_images --dry-run      # muestra cuántas borraría, por tipo, sin borrar
python manage.py cleanup_ticket_images                # borra
python manage.py cleanup_ticket_images --verbose      # detalle de cada ticket
python manage.py cleanup_ticket_images --force-days=60  # ignora la configuración
```

El resumen del comando informa el total y cuántas fotos de cada tipo borró (entrada OCR, categoría y salida).

---

## 📊 Sistema de Limpieza Completo

El proyecto ahora tiene **2 tareas de limpieza programadas**:

| Tarea | Horario | Retención | Qué Limpia |
|-------|---------|-----------|------------|
| **cleanup_old_ticket_images** | Domingos 3:00 AM | 7 o 30 días (`ImageCleanupSettings`) | Fotos de tickets cerrados y anulados: entrada OCR, categoría y salida por barrera (`media/tickets/`) |
| **cleanup_pedestal_captures** | Domingos 3:30 AM | 30 días (hardcoded) | Capturas del pedestal (`captures/*.jpg`) |

---

## ⚙️ Configuración Avanzada

### Cambiar Retención de Días

**Opción 1: En settings.py** (requiere reiniciar Celery)

```python
# core/settings.py
CELERY_BEAT_SCHEDULE = {
    'cleanup-pedestal-captures': {
        ...
        'kwargs': {'retention_days': 7},  # Cambiar a 7 días
    }
}
```

**Opción 2: En Django Admin** (con django-celery-beat)

1. Ir al admin: `/admin/django_celery_beat/periodictask/`
2. Buscar tarea: `cleanup-pedestal-captures`
3. Editar campo `Kwargs`: `{"retention_days": 7}`
4. Guardar (se aplica inmediatamente)

### Cambiar Horario

**En Django Admin**:
1. Ir a `/admin/django_celery_beat/periodictask/`
2. Buscar tarea: `cleanup-pedestal-captures`
3. Modificar `Crontab Schedule`
4. Ejemplo: Todos los días a medianoche:
   ```
   Minute: 0
   Hour: 0
   Day of week: * (asterisco)
   Day of month: *
   Month of year: *
   ```

---

## 📈 Monitoreo

### Ver Logs de Ejecución

```bash
# Logs de Celery worker
tail -f logs/celery_worker.log

# Logs de Django (si están configurados)
cat logs/app.log | grep "cleanup_pedestal_captures"
```

### Logs Esperados

```
[INFO] Iniciando limpieza de capturas del pedestal de abonados
[INFO] Eliminando capturas anteriores a: 2026-02-17 03:30:00
[DEBUG] Captura eliminada: 20260115_092448_XYZ234_entrada_abonado.jpg (152.34 KB)
[DEBUG] Captura eliminada: 20260116_103521_ABC123_salida_abonado.jpg (143.21 KB)
[INFO] Limpieza de capturas completada: 15 archivos eliminados, 2.3 MB liberados
```

### Estadísticas en Celery Flower

Si tienes Flower instalado:
```bash
celery -A core flower
```

Acceder a: `http://localhost:5555`

Ver tareas ejecutadas, éxitos, fallos, tiempos de ejecución, etc.

---

## 🔧 Troubleshooting

### La tarea no se ejecuta

**Verificar**:
1. ✅ Celery worker está corriendo
   ```bash
   celery -A core worker -l info
   ```

2. ✅ Celery beat está corriendo (programador de tareas)
   ```bash
   celery -A core beat -l info --scheduler django_celery_beat.schedulers:DatabaseScheduler
   ```

3. ✅ La tarea está registrada
   ```bash
   celery -A core inspect registered
   ```

### La tarea falla

**Revisar logs**:
```python
# En Django shell
from django_celery_results.models import TaskResult

# Ver últimas ejecuciones
TaskResult.objects.filter(
    task_name='apps.ticket.tasks.cleanup_pedestal_captures'
).order_by('-date_done')[:5]

# Ver detalles del último resultado
last = TaskResult.objects.filter(
    task_name='apps.ticket.tasks.cleanup_pedestal_captures'
).order_by('-date_done').first()

print(last.status)
print(last.result)
print(last.traceback)
```

### Directorio captures/ no existe

La tarea detecta esto automáticamente:
```python
{
    'status': 'skipped',
    'reason': 'Directorio de capturas no existe',
    'files_deleted': 0
}
```

**Solución**: El pedestal crea el directorio automáticamente al iniciar. Solo ocurre si nunca se ejecutó el pedestal.

---

## 🎯 Mejoras Futuras (Opcional)

### 1. Configuración en Admin Django

Crear modelo similar a `ImageCleanupSettings`:

```python
# apps/settings/models.py
class PedestalCaptureSettings(models.Model):
    retention_days = models.IntegerField(default=30)
    is_enabled = models.BooleanField(default=True)
    last_cleanup = models.DateTimeField(null=True, blank=True)
    last_cleanup_count = models.IntegerField(default=0)

    class Meta:
        verbose_name = 'Configuración de Limpieza de Capturas'
```

### 2. Notificaciones

Agregar notificación cuando la limpieza libera mucho espacio:

```python
if result['freed_space_mb'] > 100:  # Más de 100 MB
    send_notification_email(
        subject="Limpieza de capturas completada",
        message=f"Se liberaron {result['freed_space_mb']} MB"
    )
```

### 3. Compresión antes de Eliminar

En lugar de eliminar, comprimir a un archivo `.tar.gz` mensual:

```python
# Comprimir capturas del mes pasado
captures_2026_02.tar.gz
```

---

## ✅ Verificación Final

### Prueba Manual

```bash
# 1. Crear capturas de prueba antiguas
cd captures/
touch -t 202512010000 test_old_capture.jpg  # Diciembre 2025

# 2. Ejecutar tarea manualmente
python manage.py shell
>>> from apps.ticket.tasks import cleanup_pedestal_captures
>>> result = cleanup_pedestal_captures.delay(retention_days=30)
>>> print(result.get())

# 3. Verificar que se eliminó
ls -la captures/test_old_capture.jpg
# Debería dar "No such file"
```

---

## 📝 Resumen

✅ **Tarea de limpieza automática configurada**
✅ **Se ejecuta domingos a las 3:30 AM**
✅ **Elimina capturas de más de 30 días**
✅ **Logs detallados de cada ejecución**
✅ **Reintentos automáticos si falla**
✅ **Integrado con el sistema existente de Celery**

**No requiere intervención manual.** El sistema se encarga automáticamente de limpiar las capturas antiguas cada semana. 🎉
