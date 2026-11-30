# Sistema de Apertura Automática de Barrera - Salida

## Descripción

Este sistema permite la apertura automática de la barrera de salida cuando detecta una patente por OCR que coincide con un ticket cerrado en los últimos 20 minutos.

## Funcionamiento

```
┌─────────────────────────────────────────────────────────┐
│  1. CLIENTE PAGA EN CAJA                                │
│     - Ticket se marca como CLOSED                       │
│     - Se registra exit_time y license_plate             │
└─────────────────────────────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────┐
│  2. CLIENTE SE DIRIGE A LA SALIDA                       │
│     - Cámara "salida por hora" detecta patente          │
│     - OCR publica detección a Redis (ocr:detections)    │
└─────────────────────────────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────┐
│  3. SERVICIO AUTO_EXIT_BARRIER                          │
│     - Escucha detecciones OCR en tiempo real            │
│     - Consulta tickets cerrados últimos 20 min          │
│     - Compara patente detectada vs tickets (>= 50%)     │
└─────────────────────────────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────┐
│  4. SI HAY MATCH >= 50%                                 │
│     - Publica comando a Redis (barrier:command)         │
│     - Pedestal recibe comando y abre barrera            │
│     - Cliente sale automáticamente                       │
└─────────────────────────────────────────────────────────┘
```

## Instalación

### 1. Verificar que el management command existe

```bash
cd /c/Users/Administrador/parking
python manage.py help auto_exit_barrier
```

Deberías ver la ayuda del comando.

### 2. Verificar configuración de Redis

El archivo `.env` debe tener configurado Redis:

```env
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB=1
REDIS_PASSWORD=CAMBIAR_CLAVE
```

## Uso

### Modo Daemon (Recomendado para producción)

Ejecuta el servicio en modo continuo:

```bash
cd /c/Users/Administrador/parking
python manage.py auto_exit_barrier --daemon
```

### Opciones disponibles

```bash
# Ejecutar con configuración personalizada
python manage.py auto_exit_barrier --daemon \
  --check-interval 2 \
  --match-threshold 0.5 \
  --ticket-window 20 \
  --camera-name "salida por hora" \
  --pedestal-device-id "PEDESTAL_IO"
```

**Parámetros:**

- `--daemon`: Ejecuta en modo continuo (loop infinito)
- `--check-interval`: Intervalo de verificación en segundos (default: 2)
- `--match-threshold`: Umbral de similitud para match (default: 0.5 = 50%)
- `--ticket-window`: Ventana de tiempo para buscar tickets cerrados en minutos (default: 20)
- `--camera-name`: Nombre de la cámara OCR a monitorear (default: "salida por hora")
- `--pedestal-device-id`: Device ID del pedestal de salida (default: PEDESTAL_IO)

## Configuración del Pedestal

El pedestal de salida debe estar configurado para escuchar comandos en Redis.

### Verificar que el pedestal está corriendo

En el pedestal Linux:

```bash
cd /c/Users/Administrador/pedestal-salida
python exa_io_guif.py --no-gui
```

O si tiene interfaz gráfica:

```bash
python exa_io_guif.py
```

### Verificar configuración del pedestal

El archivo `exa_io_config.json` debe tener:

```json
{
  "device_id": "PEDESTAL_IO",
  "serial_port": "/dev/ttyACM0",
  "redis_host": "192.168.1.100",
  "redis_port": 6379,
  "redis_password": "CAMBIAR_CLAVE",
  "redis_db": 1,
  "autoconnect": true
}
```

## Cómo Funciona el Algoritmo de Comparación

### Normalización de Patentes

1. Convierte a mayúsculas
2. Elimina espacios y guiones
3. Elimina caracteres no alfanuméricos

**Ejemplos:**
- `"ABC 123"` → `"ABC123"`
- `"abc-123"` → `"ABC123"`
- `"AB C123"` → `"ABC123"`

### Cálculo de Similitud

Utiliza `SequenceMatcher` de Python para calcular similitud:

```python
similarity = SequenceMatcher(None, plate1, plate2).ratio()
```

**Ejemplos de similitud:**

| OCR Detecta | Ticket Tiene | Similitud | Match |
|-------------|--------------|-----------|-------|
| ABC123      | ABC123       | 100%      | ✓     |
| ABC123      | ABC124       | 83%       | ✓     |
| ABC123      | ABC133       | 66%       | ✓     |
| ABC123      | ABD123       | 83%       | ✓     |
| ABC123      | XYZ789       | 0%        | ✗     |
| AB123       | ABC123       | 83%       | ✓     |

**Umbral por defecto: 50%**

## Logs y Debugging

### Ver logs en tiempo real

El comando imprime logs en tiempo real:

```
🔍 [2026-02-11 10:30:45] Patente detectada: ABC123
   📋 Comparando contra 5 tickets cerrados...
   ✓ MATCH ENCONTRADO: ABC123 (similitud: 100.0%)
   📄 Ticket: T20260211-000123
   🕐 Cerrado: 2026-02-11 10:25:30
   🚧 Comando de apertura enviado a PEDESTAL_IO
```

### Verificar que Redis está recibiendo detecciones OCR

Desde el servidor Django:

```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
> SELECT 1
> SUBSCRIBE ocr:detections
```

Deberías ver mensajes como:

```json
{
  "camera_name": "salida por hora",
  "tipo_deteccion": "plate",
  "deteccion": "ABC123",
  "timestamp": "2026-02-11 10:30:45.123"
}
```

### Verificar comandos de barrera

```bash
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
> SELECT 1
> SUBSCRIBE barrier:command
```

Deberías ver comandos como:

```json
{
  "device_id": "PEDESTAL_IO",
  "command": "OPEN",
  "relay": "R1",
  "reason": "auto_exit_ocr",
  "ticket_id": 123,
  "ticket_number": "T20260211-000123",
  "license_plate_ocr": "ABC123",
  "license_plate_ticket": "ABC123",
  "similarity": 1.0,
  "timestamp": "2026-02-11T10:30:45.123456Z"
}
```

## Ejecutar como Servicio (Linux)

### Crear archivo de servicio systemd

```bash
sudo nano /etc/systemd/system/auto-exit-barrier.service
```

Contenido:

```ini
[Unit]
Description=Sistema de Apertura Automática de Barrera - Salida
After=network.target redis.service postgresql.service

[Service]
Type=simple
User=www-data
WorkingDirectory=/c/Users/Administrador/parking
Environment="DJANGO_SETTINGS_MODULE=core.settings"
ExecStart=/c/Users/Administrador/parking/.venv/bin/python manage.py auto_exit_barrier --daemon
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

### Habilitar y arrancar el servicio

```bash
sudo systemctl daemon-reload
sudo systemctl enable auto-exit-barrier.service
sudo systemctl start auto-exit-barrier.service
```

### Ver logs del servicio

```bash
sudo journalctl -u auto-exit-barrier.service -f
```

## Ejecutar como Servicio (Windows)

### Usando NSSM (Non-Sucking Service Manager)

1. Descargar NSSM: https://nssm.cc/download

2. Instalar el servicio:

```cmd
nssm install AutoExitBarrier "C:\Users\Administrador\parking\.venv\Scripts\python.exe" "C:\Users\Administrador\parking\manage.py auto_exit_barrier --daemon"
nssm set AutoExitBarrier AppDirectory "C:\Users\Administrador\parking"
nssm set AutoExitBarrier DisplayName "Auto Exit Barrier Service"
nssm set AutoExitBarrier Description "Servicio de apertura automática de barrera de salida"
nssm set AutoExitBarrier Start SERVICE_AUTO_START
```

3. Iniciar el servicio:

```cmd
nssm start AutoExitBarrier
```

4. Ver logs:

```cmd
nssm set AutoExitBarrier AppStdout "C:\Users\Administrador\parking\logs\auto_exit_barrier_stdout.log"
nssm set AutoExitBarrier AppStderr "C:\Users\Administrador\parking\logs\auto_exit_barrier_stderr.log"
```

## Troubleshooting

### El servicio no detecta patentes

1. **Verificar que OCR está publicando a Redis:**
   ```bash
   redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE
   > SELECT 1
   > SUBSCRIBE ocr:detections
   ```

2. **Verificar que la cámara es la correcta:**
   - El nombre debe ser exactamente `"salida por hora"` (case sensitive)
   - Revisar en `camera_config.json` del OCR

3. **Verificar que el OCR está corriendo:**
   - Debe estar ejecutándose el script OCR.py

### El pedestal no abre la barrera

1. **Verificar que el pedestal está conectado:**
   - Revisar logs de `exa_io_guif.py`
   - Debe estar "Conectado" y con heartbeat activo

2. **Verificar que el device_id coincide:**
   - En el comando: `--pedestal-device-id "PEDESTAL_IO"`
   - En el pedestal: `exa_io_config.json` → `"device_id": "PEDESTAL_IO"`

3. **Verificar que el pedestal está escuchando Redis:**
   - Debe estar suscrito al canal `barrier:command`
   - Revisar logs del pedestal

### No encuentra tickets cerrados

1. **Verificar que los tickets tienen patentes:**
   ```sql
   SELECT id, ticket_number, license_plate, status, exit_time
   FROM ticket_ticket
   WHERE status = 'CLOSED'
   AND exit_time >= NOW() - INTERVAL '20 minutes'
   AND license_plate IS NOT NULL;
   ```

2. **Verificar la ventana de tiempo:**
   - Por defecto busca tickets cerrados en los últimos 20 minutos
   - Ajustar con `--ticket-window 30` si es necesario

## Ajustar el Umbral de Similitud

Si hay muchos falsos positivos o negativos, ajustar el umbral:

```bash
# Más estricto (70% similitud)
python manage.py auto_exit_barrier --daemon --match-threshold 0.7

# Más permisivo (40% similitud)
python manage.py auto_exit_barrier --daemon --match-threshold 0.4
```

## Seguridad

### Cache anti-duplicados

El sistema incluye un cache de 60 segundos para evitar procesar la misma patente múltiples veces. Esto previene:

- Aperturas múltiples por la misma detección
- Spam de comandos al pedestal
- Uso innecesario de recursos

### Validaciones

- Solo procesa detecciones de la cámara especificada
- Solo busca tickets CLOSED con patentes válidas
- Verifica umbral de similitud antes de abrir
- Registra todos los eventos para auditoría

## Mantenimiento

### Limpiar cache manualmente

El cache se limpia automáticamente, pero si necesitas reiniciar el servicio:

```bash
sudo systemctl restart auto-exit-barrier.service
```

### Monitorear rendimiento

```bash
# Ver uso de CPU/memoria
top -p $(pgrep -f "auto_exit_barrier")

# Ver conexiones Redis
redis-cli -h localhost -p 6379 -a CAMBIAR_CLAVE CLIENT LIST
```

## Soporte

Para reportar problemas o sugerencias, contactar al equipo de desarrollo.
