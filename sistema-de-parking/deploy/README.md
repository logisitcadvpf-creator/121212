# deploy/ — instalación y puesta en marcha (Windows)

Scripts para instalar parking-rottec en un servidor Windows nuevo y dejarlo
operativo. Esta es la guía de referencia de instalación del sistema.

> **Todo se ejecuta en PowerShell ABIERTO COMO ADMINISTRADOR.**

## Niveles de instalación

| Script | Para qué | Asume |
|---|---|---|
| `bootstrap.ps1` | Máquina **recién formateada**: instala PostgreSQL, Python, Node y Memurai, configura servicios y despliega. **Este es el que se corre en un clon nuevo.** | git ya instalado (se usó para clonar). |
| `bootstrap.exe` | Igual que el `.ps1` pero con doble clic + UAC. **No viene en el repo**, se genera con `build_exe.ps1` (ver abajo). | Haberlo generado antes. |
| `configure_services.ps1` | Memurai (`requirepass`) + Postgres (`max_connections`/password) + `.env`. | Paquetes instalados. |
| `install.ps1` | Desplegar la app (DB + Django + npm + tareas). | Prerrequisitos ya instalados. |
| `register_tasks.ps1` | Solo registrar las tareas programadas. | App ya instalada. |

## Paso a paso — máquina nueva (de cero)

> **git es prerrequisito previo**: el bootstrap NO lo instala, porque para tener
> este repo (y el instalador) ya hubo que clonarlo. Instalá git y cloná primero.

1. **Clonar el repo** en la máquina (con git ya instalado):
   ```powershell
   git clone https://.../parking-rottec.git C:\parking
   ```
2. **Ejecutar el bootstrap como Administrador**, en PowerShell admin, desde
   dentro del repo:
   ```powershell
   cd C:\parking
   .\deploy\bootstrap.ps1
   ```
   > ⚠️ **En un clon nuevo usá el `.ps1`, NO el `.exe`.** El `bootstrap.exe` **no
   > viene en el repo** (no se versiona; se genera con `build_exe.ps1`). Si corrés
   > `.\deploy\bootstrap.exe` sin haberlo generado, PowerShell tira
   > *"El término '.\deploy\bootstrap.exe' no se reconoce…"* (`CommandNotFoundException`):
   > el archivo no existe todavía. El `.ps1` siempre está.
   >
   > ⚠️ **Si PowerShell bloquea el script** (máquina recién formateada,
   > *"no se puede cargar … la ejecución de scripts está deshabilitada"*), corré:
   > ```powershell
   > powershell -ExecutionPolicy Bypass -File .\deploy\bootstrap.ps1
   > ```

   Hace todo: Chocolatey → PostgreSQL, Python, Node(+npm), Memurai → configura
   servicios (`configure_services.ps1`) → corre `install.ps1`.
   Las contraseñas de Memurai y Postgres quedan en `CAMBIAR_CLAVE` (cambiables con
   `-RedisPassword` / `-DbPassword`).
3. **Completar `.env`**: el bootstrap ya seteó `DB_PASSWORD`, `REDIS_PASSWORD` y un
   `SECRET_KEY` aleatorio. Falta solo `BASE_URL` (IP real del server) y, si aplica,
   `MP_*`/`AFIP_*`.
4. **Terminar la config desde el navegador**: entrar a `/settings/setup/`
   (Puesta en marcha) y completar los pasos (datos, tarifas, ticket, AFIP, etc.).

### Versiones fijas de la pila

El `bootstrap` instala un set **fijo y validado** (no se eligen versiones en
runtime), declarado en el bloque `$Pin` de `bootstrap.ps1`:

| Componente | Línea fija | Por qué |
|---|---|---|
| Python | 3.12 (`python312`) | Django 5.1.5 (clavado en `requirements.txt`). |
| PostgreSQL | 18 (`postgresql18`) | Base validada de la 2.0.0. |
| Node | LTS 22 (`22.13.1`) | Build de frontend (npm). |
| Memurai | última estable | Sin impacto de compatibilidad con el código. |

> git **no** lo instala el bootstrap: es prerrequisito previo (se usó para clonar
> el repo). Instalalo a mano antes (`choco install git` o el instalador oficial).

Choco resuelve el último **parche** de cada línea (trae fixes de seguridad), pero
nunca cambia de mayor solo. Para pasar a PG 20 / Django 6 / Python 3.13 se abre
una **versión 2.x** del proyecto y se edita **solo** ese bloque `$Pin`.

### Generar el `bootstrap.exe` (opcional)
```powershell
.\deploy\build_exe.ps1     # usa ps2exe; produce deploy\bootstrap.exe
```
El `.exe` pide elevación (UAC) solo, para correr el bootstrap a doble clic.
**No se versiona en git** (se genera cuando hace falta), así que en un clon
recién bajado NO existe: ahí se usa `bootstrap.ps1` directamente. Generá el
`.exe` solo si querés el atajo de doble clic en esa máquina.

## Configuración de servicios (`configure_services.ps1`)

Lo corre el bootstrap, pero se puede ejecutar solo (idempotente):

```powershell
.\deploy\configure_services.ps1            # CAMBIAR_CLAVE por defecto
.\deploy\configure_services.ps1 -DbPassword "otra" -RedisPassword "otra"
```

Hace:
1. **Memurai** — escribe `requirepass` en `memurai.conf` y reinicia el servicio.
2. **PostgreSQL** — fija `max_connections = 200` (16 hilos de Waitress con
   `CONN_MAX_AGE` + Celery worker/beat + `auto_exit_barrier` + pedestal +
   `listen_hardware` + holgura), fija el password del usuario `postgres` y
   reinicia el servicio.
3. **`.env`** — lo crea desde el ejemplo si falta y setea `DB_PASSWORD`,
   `REDIS_PASSWORD` (= `CAMBIAR_CLAVE`) y un `SECRET_KEY` aleatorio si era placeholder.

`max_connections` se sube editando `-PgMaxConnections`. Si cambiás los hilos de
Waitress en `parking.ps1`, recalculá este valor.

## 1. Instalación completa

```powershell
cd C:\ruta\al\proyecto
.\deploy\install.ps1
```

Hace, en orden:
1. **.env** — si no existe, lo crea desde `.env.production.example` y se detiene
   para que cargues las credenciales reales. Re-ejecutá después de editarlo.
2. **Python** — crea `.venv` e instala `requirements.txt`.
3. **Base de datos** — crea la base PostgreSQL si no existe (NO la borra),
   corre `migrate` + `setup_permissions_and_groups`, y ofrece `seed` opcional.
4. **collectstatic**.
5. **Frontend** — `npm install` + `npm run build` (+ collectstatic de nuevo).
6. **Tareas programadas** — registra las dos de abajo.

Flags útiles: `-SkipDb`, `-SkipFrontend`, `-SkipTasks`, `-SkipSeed`.

## 2. Tareas programadas (también se pueden registrar solas)

```powershell
.\deploy\register_tasks.ps1
```

- **Parking Memurai Restart** — domingos 04:00. Reinicia el servicio Memurai
  (su edición Developer se frena a los ~10 días; el reinicio resetea el contador).
  A las 4 AM para no pisar las limpiezas de Celery (domingo 3:00/3:30).
  Acción: `deploy\restart_memurai.ps1`. Log en `C:\parking_logs\memurai_restart.log`.
- **Parking Autostart** — al iniciar Windows, levanta `parking.ps1` (los 5
  servicios) sin login manual. Se reinicia sola si el proceso muere.

Corren como **SYSTEM** con privilegios máximos. Verificar / probar:

```powershell
Get-ScheduledTask -TaskName 'Parking*'
Start-ScheduledTask -TaskName 'Parking Memurai Restart'   # probar el reinicio ya
```

## Problemas frecuentes en máquina nueva

- **`'.\deploy\bootstrap.exe' no se reconoce…`** — el `.exe` no viene en el repo
  (ver "Generar el `bootstrap.exe`"). En un clon nuevo corré el `.ps1`:
  `.\deploy\bootstrap.ps1`.
- **`no se puede cargar … la ejecución de scripts está deshabilitada`** —
  la PC viene en ExecutionPolicy `Restricted`, que bloquea **todos** los `.ps1`,
  incluido el shim `npm.ps1` (por eso `npm` no arranca).
  El `-ExecutionPolicy Bypass -File` solo destraba ese script puntual. Para
  destrabar la máquina entera (lo que hace el bootstrap en el paso 0):
  ```powershell
  # como Administrador, una sola vez por máquina:
  Set-ExecutionPolicy -Scope LocalMachine -ExecutionPolicy RemoteSigned -Force
  # sin admin, solo para tu usuario:
  Set-ExecutionPolicy -Scope CurrentUser  -ExecutionPolicy RemoteSigned -Force
  ```
  `RemoteSigned` permite scripts locales y exige firma solo a los bajados de
  internet. Si necesitás permitir todo: usá `Bypass` en vez de `RemoteSigned`.
  Para arrancar el propio bootstrap sin haber cambiado la policy todavía:
  `powershell -ExecutionPolicy Bypass -File .\deploy\bootstrap.ps1`.
- **`npm install` falla por dependencias del front** — borrá `node_modules` y
  `package-lock.json` y volvé a correr `npm install` (re-resuelve el árbol limpio).
  `npm` viene con Node LTS, no requiere corepack ni habilitación aparte.

## Notas
- Reiniciar Memurai corta la conexión Redis; los procesos del parking reconectan
  solos (por eso la ventana del domingo 04:00, de bajo tráfico).
- Si querés que `parking.ps1` corra bajo una cuenta concreta (no SYSTEM):
  `.\deploy\register_tasks.ps1 -RunAsUser "DOMINIO\Administrador"` (puede pedir
  credenciales según la política del equipo).
