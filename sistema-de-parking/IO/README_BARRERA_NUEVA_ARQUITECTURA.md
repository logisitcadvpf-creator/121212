# Nueva Arquitectura del Sistema de Barrera - Stateless

## 📋 Resumen

Se reemplazó el sistema anterior (`exa_io_guif.py`) que tenía problemas de estabilidad por una arquitectura **stateless** donde cada comando de apertura se ejecuta de forma independiente, eliminando race conditions y problemas de estado persistente.

---

## 🏗️ Arquitectura

### Antes (Problemático)
```
Django → Redis → exa_io_guif.py (persistente con threads) → Arduino
                      ↑ Problemas:
                      - Race conditions en puerto serial
                      - Estado persistente corrupto
                      - Requería reinicio aleatorio
```

### Ahora (Robusto)
```
Django → Redis → barrier_listener.py → open_barrier.bat → open_barrier.py → Arduino
                      ↓
                Cada ejecución es limpia
                Sin estado persistente
                Sin race conditions
```

---

## 📁 Archivos del Sistema

### Nuevos Archivos (Sistema Stateless)

#### 1. `open_barrier.py`
Script Python simple que:
- Abre puerto serial
- Envía comando al Arduino (R1, R2, R3)
- Cierra puerto
- Termina (sin estado persistente)

**Uso directo:**
```bash
python open_barrier.py R1
```

#### 2. `open_barrier.bat`
Wrapper batch que ejecuta el script Python.

**Uso:**
```bash
open_barrier.bat
```

#### 3. `barrier_listener.py`
Listener minimalista de Redis que:
- Escucha canal `barrier:command`
- Ejecuta `open_barrier.bat` cuando recibe comando OPEN
- Publica resultado en `barrier:status`

**Características:**
- Sin threads complejos
- Sin estado persistente
- Robusto ante fallos

#### 4. `start_barrier_listener.bat`
Inicia el listener de Redis.

**Uso:**
```bash
start_barrier_listener.bat
```

### Archivos de Configuración

#### `exa_io_config.json`
Configuración compartida:
```json
{
  "device_id": "PEDESTAL_IO",
  "serial_port": "COM3",
  "serial_baudrate": 9600,
  "redis_host": "192.168.1.100",
  "redis_port": 6379,
  "redis_password": "CAMBIAR_CLAVE",
  "redis_db": 1
}
```

### Archivos Obsoletos (Ya NO usar)

❌ **`exa_io_guif.py`** - Script anterior con problemas de estabilidad
❌ **`start_exa_io_loop.bat`** - Iniciador del script obsoleto
❌ **`restart_exa_io.bat`** - Ya no necesario

---

## 🚀 Instalación en PC del Pedestal

### 1. Copiar Archivos

Copiar a `C:\Users\Administrador\parking\IO\`:
- ✅ `open_barrier.py`
- ✅ `open_barrier.bat`
- ✅ `barrier_listener.py`
- ✅ `start_barrier_listener.bat`
- ✅ `exa_io_config.json` (verificar configuración)

### 2. Verificar Configuración

Editar `exa_io_config.json` con los datos correctos:
- **serial_port**: Puerto COM del Arduino (ej: COM3, COM5)
- **device_id**: Identificador único del pedestal
- **redis_host**: IP del servidor Redis
- **redis_password**: Contraseña de Redis

### 3. Iniciar el Listener

Ejecutar: **`start_barrier_listener.bat`**

Aparecerá una ventana mostrando:
```
============================================
BARRIER LISTENER - Escuchando comandos de Redis
============================================
Device ID: PEDESTAL_IO
Redis: 192.168.1.100:6379/DB1
Canal: barrier:command
============================================

✓ Conectado a Redis exitosamente

👂 Escuchando comandos...

Presiona Ctrl+C para detener
```

**IMPORTANTE:** Dejar esta ventana abierta mientras el pedestal esté en uso.

### 4. Auto-inicio al Encender PC (Recomendado)

Para que el listener inicie automáticamente:

1. Crear acceso directo de `start_barrier_listener.bat`
2. Copiar el acceso directo a:
   ```
   C:\Users\Administrador\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup
   ```

---

## 🔧 Uso desde Django

El código de Django **NO cambia**. Sigue publicando comandos en Redis:

```python
import redis
import json
from django.utils.timezone import now

r = redis.Redis(
    host=settings.REDIS_HOST,
    port=settings.REDIS_PORT,
    db=settings.REDIS_DB,
    password=settings.REDIS_PASSWORD,
    decode_responses=True
)

barrier_command = {
    'command': 'OPEN',
    'relay': 'R1',
    'device_id': 'PEDESTAL_IO',
    'timestamp': now().isoformat(),
    'requested_by': 'sistema_pedestal',
    'reason': 'apertura_automatica_ticket'
}

r.publish('barrier:command', json.dumps(barrier_command))
```

**Ubicación en el código actual:**
- `apps/ticket/api/views.py` línea 456-486 (función `create_ticket_from_pedestal`)
- `apps/ticket/api/views.py` línea 949-999 (función `force_open_barrier`)
- Otros endpoints que abren barrera

---

## 🧪 Pruebas

### Prueba Manual Directa

Desde la carpeta `IO/`:
```bash
python open_barrier.py R1
```

Deberías ver:
```
============================================================
APERTURA DE BARRERA - Script Stateless
============================================================
📡 Abriendo barrera...
   Device: PEDESTAL_IO
   Puerto: COM3
   Relay: R1
✓ Comando 'R1' enviado exitosamente
✓ Puerto serial cerrado
============================================================
✓ APERTURA EXITOSA
============================================================
```

### Prueba via Redis

Con el listener corriendo, usar el script de prueba existente:
```bash
python test_barrier_pedestal.py
```

O crear un comando manual en Redis:
```python
import redis
import json
from datetime import datetime

r = redis.Redis(host='192.168.1.100', port=6379, db=1,
                password='CAMBIAR_CLAVE', decode_responses=True)

command = {
    'command': 'OPEN',
    'relay': 'R1',
    'device_id': 'PEDESTAL_IO',
    'timestamp': datetime.now().isoformat(),
    'requested_by': 'test_manual'
}

r.publish('barrier:command', json.dumps(command))
```

---

## ✅ Ventajas de la Nueva Arquitectura

1. **Sin Race Conditions**: Cada ejecución abre/cierra el puerto limpiamente
2. **Sin Estado Corrupto**: No hay variables globales que se queden colgadas
3. **Fácil Debug**: Los logs son lineales, no mezclados entre threads
4. **Robusto**: Si falla una ejecución, la siguiente es completamente limpia
5. **Simple**: Código fácil de entender y mantener
6. **No Requiere Reinicio**: Cada comando es una nueva ejecución

---

## 🐛 Troubleshooting

### El listener no se conecta a Redis

**Síntomas:**
```
❌ Error conectando a Redis: ...
```

**Solución:**
- Verificar que Redis esté corriendo en el servidor
- Verificar IP y puerto en `exa_io_config.json`
- Verificar contraseña de Redis
- Hacer ping al servidor: `ping 192.168.1.100`

### No se reciben comandos

**Síntomas:**
```
✓ Conectado a Redis exitosamente
👂 Escuchando comandos...
(sin mensajes posteriores)
```

**Solución:**
- Verificar que el `device_id` coincida entre Django y el config
- Verificar que Django esté publicando en el canal correcto (`barrier:command`)
- Verificar que el `db` de Redis coincida (DB 1 en este caso)

### Error al abrir puerto serial

**Síntomas:**
```
❌ Error de puerto serial: ...
```

**Solución:**
- Verificar que el Arduino esté conectado
- Verificar el puerto COM en Administrador de Dispositivos
- Actualizar `serial_port` en `exa_io_config.json`
- Verificar que ningún otro programa esté usando el puerto
- Reiniciar el Arduino (desconectar/conectar USB)

### La barrera no abre

**Síntomas:**
El comando se ejecuta pero la barrera no se mueve.

**Solución:**
- Verificar que el Arduino esté programado correctamente
- Verificar conexiones físicas Arduino → Relay → Barrera
- Probar manualmente desde Arduino IDE con comando `R1`
- Verificar alimentación del relay

---

## 📊 Logs y Monitoreo

### Logs del Listener

El listener imprime en consola todos los eventos:
- Comandos recibidos
- Ejecuciones de apertura
- Errores

Ejemplo:
```
──────────────────────────────────────────────────────────────────────
📨 Comando recibido:
   Device: PEDESTAL_IO
   Comando: OPEN
   Relay: R1
   Timestamp: 2026-01-12T10:30:00
──────────────────────────────────────────────────────────────────────

🔄 Ejecutando apertura de barrera...
   Timestamp: 2026-01-12 10:30:00

============================================================
APERTURA DE BARRERA - Script Stateless
============================================================
📡 Abriendo barrera...
   Device: PEDESTAL_IO
   Puerto: COM3
   Relay: R1
✓ Comando 'R1' enviado exitosamente
✓ Puerto serial cerrado
============================================================
✓ APERTURA EXITOSA
============================================================

✓ Apertura exitosa (código: 0)
```

### Logs de Django

Django ya registra los comandos enviados en `apps/ticket/api/views.py`:
```
✓ Comando de apertura de barrera enviado para ticket T20260112-001234
```

---

## 🔄 Migración desde Sistema Anterior

### Si actualmente tenés `exa_io_guif.py` corriendo:

1. **Detener** `exa_io_guif.py` (Ctrl+C o cerrar ventana)
2. **Copiar** los nuevos archivos
3. **Verificar** `exa_io_config.json`
4. **Iniciar** `start_barrier_listener.bat`
5. **Probar** apertura desde Django

### ¿Qué hacer con los archivos viejos?

**Opción 1 (Recomendada):** Crear carpeta de backup
```
IO/
├── _OLD_BACKUP/
│   ├── exa_io_guif.py
│   ├── start_exa_io_loop.bat
│   └── restart_exa_io.bat
```

**Opción 2:** Eliminar directamente (una vez probado el nuevo sistema)

---

## 📝 Notas Técnicas

### Device IDs Configurados

- **PEDESTAL_IO** - Pedestal entrada principal (tickets)
- **PEDESTAL_ABONADOS_INGRESO** - Pedestal entrada abonados (RFID)
- **PEDESTAL_ABONADOS_SALIDA** - Pedestal salida abonados (RFID/QR)

Cada pedestal debe tener su propio `exa_io_config.json` con el `device_id` correspondiente.

### Canales Redis

- **Entrada:** `barrier:command` - Comandos de apertura
- **Salida:** `barrier:status` - Estado/resultado de la operación

### Timeout de Ejecución

El listener tiene un timeout de 10 segundos por comando. Si el script tarda más, se considera fallido.

---

## 📅 Historial de Cambios

### 2026-01-12 - Nueva Arquitectura Stateless
- ✅ Reemplazo de `exa_io_guif.py` por sistema stateless
- ✅ Creación de `open_barrier.py` (script simple)
- ✅ Creación de `barrier_listener.py` (listener minimalista)
- ✅ Eliminación de race conditions y estado persistente
- ✅ Sistema robusto sin necesidad de reinicio

### Anterior - Sistema con Problemas
- ❌ `exa_io_guif.py` con threads y estado persistente
- ❌ Fallos aleatorios cada 5-8 horas
- ❌ Requería reinicio manual

---

## 🆘 Soporte

Si tenés problemas:

1. Verificar logs del listener
2. Probar apertura manual directa: `python open_barrier.py R1`
3. Verificar configuración de Redis
4. Verificar conexión física Arduino

---

**Fecha de Documentación:** 2026-01-12
**Autor:** Claude Code
**Versión del Sistema:** 2.0 (Stateless)
