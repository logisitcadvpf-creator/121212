# Sistema de Logging y Ejecución en Producción

## Problema Resuelto

**Síntoma**: Al crear tickets desde `/pedestal`, la request se quedaba esperando indefinidamente. Presionar Ctrl+C una vez "destrababa" la request.

**Causa**: QuickEdit Mode en Windows. Cuando la consola tiene texto seleccionado (incluso accidentalmente con un clic), todos los procesos que escriben a stdout/stderr se bloquean.

**Solución**: Sistema de logging que escribe a archivos en lugar de consola.

---

## Scripts de Ejecución

### Para Desarrollo: `run_server.bat`
- Muestra logs en consola
- `DEBUG=True`
- Útil para debugging interactivo
- **⚠️ Puede bloquearse si haces clic en la consola**

### Para Producción: `run_server_production.bat` ⭐ **RECOMENDADO**
- Redirige todos los logs a archivos
- `DEBUG=False`
- **No se bloquea con QuickEdit**
- Optimizado para performance

### Alternativos (legacy):
- `run_server_log.bat`: Versión simple con redirección
- `run_server_noquickedit.bat`: Intenta deshabilitar QuickEdit

---

## Archivos de Log

Todos los logs se guardan en el directorio `logs/`:

| Archivo | Contenido | Rotación |
|---------|-----------|----------|
| `logs/errors.log` | Errores y excepciones (ERROR, CRITICAL) | 10 MB, 10 archivos |
| `logs/app.log` | Logs generales de la aplicación | 10 MB, 5 archivos |
| `logs/requests.log` | Requests HTTP (sin DataTable spam) | 10 MB, 3 archivos |
| `logs/pedestal.log` | Logs específicos del pedestal y Redis | 5 MB, 3 archivos |
| `logs/server.log` | Output completo del servidor (solo en producción) | Sin rotación automática |

### Rotación Automática

Los archivos rotan automáticamente cuando alcanzan el tamaño máximo:
- `errors.log` → `errors.log.1`, `errors.log.2`, etc.
- Se mantienen los últimos N backups configurados

---

## Configuración de Logging

### Niveles de Log

```
DEBUG    → Solo en desarrollo (todo)
INFO     → Información general
WARNING  → Advertencias (ej: Redis no disponible)
ERROR    → Errores manejables
CRITICAL → Errores críticos
```

### En Desarrollo (DEBUG=True)
- Logs van a **consola** y **archivos**
- Nivel: DEBUG (muestra todo)
- Útil para debugging

### En Producción (DEBUG=False)
- Logs van **solo a archivos**
- Nivel: INFO
- **Sin escrituras a consola** → sin bloqueos

---

## Uso del Logger en Código

### ❌ Antes (incorrecto):
```python
try:
    # operación
except Exception as e:
    print(f"⚠ Error: {e}")  # Bloquea en Windows
    import traceback
    traceback.print_exc()
```

### ✅ Después (correcto):
```python
import logging

logger = logging.getLogger('apps.home.pedestal')

try:
    # operación
except Exception as e:
    logger.warning(f"Error: {e}", exc_info=True)
    # exc_info=True incluye el traceback automáticamente
```

### Niveles según el caso:
```python
logger.debug("Detalles técnicos para debugging")
logger.info("Información general, flujo normal")
logger.warning("Algo anormal pero manejable")
logger.error("Error que afecta funcionalidad")
logger.critical("Error crítico, sistema comprometido")
```

---

## Monitoreo de Logs en Tiempo Real

### Ver logs en vivo (Windows PowerShell):
```powershell
# Errores
Get-Content logs\errors.log -Wait -Tail 50

# Aplicación
Get-Content logs\app.log -Wait -Tail 50

# Pedestal
Get-Content logs\pedestal.log -Wait -Tail 50

# Servidor (producción)
Get-Content logs\server.log -Wait -Tail 50
```

### Ver logs en vivo (Git Bash / WSL):
```bash
# Errores
tail -f logs/errors.log

# Aplicación
tail -f logs/app.log

# Pedestal
tail -f logs/pedestal.log
```

---

## Archivos Modificados

### 1. `core/settings.py`
- ✅ Configuración de logging optimizada
- ✅ En producción: sin escrituras a consola
- ✅ Nuevo logger específico: `apps.home.pedestal`

### 2. `apps/home/views.py`
- ✅ `print()` → `logger.warning()` / `logger.error()`
- ✅ Import de logging
- ✅ Logger: `apps.home.pedestal`

### 3. `apps/home/pedestal_redis_client.py`
- ✅ `print()` → `logger.warning()`
- ✅ Import de logging
- ✅ Logger: `apps.home.pedestal`
- ✅ `exc_info=True` para stacktraces

### 4. Scripts de ejecución
- ✅ `run_server.bat` → Desarrollo
- ✅ `run_server_production.bat` → **Producción (USAR ESTE)**

---

## Verificación

### 1. Verificar que no hay más `print()` en código crítico:
```bash
# Buscar print() restantes (excluir venv)
grep -r "print(" --include="*.py" --exclude-dir=".venv" .
```

### 2. Probar en producción:
```batch
run_server_production.bat
```

### 3. Crear ticket desde pedestal:
- Ir a `/pedestal`
- Crear un ticket
- **No debería bloquearse**
- Verificar logs: `logs\pedestal.log`

### 4. Monitorear logs:
```powershell
Get-Content logs\app.log -Wait -Tail 20
```

---

## Troubleshooting

### ¿El servidor sigue bloqueándose?

1. **Verificar que estás usando el script correcto:**
   ```batch
   run_server_production.bat
   ```

2. **Verificar variable de entorno:**
   ```batch
   echo %DEBUG%
   # Debe mostrar: False
   ```

3. **Verificar que no hay print() restantes:**
   ```bash
   grep -r "print(" apps/ --include="*.py"
   ```

4. **Verificar logs se están creando:**
   ```batch
   dir logs
   # Deben existir: errors.log, app.log, pedestal.log
   ```

### ¿No se generan logs?

1. Verificar permisos del directorio `logs/`
2. Verificar que existe: `mkdir logs`
3. Verificar `core/settings.py` → `LOGGING` configuración

### ¿Logs muy grandes?

Los archivos rotan automáticamente, pero si `server.log` crece mucho:
```batch
# Limpiar logs antiguos
del logs\server.log
```

O configurar rotación manual en el script de producción.

---

## Recomendaciones Finales

### ✅ Hacer:
- Usar `run_server_production.bat` en producción
- Monitorear `logs/errors.log` periódicamente
- Configurar alertas para logs críticos
- Usar `logger` en lugar de `print()` siempre

### ❌ No hacer:
- No usar `print()` en código nuevo
- No usar `run_server.bat` en producción
- No borrar logs sin verificar primero
- No deshabilitar logging para "mejorar performance"

---

## Performance

### Impacto del Logging:
- **Mínimo**: Escribir a archivo es muy rápido
- **Buffering**: Python usa buffer por defecto
- **Rotación**: Solo cuando se alcanza el límite

### Logging vs Print:
- `print()`: Bloquea en Windows con QuickEdit
- `logger`: Nunca bloquea, más rápido, más profesional

---

## Contacto

Si encuentras problemas con el sistema de logging:
1. Revisa `logs/errors.log`
2. Verifica la configuración en `core/settings.py`
3. Consulta este documento
