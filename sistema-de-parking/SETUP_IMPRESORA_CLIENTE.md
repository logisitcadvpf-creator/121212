# 🖨️ Configuración de Impresora en PC del Cliente

## 📋 Información de Red

- **SERVIDOR:** `192.168.1.100` (Django + Redis)
- **CLIENTE (PC Cajero):** `192.168.1.111` (Impresora conectada aquí)

---

## ✅ Paso 1: Verificar Configuración del SERVIDOR (192.168.1.100)

### En el servidor, verificar que Redis acepte conexiones remotas:

**Windows:**
```cmd
# Ver en qué IP escucha Redis
netstat -an | findstr 6379

# Debería mostrar:
# TCP    0.0.0.0:6379           0.0.0.0:0              LISTENING
# (Si muestra 127.0.0.1:6379, Redis solo acepta conexiones locales)
```

**Si Redis solo escucha en 127.0.0.1, configurar para aceptar conexiones remotas:**

1. **Abrir archivo de configuración de Redis:**
   - Memurai: `C:\Program Files\Memurai\memurai.conf`
   - Redis: `C:\Redis\redis.windows.conf`

2. **Editar (como Administrador):**
   ```conf
   # Buscar esta línea:
   bind 127.0.0.1

   # Cambiar por:
   bind 0.0.0.0
   ```

3. **Reiniciar servicio Redis:**
   - Abrir `services.msc`
   - Buscar "Memurai" o "Redis"
   - Click derecho → Reiniciar

4. **Abrir puerto en Firewall:**
   ```powershell
   # Ejecutar PowerShell como Administrador
   New-NetFirewallRule -DisplayName "Redis Server" -Direction Inbound -LocalPort 6379 -Protocol TCP -Action Allow
   ```

---

## ✅ Paso 2: Copiar Archivos al CLIENTE (192.168.1.111)

Desde el servidor, copiar estos 3 archivos a la PC del cajero:

```
📁 Copiar a C:\PrinterClient\ (o donde prefieras):
   ├── printer_client.py
   ├── printer_config.json
   └── test_redis_connection.py
```

### Contenido de printer_config.json:
```json
{
    "redis_host": "192.168.1.100",
    "redis_port": 6379,
    "redis_password": "CAMBIAR_CLAVE",
    "redis_db": 1,
    "station_id": "CAJA_01",
    "default_printer": null,
    "auto_cut": true,
    "copies": 1
}
```

---

## ✅ Paso 3: Instalar Dependencias en el CLIENTE

**En la PC del cajero (192.168.1.111):**

### Opción A: Con Python ya instalado
```cmd
# Instalar dependencias
pip install redis pywin32
```

### Opción B: Crear entorno virtual (recomendado)
```cmd
# Crear entorno virtual
python -m venv printer_env

# Activar entorno
printer_env\Scripts\activate

# Instalar dependencias
pip install redis pywin32
```

---

## ✅ Paso 4: Probar Conexión a Redis

**En la PC del cajero (192.168.1.111):**

```cmd
cd C:\PrinterClient

# Probar conexión al servidor Redis
python test_redis_connection.py
```

**Resultado esperado:**
```
====================================================
  PRUEBA DE CONEXIÓN REDIS
====================================================

📡 Intentando conectar a Redis...
   Host: 192.168.1.100
   Port: 6379
   DB: 1
   Password: ***

✅ CONEXIÓN EXITOSA!

🧪 Probando operaciones...
   ✓ SET 'test:printer_client' = 'Conexión OK desde PC cliente'
   ✓ GET 'test:printer_client' = 'Conexión OK desde PC cliente'

📊 Info del servidor Redis:
   Versión: 7.x.x
   Uptime: X días

   ✓ Clave de prueba eliminada

====================================================
✅ TODO FUNCIONA CORRECTAMENTE
====================================================
```

### ❌ Si falla la conexión:

Ver los mensajes de error que proporciona el script. Los más comunes:

1. **"No se pudo conectar al servidor Redis"**
   - Redis no está corriendo en el servidor
   - Firewall bloqueando puerto 6379
   - Redis no acepta conexiones remotas (ver Paso 1)

2. **"Contraseña incorrecta"**
   - Verificar que `redis_password` en `printer_config.json` sea `CAMBIAR_CLAVE`

---

## ✅ Paso 5: Configurar Impresora

**En la PC del cajero (192.168.1.111):**

1. **Ver impresoras instaladas:**
   ```cmd
   python printer_client.py
   ```

   Mostrará:
   ```
   📋 Impresoras disponibles (X):
      1. EPSON TM-T20II
      2. Microsoft Print to PDF
      ...
   ```

2. **Editar `printer_config.json`** y especificar la impresora:
   ```json
   {
       ...
       "default_printer": "EPSON TM-T20II",
       ...
   }
   ```

   O dejar `null` para usar la impresora por defecto del sistema.

---

## ✅ Paso 6: Ejecutar Cliente de Impresión

**En la PC del cajero (192.168.1.111):**

```cmd
cd C:\PrinterClient
python printer_client.py
```

**Resultado esperado:**
```
============================================================
  CLIENTE DE IMPRESIÓN - SISTEMA DE PARKING
============================================================
✓ Cliente de impresión inicializado
  Estación: CAJA_01
  Redis: 192.168.1.100:6379
  Impresora por defecto: EPSON TM-T20II

📋 Impresoras disponibles (2):
   1. EPSON TM-T20II ⭐
   2. Microsoft Print to PDF

🖨️  Cliente de impresión activo
   Escuchando comandos de impresión...
   Presiona Ctrl+C para detener
```

---

## ✅ Paso 7: Probar Impresión

1. **Dejar el cliente ejecutándose** en la PC del cajero
2. **En el servidor web (192.168.1.100)**, crear un ticket nuevo desde Django
3. **Verificar en consola del cliente:**

```
📄 Nuevo trabajo de impresión:
   Job ID: abc123...
   Ticket: #00001234
   Copias: 1
   ✓ Impreso correctamente
```

4. **La impresora debería imprimir automáticamente!**

---

## 🔧 Configuración Automática en Inicio de Windows

Para que el cliente se ejecute automáticamente al iniciar Windows:

### Método 1: Crear acceso directo en carpeta Inicio

1. **Crear archivo `start_printer_client.bat`:**
   ```batch
   @echo off
   cd C:\PrinterClient
   python printer_client.py
   pause
   ```

2. **Crear acceso directo del .bat**

3. **Copiar acceso directo a:**
   ```
   C:\Users\[USUARIO]\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup
   ```

### Método 2: Crear servicio de Windows (avanzado)

1. **Instalar NSSM (Non-Sucking Service Manager):**
   - Descargar: https://nssm.cc/download

2. **Instalar servicio:**
   ```cmd
   nssm install PrinterClient "C:\Python\python.exe" "C:\PrinterClient\printer_client.py"
   nssm set PrinterClient AppDirectory "C:\PrinterClient"
   nssm set PrinterClient DisplayName "Parking - Cliente de Impresión"
   nssm set PrinterClient Start SERVICE_AUTO_START
   nssm start PrinterClient
   ```

---

## 📊 Verificación de Estado

### Desde Django Admin o Shell

```python
from apps.ticket.printer_redis_client import get_printer_client

# Verificar estaciones conectadas
printer_client = get_printer_client()
status = printer_client.check_printer_status()
print(status)

# Resultado esperado:
# {
#     'success': True,
#     'stations': [
#         {
#             'station_id': 'CAJA_01',
#             'online': True,
#             'printers': ['EPSON TM-T20II', ...],
#             'default_printer': 'EPSON TM-T20II'
#         }
#     ],
#     'total_online': 1
# }
```

---

## 🐛 Troubleshooting

### El cliente no recibe trabajos de impresión

1. **Verificar que el cliente esté corriendo** en la PC del cajero
2. **Verificar configuración de Redis** en `.env` del servidor:
   ```env
   REDIS_DB=1
   REDIS_PASSWORD=CAMBIAR_CLAVE
   ```
3. **Verificar que ambos usen la misma DB de Redis** (DB 1)

### La impresora no imprime

1. **Verificar que la impresora esté encendida** y conectada
2. **Verificar nombre de impresora** en `printer_config.json`
3. **Probar impresión manual** desde Windows

### Errores de permisos

- Ejecutar como Administrador la primera vez
- Verificar que el usuario tenga permisos para imprimir

---

## 📝 Resumen de Configuración

| Componente | IP/Ubicación | Rol |
|------------|--------------|-----|
| Servidor Django | `192.168.1.100` | Genera PDFs y envía a Redis |
| Redis | `192.168.1.100:6379` | Broker de mensajes |
| PC Cliente | `192.168.1.111` | Ejecuta printer_client.py |
| Impresora | Conectada a `192.168.1.111` | Imprime tickets |

---

## ✅ Checklist Final

- [ ] Redis en servidor acepta conexiones remotas (0.0.0.0:6379)
- [ ] Firewall permite puerto 6379
- [ ] Archivos copiados al cliente (192.168.1.111)
- [ ] Dependencias instaladas (`redis`, `pywin32`)
- [ ] `printer_config.json` configurado con IPs correctas
- [ ] Test de conexión Redis exitoso
- [ ] Impresora seleccionada en configuración
- [ ] Cliente ejecutándose en PC del cajero
- [ ] Prueba de impresión exitosa

---

**¿Necesitas ayuda?** Revisa los logs del cliente y del servidor para más información.
