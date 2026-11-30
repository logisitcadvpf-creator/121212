# 🚪 SISTEMA DE ENTRADA AUTOMÁTICA PARA ABONADOS

## 📦 ARCHIVOS CREADOS

```
C:\Users\Administrador\parking\
│
├── pedestal_entrada_abonados.py          ← ⭐ Script principal
├── test_pedestal_abonados.py             ← 🧪 Script de pruebas
├── requirements_pedestal_abonados.txt    ← 📦 Dependencias
├── GUIA_PEDESTAL_ENTRADA_ABONADOS.md     ← 📖 Guía completa
└── README_PEDESTAL_ABONADOS.md           ← 📄 Este archivo
```

---

## 🎯 ¿QUÉ HACE ESTE SISTEMA?

1. **Escucha** detecciones OCR en Redis (canal `ocr:detections`)
2. **Filtra** solo cámara "Entrada abonado"
3. **Consulta** PostgreSQL para validar si es abonado activo
4. **Abre** barrera automáticamente si es válido
5. **Cooldown** de 10 segundos para evitar aperturas repetidas

---

## ⚡ INICIO RÁPIDO (5 PASOS)

### 1️⃣ Instalar dependencias

```bash
cd C:\Users\Administrador\parking
pip install -r requirements_pedestal_abonados.txt
```

### 2️⃣ Verificar archivo `.env`

Debe existir en la raíz del proyecto con:

```env
# Redis
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=1
REDIS_PASSWORD=CAMBIAR_CLAVE

# PostgreSQL
DB_NAME=parking_db
DB_USER=postgres
DB_PASSWORD=tu_password_aqui
DB_HOST=localhost
DB_PORT=5432
```

### 3️⃣ Ejecutar tests

```bash
python test_pedestal_abonados.py
```

**Debe mostrar:**
```
✓ PASS : redis
✓ PASS : postgresql
✓ PASS : frecuent_clients
```

### 4️⃣ Verificar sistema OCR

Asegurarse que `OCR_2_0/OCR.py` esté corriendo:

```bash
cd C:\Users\Administrador\parking\OCR_2_0
python OCR.py
```

**Verificar que:**
- ✅ La cámara "Entrada abonado" esté conectada
- ✅ Redis esté publicando detecciones

### 5️⃣ Iniciar pedestal

```bash
cd C:\Users\Administrador\parking
python pedestal_entrada_abonados.py
```

**Salida esperada:**
```
======================================================================
  PEDESTAL ENTRADA ABONADOS - Inicializando
======================================================================
✓ Conectado a Redis: localhost:6379 (DB 1)
✓ Conectado a PostgreSQL: localhost:5432/parking_db
✓ Escuchando canal: ocr:detections

======================================================================
  Sistema ACTIVO - Esperando detecciones...
======================================================================
```

---

## 🔄 FLUJO DEL SISTEMA

```
        ┌─────────────────────┐
        │   Cámara IP RTSP    │
        │  192.168.1.65       │
        │  "Entrada abonado"  │
        └──────────┬──────────┘
                   │
                   │ Stream de video
                   ▼
        ┌─────────────────────┐
        │      OCR.py         │
        │    (EasyOCR)        │
        │  Detecta patentes   │
        └──────────┬──────────┘
                   │
                   │ Redis: ocr:detections
                   │ {"camera_name": "Entrada abonado",
                   │  "deteccion": "ABC123"}
                   ▼
┌──────────────────────────────────────────┐
│  pedestal_entrada_abonados.py            │
│  ─────────────────────────────────────   │
│  1. Recibe detección                     │
│  2. Filtra solo "Entrada abonado"        │
│  3. Consulta PostgreSQL ──────────────┐  │
│     ticket_frequentclient             │  │
│  4. Valida suscripción activa         │  │
│  5. Envía comando apertura ─────┐     │  │
└──────────────────────────────────┼─────┼──┘
                                   │     │
                   ┌───────────────┘     │
                   │                     │
                   │ Redis: barrier:command    ┌─────────────┐
                   │                           │ PostgreSQL  │
                   ▼                           │   parking_db│
        ┌─────────────────────┐                └─────────────┘
        │   exa_io_guif.py    │
        │  Control de I/O     │
        └──────────┬──────────┘
                   │
                   │ Señal GPIO/Relay
                   ▼
        ┌─────────────────────┐
        │      BARRERA        │
        │    ━━━━━━━━━━       │
        │         ↑↑          │
        │      SE ABRE        │
        └─────────────────────┘
```

---

## 🧪 PRUEBAS

### Test completo del sistema

```bash
python test_pedestal_abonados.py
```

Esto verifica:
- ✅ Conexión Redis
- ✅ Conexión PostgreSQL
- ✅ Tabla de abonados
- ✅ Simulación de detección OCR (opcional)

### Prueba manual de barrera

```bash
python test_barrier_pedestal.py
```

Esto envía un comando directo para abrir la barrera.

---

## 📋 CHECKLIST ANTES DE USAR EN PRODUCCIÓN

- [ ] Sistema OCR corriendo (`OCR_2_0/OCR.py`)
- [ ] Cámara "Entrada abonado" conectada y funcionando
- [ ] Redis en funcionamiento
- [ ] PostgreSQL con datos de abonados
- [ ] Script `exa_io_guif.py` corriendo (control de barrera)
- [ ] Tests pasando: `python test_pedestal_abonados.py`
- [ ] Prueba manual de barrera exitosa
- [ ] Al menos 1 abonado activo en la BD para pruebas

---

## 🎛️ CONFIGURACIÓN

### Cambiar nombre de cámara

Editar `pedestal_entrada_abonados.py` línea 47:

```python
CAMERA_NAME = 'Entrada abonado'  # Cambiar aquí
```

### Cambiar cooldown (tiempo entre aperturas)

Editar `pedestal_entrada_abonados.py` línea 50:

```python
COOLDOWN_SECONDS = 10  # Segundos
```

### Cambiar device_id de barrera

Editar `pedestal_entrada_abonados.py` línea 46:

```python
DEVICE_ID = 'PEDESTAL_ABONADOS_INGRESO'
```

---

## 🐛 TROUBLESHOOTING

### Problema: No se conecta a Redis

**Solución:**
```bash
# Verificar que Redis esté corriendo
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE ping
# Debe responder: PONG
```

### Problema: No detecta patentes

**Causas posibles:**

1. **OCR no está corriendo**
   ```bash
   cd C:\Users\Administrador\parking\OCR_2_0
   python OCR.py
   ```

2. **Nombre de cámara no coincide**
   - Verificar en `cameras_config.json` que la cámara se llame **exactamente** "Entrada abonado"

3. **Redis no está publicando**
   - Monitorear canal:
     ```bash
     redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
     SELECT 1
     SUBSCRIBE ocr:detections
     ```

### Problema: No abre la barrera

**Causas posibles:**

1. **exa_io_guif.py no está corriendo**
   - Este script escucha el canal `barrier:command`

2. **Device ID incorrecto**
   - Verificar que coincida con la configuración de `exa_io_guif.py`

3. **Monitorear comandos enviados:**
   ```bash
   redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
   SELECT 1
   SUBSCRIBE barrier:command
   ```

### Problema: "NO ES ABONADO o SUSCRIPCIÓN VENCIDA"

**Solución:**

1. Verificar que el abonado exista en la BD:
   ```sql
   SELECT * FROM ticket_frequentclient WHERE license_plate = 'ABC123';
   ```

2. Verificar que la suscripción esté activa:
   ```sql
   SELECT
       license_plate,
       full_name,
       subscription_end,
       is_active
   FROM ticket_frequentclient
   WHERE license_plate = 'ABC123';
   ```

3. Si está vencida, extender suscripción desde el admin de Django

---

## 📊 MONITOREO EN TIEMPO REAL

### Ver detecciones OCR

```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
SELECT 1
SUBSCRIBE ocr:detections
```

### Ver comandos de barrera

```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
SELECT 1
SUBSCRIBE barrier:command
```

### Ver logs del pedestal

El script imprime en consola. Para guardar logs:

```bash
python pedestal_entrada_abonados.py > logs/pedestal.log 2>&1
```

---

## 🔒 SEGURIDAD

- ✅ Cooldown de 10s evita aperturas repetidas
- ✅ Valida contra BD en cada detección
- ✅ Solo procesa cámara "Entrada abonado"
- ✅ Credenciales en `.env` (NO versionar)
- ✅ Script autónomo sin permisos de escritura en BD

---

## 📚 DOCUMENTACIÓN COMPLETA

Ver `GUIA_PEDESTAL_ENTRADA_ABONADOS.md` para documentación detallada.

---

## 🚀 VENTAJAS DE ESTE DISEÑO

✅ **Independiente de Django** - No necesita servidor web corriendo
✅ **Conexión directa a BD** - Más rápido, sin overhead HTTP
✅ **Autónomo** - Funciona como servicio independiente
✅ **Simple** - Un solo script Python
✅ **Eficiente** - Cooldown evita spam de comandos
✅ **Robusto** - Manejo de errores y reconexión automática

---

## ⚙️ DIFERENCIAS CON EL FLUJO DJANGO

| Aspecto | Con Django | Con este script |
|---------|-----------|-----------------|
| Flujo | OCR → Django API → Valida → Abre | OCR → Script → Valida → Abre |
| Dependencias | Django + Gunicorn + nginx | Solo Python + Redis + PostgreSQL |
| Latencia | ~200-500ms | ~50-100ms |
| Complejidad | Alta (API REST) | Baja (script directo) |
| Mantenimiento | Requiere servidor web | Un solo proceso |

---

## 🎯 PRÓXIMOS PASOS

1. ✅ Ejecutar `test_pedestal_abonados.py` para verificar todo
2. ✅ Iniciar `pedestal_entrada_abonados.py`
3. ✅ Probar con un abonado válido
4. ✅ Verificar que la barrera se abre
5. ✅ Configurar como servicio de Windows para inicio automático (opcional)

---

## 📞 SOPORTE

- Ver documentación: `GUIA_PEDESTAL_ENTRADA_ABONADOS.md`
- Ejecutar tests: `python test_pedestal_abonados.py`
- Logs del sistema: Salida de consola del script
