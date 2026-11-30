# Scripts de Gestión de Celery - Windows

Scripts para facilitar la gestión de Celery en desarrollo y producción (ambos en Windows).

## 📁 Archivos

### Windows - Desarrollo

- **`start_celery_dev.bat`** - Inicia Celery Worker y Beat en ventanas separadas
  - Verifica que Redis esté corriendo
  - Abre dos ventanas CMD: una para Worker y otra para Beat
  - Uso: Doble clic o ejecutar desde CMD
  - Cierra las ventanas para detener

### Windows - Producción (Servicios)

- **`install_celery_services_windows.bat`** - Instala Celery como servicios de Windows con NSSM
- **`manage_celery_windows.bat`** - Gestiona servicios (start/stop/restart/status/logs)

### Linux (No utilizado en este proyecto)

Los scripts `.sh` (check_celery.sh, install_celery_services.sh, manage_celery.sh) están disponibles pero **no se usan** ya que tanto desarrollo como producción son en Windows.

---

## 🪟 Desarrollo (Windows)

### Iniciar Celery

```cmd
cd M:\PROYECTOS\LEAN\parking
scripts\start_celery_dev.bat
```

Este script:
1. ✅ Verifica que Redis esté corriendo
2. ✅ Abre ventana para Celery Worker
3. ✅ Abre ventana para Celery Beat

Para detener: Cierra las ventanas de CMD o presiona `Ctrl+C` en cada una.

---

## 🖥️ Producción (Windows Server)

### ❌ Problema: Demasiadas Terminales

Ya tienes corriendo:
- OCR: 1 terminal
- Redis: 1 terminal
- Django: 1 terminal
- **+ Celery Worker: 1 terminal**
- **+ Celery Beat: 1 terminal**
**= 5 terminales abiertas** 😫

### ✅ Solución: Servicios de Windows

Instala Celery como servicios de Windows que corren en **segundo plano** (sin terminales).

---

### 1. Prerequisito: Instalar NSSM

**NSSM** (Non-Sucking Service Manager) permite crear servicios de Windows fácilmente.

**Opción A: Descarga Manual**
```
1. Descargar: https://nssm.cc/download
2. Descomprimir nssm-2.24.zip
3. Copiar nssm.exe (de win64 o win32) a C:\Windows\System32\
4. Verificar en CMD: nssm
```

**Opción B: Chocolatey**
```cmd
choco install nssm
```

### 2. Instalar Servicios de Celery

```cmd
# Abrir CMD como ADMINISTRADOR
cd M:\PROYECTOS\LEAN\parking
scripts\install_celery_services_windows.bat
```

Este script crea **2 servicios de Windows**:
- `ParkingCeleryWorker` - Worker de Celery
- `ParkingCeleryBeat` - Scheduler de Celery

Configuración automática:
- ✅ Inicio automático con Windows
- ✅ Dependencias: Redis debe estar corriendo primero
- ✅ Logs rotables (max 10 MB)
- ✅ Se reinician si fallan

Logs en: `M:\PROYECTOS\LEAN\parking\logs\`

### 3. Gestionar Servicios

```cmd
# Ver todos los comandos
scripts\manage_celery_windows.bat

# Iniciar servicios
scripts\manage_celery_windows.bat start

# Detener servicios
scripts\manage_celery_windows.bat stop

# Reiniciar (después de actualizar código)
scripts\manage_celery_windows.bat restart

# Ver estado
scripts\manage_celery_windows.bat status

# Abrir carpeta de logs
scripts\manage_celery_windows.bat logs

# Desinstalar servicios
scripts\manage_celery_windows.bat uninstall
```

### 4. Gestión Alternativa

**Comandos de Windows:**
```cmd
# Iniciar
net start ParkingCeleryWorker
net start ParkingCeleryBeat

# Detener
net stop ParkingCeleryBeat
net stop ParkingCeleryWorker

# Estado
sc query ParkingCeleryWorker
sc query ParkingCeleryBeat
```

**Interfaz Gráfica:**
```
1. Abrir: services.msc (Win+R)
2. Buscar: "Parking - Celery Worker" y "Parking - Celery Beat"
3. Click derecho: Iniciar, Detener, Reiniciar, Propiedades
```

---

## 🔧 Comparación: Terminales vs Servicios

### ❌ Con Terminales (Desarrollo)

```cmd
# Terminal 1: Redis
memurai-server

# Terminal 2: Django
python manage.py runserver

# Terminal 3: OCR
python ocr_app.py

# Terminal 4: Celery Worker
celery -A core worker --loglevel=info --pool=solo

# Terminal 5: Celery Beat
celery -A core beat --loglevel=info --scheduler django_celery_beat.schedulers:DatabaseScheduler
```

**Total: 5 terminales** (difícil de gestionar)

### ✅ Con Servicios (Producción)

```cmd
# Todos los servicios corren en segundo plano
# Solo necesitas:
services.msc  # Para gestionar desde GUI

# O scripts:
scripts\manage_celery_windows.bat status
```

**Total: 0 terminales** 🎉

**Ventajas:**
- Se inician automáticamente con Windows
- No se cierran accidentalmente
- Logs centralizados en archivos
- Fácil de reiniciar después de actualizar código
- No ocupan espacio en barra de tareas

---

## 📊 Logs

### Desarrollo
Los logs se muestran en las terminales (ventanas CMD abiertas).

### Producción
Los logs se guardan en archivos:

```
parking/logs/
├── celery-worker.log         # Logs del worker
├── celery-worker-error.log   # Errores del worker
├── celery-beat.log           # Logs del scheduler
└── celery-beat-error.log     # Errores del scheduler
```

**Ver logs:**
```cmd
# Abrir carpeta
scripts\manage_celery_windows.bat logs

# Ver en PowerShell (tiempo real)
Get-Content logs\celery-worker.log -Wait -Tail 20

# Ver en CMD
type logs\celery-worker.log

# Abrir con editor
notepad logs\celery-worker.log
```

**Rotación automática:**
Los archivos se rotan cuando alcanzan 10 MB (configurado por NSSM).

---

## ⚠️ Bug conocido: acumulación de procesos Celery

### Síntoma
Aparecen decenas (o cientos) de procesos `python.exe` con `celery worker` o `celery beat` en el Administrador de Tareas, consumiendo CPU y RAM de forma anormal.

### Causa raíz
Cuando el proceso Celery muere (crash, reinicio, cierre de terminal), el proceso Python hijo puede quedar vivo en Windows. Si el servicio se reinicia automáticamente, se acumula un proceso nuevo sin matar el anterior.

Esto ocurre en dos escenarios:

1. **Servicios NSSM** (`install_celery_services_windows.bat`): NSSM usaba `celery.exe` como binario principal. Al detener el servicio, NSSM mataba `celery.exe` pero el proceso Python hijo seguía corriendo. Además, sin throttle de reinicio, un crash loop podía acumular docenas de procesos en minutos.

2. **`parking.ps1`**: si la sesión anterior era terminada abruptamente (sin Ctrl+C, o corte de corriente), el PID file no se escribía y los procesos Celery quedaban huérfanos sin ser limpiados al reiniciar.

### Fix aplicado

**`install_celery_services_windows.bat`** (servicios NSSM):
- Cambiado de `celery.exe` a `python.exe -u -m celery ...` como binario del servicio, para que NSSM gestione el proceso Python directamente.
- Agregado `AppKillProcessTree 1`: NSSM mata todo el árbol de procesos hijo al detener.
- Agregado `AppStopMethodConsole 5000`: da 5s a Celery para shutdown graceful antes del kill forzado.
- Agregado `AppThrottle 5000` + `AppRestartDelay 5000`: mínimo 5s entre reinicios automáticos, evita crash loops que acumulan procesos.

**`parking.ps1`** (modo interactivo):
- `Clear-OldServices` ahora mata cualquier `python.exe` con `celery` en su línea de comando, además del PID file y el escaneo de puerto 8000. Cubre el caso de huérfanos sin PID file.

**`manage_celery_windows.bat`**:
- Los comandos `start` y `restart` ejecutan un paso de limpieza PowerShell antes de levantar los servicios.

### Cómo recuperarse si ya hay procesos acumulados

**Opción A — Usando `parking.ps1`** (recomendado, limpia todo automáticamente):
```powershell
# Detener la sesión actual (Ctrl+C o cerrar la ventana)
# Volver a abrir:
.\parking.ps1
```

**Opción B — Limpieza manual**:
```powershell
# Matar todos los Python con celery en su comando
Get-WmiObject Win32_Process -Filter "Name='python.exe'" |
  Where-Object { $_.CommandLine -match 'celery' } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
```

**Opción C — Si se usan los servicios NSSM**, primero aplicar el fix a los servicios existentes:
```cmd
cd C:\Users\Administrador\parking
scripts\apply_nssm_fix.bat
scripts\manage_celery_windows.bat dev restart
```

### Para servicios NSSM ya instalados sin reinstalar

El script `scripts\apply_nssm_fix.bat` actualiza la configuración NSSM de los servicios existentes sin desinstalarlos.

---

## 🐛 Troubleshooting

### Redis no está corriendo

```cmd
# Verificar
redis-cli ping

# Si falla, iniciar:
# Opción A: Memurai (servicio)
services.msc → Buscar "Memurai" → Iniciar

# Opción B: WSL
wsl -e sudo service redis-server start
```

### Servicio no inicia

```cmd
# Ver logs de error
type logs\celery-worker-error.log

# Ver estado detallado
sc query ParkingCeleryWorker
sc qc ParkingCeleryWorker  # Ver configuración

# Ver en Event Viewer
eventvwr.msc → Windows Logs → Application
```

### Después de actualizar código

**SIEMPRE reinicia los servicios:**
```cmd
scripts\manage_celery_windows.bat restart
```

### Reinstalar servicios

```cmd
# Desinstalar
scripts\manage_celery_windows.bat uninstall

# Reinstalar
scripts\install_celery_services_windows.bat
```

---

## 📝 Flujo de Trabajo Típico

### Desarrollo
```cmd
# 1. Iniciar Redis (si no está como servicio)
# 2. Iniciar Celery
scripts\start_celery_dev.bat

# 3. En otra terminal: Django
python manage.py runserver

# Trabajar normalmente...

# 4. Al terminar: cerrar ventanas de Celery
```

### Producción - Primera Vez
```cmd
# 1. Instalar NSSM
# Descargar y copiar a System32

# 2. Instalar servicios (como ADMIN)
scripts\install_celery_services_windows.bat

# 3. Iniciar servicios
scripts\manage_celery_windows.bat start

# 4. Verificar
scripts\manage_celery_windows.bat status

# Listo! Los servicios se inician solos con Windows
```

### Producción - Después de Actualizar Código
```cmd
# Actualizar código (git pull, etc.)

# Reiniciar servicios
scripts\manage_celery_windows.bat restart

# Verificar
scripts\manage_celery_windows.bat status
```

---

## 🎯 Resumen Rápido

| Tarea | Desarrollo | Producción |
|-------|-----------|-----------|
| **Iniciar** | `scripts\start_celery_dev.bat` | `scripts\manage_celery_windows.bat start` |
| **Detener** | Cerrar ventanas | `scripts\manage_celery_windows.bat stop` |
| **Reiniciar** | Cerrar y volver a abrir | `scripts\manage_celery_windows.bat restart` |
| **Logs** | Ver en terminales | `scripts\manage_celery_windows.bat logs` |
| **Estado** | Ver ventanas abiertas | `scripts\manage_celery_windows.bat status` |

---

## 📚 Documentación Completa

Para instrucciones detalladas, ver:
- `docs\LIMPIEZA_AUTOMATICA_IMAGENES.md` - Documentación completa
