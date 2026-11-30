# Sistema de Parking

Gestión integral de estacionamiento: tickets, tarifas, abonados, facturación
electrónica (AFIP) e integración con hardware (cámaras OCR de patentes, pedestales
con barrera por Arduino e impresoras térmicas).

**Versión:** 2.0.0

## Stack

| Capa | Tecnología |
|---|---|
| Backend | Django 5.1.5 (Python 3.12) |
| Base de datos | PostgreSQL 18 |
| Cache / IPC / broker | Redis (Memurai en Windows) |
| Tareas programadas | Celery (worker + beat) |
| Servidor web (prod) | Waitress (16 hilos, puerto 8000) |
| Frontend | JavaScript (ES) + Bootstrap 5 + Webpack (vía npm) |
| API | Django REST Framework |

## Arquitectura

En producción **no es un solo proceso**: `parking.ps1` levanta y supervisa 5
servicios (reinicia el que se caiga):

1. **Django / Waitress** — la app web (`:8000`).
2. **Pedestal Frecuentes** — `pedestal_frecuentes.py` (verifica clientes frecuentes por OCR en las entradas).
3. **Auto Exit Barrier** — comando que abre la barrera de salida automáticamente.
4. **Celery Worker** — tareas async (limpieza de imágenes/capturas, etc.).
5. **Celery Beat** — scheduler de esas tareas.

Redis (DB 0 = Celery, DB 1 = resto) es el bus entre la web, el OCR, los pedestales,
las barreras y las impresoras. El OCR de patentes corre como proyecto aparte y
publica en Redis DB 1.

### Componentes del sistema

El servidor central (este repo) coordina varios componentes de hardware y dos
servicios externos. Todos los dispositivos se comunican vía **Redis DB 1** y se
registran/monitorean en **Configuración → Hardware** (modelo `HardwareDevice`:
`CAMERA`, `OCR`, `PRINTER`, `BARRIER`, `PEDESTAL`).

| Componente | Qué es | Cómo se integra |
|---|---|---|
| **Servidor central** (este repo) | Django/Waitress + Celery + Redis + PostgreSQL | App web, API REST y orquestación (`parking.ps1`) |
| **OCR / ANPR** (proyecto aparte) | Reconocimiento de patentes sobre cámaras RTSP (PyQt5 + EasyOCR) | Publica detecciones en Redis DB 1 y por HTTP a la API. Roles de cámara: entrada-patente, categorización de vehículo, abonado entrada/salida |
| **Pedestales** (kioscos con barrera Arduino) | 3 tipos: **Entrada por hora** (`PEDESTAL_ENTRADA_HORA`), **Salida por hora** (`PEDESTAL_SALIDA_HORA`) y **Abonados** (`PEDESTAL_ABONADOS`) | Kiosko en Edge + control de barrera por serial; comando de barrera por canal Redis `barrier:command` (discrimina por `device_id`) |
| **Caja** (app `cashier`) | PC del cajero: cobro de tickets, turnos y arqueos, en kiosko | Cobra el ticket y dispara la impresión del comprobante |
| **Impresoras térmicas** (ESC/POS) | Tickets y comprobantes (logo, QR, encabezado configurables) | Cliente `printer.py` en cada PC, vía canales Redis `printer:print:*` (por `station_id`) |
| **Barreras** (Arduino serial) | Levante de barrera de entrada/salida | Comando por Redis; apertura automática de salida con el comando `auto_exit_barrier` |

### Servicios externos

- **MercadoPago** — cobro de tickets (método de pago `MERCADOPAGO`; credenciales
  `MP_*` en `.env`).
- **AFIP** — facturación electrónica (WSAA/WSFE), configurable desde el panel
  (`/billing/fiscal-config`: certificado y datos del emisor).

### Apps y módulos

Apps Django: `home`, `dashboard`, `ticket`, `settings`, `cashier`, `audit`,
`billing`. El sistema es **modular** (registro en `apps/settings/modules.py`):
los módulos base están siempre activos (**Estacionamiento**, **Reportes**, **Caja**,
**Facturación**) y los opcionales (p. ej. **Lavadero**) se activan solo desde el
panel de admin — sus reportes/config aparecen únicamente si están activos.

## Instalación

> 📖 La instalación está **automatizada en [`deploy/`](deploy/README.md)** — esa es
> la guía de referencia (prerrequisitos, scripts, servicios y tareas programadas).

### Producción (servidor nuevo)

Todo el flujo de instalación está automatizado en **[`deploy/`](deploy/README.md)**:

```powershell
# git ya instalado + repo clonado, en PowerShell COMO ADMINISTRADOR:
cd C:\parking
.\deploy\bootstrap.ps1
```

El bootstrap instala los prerrequisitos en versiones fijas (PostgreSQL 18,
Python 3.12, Node LTS 22, Memurai), configura los servicios (passwords, Memurai
`requirepass`, `max_connections` de Postgres, `.env`) y despliega (DB + migraciones
+ frontend + tareas programadas). Ver el detalle en **[deploy/README.md](deploy/README.md)**.

Tras instalar, terminar la configuración del negocio desde el panel:
**`/settings/setup`** (datos, tarifas, ticket, AFIP).

### Desarrollo local

```bash
# 1. Entorno y dependencias
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install -r requirements.txt

# 2. Configuración (development)
cp .env.example .env              # ENVIRONMENT=development, DEBUG=True

# 3. Base de datos (PostgreSQL ya instalado)
#    OJO: setup_db reinicia la base (DROP/CREATE). Solo para dev.
setup_db.bat                      # Windows  (o ./setup_db.sh en bash)
python manage.py migrate
python manage.py seed --skip-confirmation   # datos de ejemplo inventados (ver abajo)

# 4. Frontend
pnpm install
pnpm run watch                    # recompila al guardar (o `pnpm run build` para una sola vez)

# 5. Servidor de desarrollo
python manage.py runserver        # http://localhost:8000
```

### Datos de ejemplo (`seed`)

`python manage.py seed --skip-confirmation` BORRA los datos de la base de desarrollo y carga datos inventados:

- Usuarios: `admin` / `admin123` y `operador` / `operador123`.
- Categorías de vehículo con tarifas.
- Abonados con todos los casos: al día, vence hoy, vence en 2 días, vence esta semana, vencidos (3 días, 15 días, 2 meses), desactivado, autorizados (con fecha límite, vencido y sin fecha). Con precio de abono, mail, teléfono y, algunos, CUIT y razón social.
- Renovaciones anteriores de cada abonado con su factura (CAE falso).
- 7 días de caja (jornadas, turnos) con tickets, para ver reportes y arqueos.

Opciones: `--tickets N` y `--clients N` (abonados "al día" extra).

**Mercado Pago y ARCA en desarrollo:** usar siempre credenciales de PRUEBA de una cuenta propia de Mercado Pago Developers y `AFIP_MOCK=True`. Nunca credenciales reales: un pago aprobado con credenciales reales cobra de verdad.


> Para correr Celery / OCR / pedestales en local, mirá `parking.ps1` y la
> documentación de cada componente más abajo.

## Funcionalidades

- Tickets de entrada/salida con QR o código de barras (configurable por panel).
- Tarifas por tipo de vehículo (configurables desde **Configuración**).
- Abonados / clientes frecuentes.
- Cobro con varios métodos de pago: efectivo, tarjeta de crédito/débito,
  **MercadoPago** (credenciales `MP_*` en `.env`), gratificación y otros.
- Gratificación **ocultable por perfil de usuario** (ver más abajo).
- Caja (`cashier`) y auditoría (`audit`).
- **Facturación electrónica AFIP** (WSAA/WSFE), configurable desde el panel
  (`/billing/fiscal-config`, certificado y datos del emisor).
- Impresión térmica ESC/POS (logo, QR, encabezado configurables).
- Integración de hardware: OCR de patentes, pedestales con barrera (Arduino),
  apertura automática de salida.
- Reportes y panel administrativo.

### Método de pago «Gratificación» oculto por perfil

"Gratificación" es un método de pago que cierra el ticket sin cobro (pase libre).
Puede **ocultarse por usuario**: cada perfil tiene el flag
`UserProfile.hide_gratification` (**Configuración → Perfiles de Usuario** en el
admin de Django, checkbox *"Ocultar gratificación"*). Aplica a cualquier rol
(admin o cajero) y es independiente por cuenta.

Cuando un usuario lo tiene activo, gratificación **desaparece como si no existiera**
para esa sesión — caja, dashboard, reportes y Excel, histórico incluido. Los
usuarios sin el flag la siguen viendo con normalidad. **No se borran datos**: los
tickets históricos con gratificación quedan intactos, solo se ocultan.

Se aplica en tres capas (fuente única: `apps.settings.models.user_hides_gratification`,
expuesto a templates por el context processor `gratification_visibility`):

- **Caja (selector de cierre):** `templates/ticket/ticket/finish.html` omite la
  opción con `{% if not hide_gratification %}`.
- **Server-side:** `ActionsTicket.cerrar_ticket` (`apps/ticket/helpers/actions_ticket.py`)
  rechaza `GRATIFICATION` para esos usuarios aunque se fuerce por API.
- **Dashboard y caja:** los tickets con ese método se excluyen de todas las
  consultas vía el helper `_ticket_base(request)` (`apps/dashboard/views.py`) y
  del cierre de turno (`CashierClosingCountView`, `apps/cashier/views.py`).

## Documentación

| Tema | Doc |
|---|---|
| Instalación / deploy (Windows) | [deploy/README.md](deploy/README.md) |
| Ambientes (dev/prod) | [SETUP_AMBIENTES.md](SETUP_AMBIENTES.md) |
| Impresión | [README_PRINTER.md](README_PRINTER.md), [SETUP_IMPRESORA_CLIENTE.md](SETUP_IMPRESORA_CLIENTE.md) |
| Pedestal de entrada (abonados) | [README_PEDESTAL_ABONADOS.md](README_PEDESTAL_ABONADOS.md), [GUIA_PEDESTAL_ENTRADA_ABONADOS.md](GUIA_PEDESTAL_ENTRADA_ABONADOS.md) |
| Barrera de salida automática | [AUTO_EXIT_BARRIER_README.md](AUTO_EXIT_BARRIER_README.md) |
| Logging en producción | [LOGGING_PRODUCCION.md](LOGGING_PRODUCCION.md) |
| Pendientes / backlog | [PENDING.md](PENDING.md) |

## Reglas de tarifas (por defecto, ajustables en el panel)

Cálculo en `Ticket.calculate_total` (`apps/ticket/models.py`):

- Menos de 5 minutos: no se cobra.
- Hasta 1 hora: tarifa de primera hora completa (no se fracciona).
- Entre 1 y 5 horas: primera hora + una fracción por cada 5 minutos (redondeo
  hacia arriba), con tope en la tarifa diaria.
- Más de 5 horas (hasta 24 h): se cobra la tarifa diaria fija.
- Más de 24 h: una tarifa diaria por cada día completo + el resto prorrateado
  con la misma regla.
- Abonado con suscripción activa: $0.
