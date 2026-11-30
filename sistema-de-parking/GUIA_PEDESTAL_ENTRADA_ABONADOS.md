# 🚪 GUÍA DE USO: Pedestal Entrada Abonados

## 📋 Descripción

Script autónomo que:
1. Escucha detecciones OCR de la cámara "Entrada abonado"
2. Valida contra base de datos de abonados (FrequentClient)
3. Abre barrera automáticamente si el abonado es válido

## ⚙️ Requisitos previos

### 1. Sistema OCR ejecutándose

El sistema OCR (`OCR_2_0/OCR.py`) debe estar corriendo con:

✅ `enable_api_post = False` (línea 225) - NO necesitamos enviar a Django
✅ Redis habilitado - Para publicar detecciones

### 2. Configuración de cámara

En `OCR_2_0/cameras_config.json`, verificar que exista:

```json
{
    "cameras": [
        {
            "name": "Entrada abonado",
            "url": "rtsp://ocr:CAMBIAR_CLAVE@192.168.1.65:554/Streaming/Channels/101/",
            "processing_type": "plate",
            "device": "gpu"
        }
    ]
}
```

**IMPORTANTE:** El nombre `"Entrada abonado"` debe coincidir exactamente.

### 3. Base de datos con abonados

Debe existir la tabla `ticket_frequentclient` con abonados registrados.

---

## 🚀 INSTALACIÓN

### Paso 1: Instalar dependencias

```bash
cd C:\Users\Administrador\parking
pip install -r requirements_pedestal_abonados.txt
```

### Paso 2: Verificar archivo `.env`

El script usa la misma configuración que Django (archivo `.env` en la raíz del proyecto):

```env
# Redis
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=1
REDIS_PASSWORD=CAMBIAR_CLAVE

# PostgreSQL
DB_NAME=parking_db
DB_USER=postgres
DB_PASSWORD=tu_password
DB_HOST=localhost
DB_PORT=5432
```

Si no existe, crear un archivo `.env` con estos valores.

---

## ▶️ EJECUCIÓN

### Opción 1: Modo normal

```bash
cd C:\Users\Administrador\parking
python pedestal_entrada_abonados.py
```

### Opción 2: Desde cualquier ubicación

```bash
python C:\Users\Administrador\parking\pedestal_entrada_abonados.py
```

### Opción 3: Ejecutar en segundo plano (Windows)

```bash
start /B python pedestal_entrada_abonados.py > pedestal_log.txt 2>&1
```

---

## 📊 SALIDA ESPERADA

Al iniciar, verás:

```
======================================================================
  PEDESTAL ENTRADA ABONADOS - Inicializando
======================================================================
  Device ID: PEDESTAL_ABONADOS_INGRESO
  Cámara: Entrada abonado
  Cooldown: 10s
======================================================================

✓ Conectado a Redis: localhost:6379 (DB 1)
✓ Conectado a PostgreSQL: localhost:5432/parking_db
✓ Escuchando canal: ocr:detections
✓ Filtrando cámara: Entrada abonado

======================================================================
  Sistema ACTIVO - Esperando detecciones...
======================================================================
```

Cuando detecte una patente:

```
[2026-02-04 10:30:15.123] 🚗 DETECCIÓN: ABC123
   Cámara: Entrada abonado
   ✓ ABONADO VÁLIDO
   Nombre: Juan Pérez
   Vencimiento: 2026-12-31
   ✓ Comando enviado - 1 suscriptor(es)
   ✓ BARRERA ABIERTA
```

Si NO es abonado o está vencido:

```
[2026-02-04 10:32:45.456] 🚗 DETECCIÓN: XYZ789
   Cámara: Entrada abonado
   ✗ NO ES ABONADO o SUSCRIPCIÓN VENCIDA
```

---

## 🛠️ CONFIGURACIÓN AVANZADA

### Cambiar nombre de cámara

Editar en `pedestal_entrada_abonados.py` (línea ~47):

```python
CAMERA_NAME = 'Entrada abonado'  # Cambiar aquí
```

### Cambiar device_id de la barrera

Editar en `pedestal_entrada_abonados.py` (línea ~46):

```python
DEVICE_ID = 'PEDESTAL_ABONADOS_INGRESO'  # Cambiar aquí
```

### Cambiar cooldown (tiempo entre aperturas)

Editar en `pedestal_entrada_abonados.py` (línea ~50):

```python
COOLDOWN_SECONDS = 10  # Segundos (por defecto 10)
```

---

## 🔍 TROUBLESHOOTING

### ❌ Error: "No se pudo conectar a Redis"

**Solución:**
1. Verificar que Redis esté corriendo:
   ```bash
   redis-cli ping
   ```
2. Verificar configuración en `.env`:
   - REDIS_HOST
   - REDIS_PORT
   - REDIS_PASSWORD

### ❌ Error: "No se pudo conectar a PostgreSQL"

**Solución:**
1. Verificar que PostgreSQL esté corriendo
2. Verificar credenciales en `.env`:
   - DB_NAME
   - DB_USER
   - DB_PASSWORD
   - DB_HOST
   - DB_PORT

### ❌ No detecta patentes

**Posibles causas:**

1. **Sistema OCR no está corriendo**
   - Ejecutar `OCR_2_0/OCR.py`

2. **Nombre de cámara no coincide**
   - Verificar que en `cameras_config.json` la cámara se llame exactamente "Entrada abonado"
   - O modificar `CAMERA_NAME` en el script

3. **Redis PubSub no está publicando**
   - Verificar que OCR.py tenga `redis_publisher` habilitado

### ❌ No abre la barrera

**Posibles causas:**

1. **No hay suscriptores en canal `barrier:command`**
   - El script `exa_io_guif.py` debe estar corriendo y escuchando el canal

2. **Device ID incorrecto**
   - Verificar que `DEVICE_ID` en el script coincida con el configurado en `exa_io_guif.py`

---

## 🔄 FLUJO COMPLETO DEL SISTEMA

```
┌─────────────────┐
│   Cámara RTSP   │
│  (Entrada)      │
└────────┬────────┘
         │ Stream
         ▼
┌─────────────────┐
│   OCR.py        │ ◄─── cameras_config.json
│  (EasyOCR)      │
└────────┬────────┘
         │ Publica detección
         │ Redis: ocr:detections
         ▼
┌─────────────────────────────┐
│ pedestal_entrada_abonados.py│ ◄─── .env
│  (Este script)              │
└──────┬──────────────────────┘
       │
       ├─► PostgreSQL: Valida FrequentClient
       │
       └─► Redis: barrier:command
                   │
                   ▼
           ┌───────────────┐
           │ exa_io_guif.py│
           │  (Control IO) │
           └───────┬───────┘
                   │
                   ▼
           ┌───────────────┐
           │   Barrera     │
           │    (Relay)    │
           └───────────────┘
```

---

## 📝 LOGS Y DEBUGGING

### Ver logs en tiempo real

El script imprime en consola. Para guardar logs:

```bash
python pedestal_entrada_abonados.py > logs/pedestal_$(date +%Y%m%d_%H%M%S).log 2>&1
```

### Verificar conexiones

**Redis:**
```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE ping
```

**PostgreSQL:**
```bash
psql -h localhost -U postgres -d parking_db -c "SELECT COUNT(*) FROM ticket_frequentclient WHERE is_active = true;"
```

### Monitorear canal Redis

Escuchar detecciones OCR:
```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
> SELECT 1
> SUBSCRIBE ocr:detections
```

Monitorear comandos de barrera:
```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
> SELECT 1
> SUBSCRIBE barrier:command
```

---

## ⚠️ IMPORTANTE

1. **Cooldown de 10 segundos:** Evita aperturas repetidas de la misma patente
2. **Solo procesa cámara "Entrada abonado":** Otras cámaras son ignoradas
3. **Validación en tiempo real:** Consulta base de datos en cada detección
4. **Autónomo:** No depende de Django, funciona de forma independiente

---

## 🔐 SEGURIDAD

- El script se conecta a la BD con permisos de **solo lectura** recomendados
- No modifica datos, solo consulta `ticket_frequentclient`
- Las credenciales están en `.env` (NO versionar este archivo)

---

## 📞 SOPORTE

Si hay problemas:

1. Revisar sección TROUBLESHOOTING
2. Verificar logs del sistema OCR
3. Verificar logs de `exa_io_guif.py`
4. Probar manualmente con `test_barrier_pedestal.py`
