# PENDING — mejoras a futuro (parking-rottec)

> Backlog de trabajo NO iniciado. Cada ítem describe el estado actual (con
> file:line), el objetivo, y opciones a evaluar. No prescribe la solución
> definitiva: varios necesitan una decisión antes de implementar.
>
> Última actualización: 2026-06-05.

---

## 1. Configuración dinámica de los datos del ticket (nombre, dirección, logo, QR vs barcode)

> **HECHO (2026-06-05):** texto del ticket + toggle de código + panel dedicado +
> botón de prueba + **logo (raster ESC/POS)**. Queda pendiente solo: **unificar el
> comprobante fiscal** para que lea de la misma fuente (`ParkingSettings`).

### Hecho
- El contenido del ticket de parking se lee de `ParkingSettings` (singleton ya
  existente), no más bytes hardcodeados en `escpos_printer.py`. Campos nuevos en
  el modelo: `ticket_header`, `ticket_instructions`, `ticket_legal_text`,
  `ticket_footer`, `ticket_code_type` (QR/BARCODE/NONE). Migración `settings/0008`.
- `generate_ticket_escpos` carga `ParkingSettings.load()` (fallback resiliente a
  defaults del módulo si la BD no está). `use_barcode=None` → decide la config.
- **Logo (opcional)**: `_generate_logo_raster_escpos` (aplana alfa sobre blanco,
  escala a ≤384px manteniendo aspecto, dither a 1-bit, GS v 0 centrado). Se imprime
  arriba del encabezado si hay logo cargado. Subida en la misma página del ticket.
- **Card + página dedicada** `/settings/ticket/` (pedido del usuario: no meterlo en
  General): form server-rendered + JS inline (sin webpack) que guarda y tiene **un
  único botón "Probar impresión"** (guarda y manda muestra a la impresora).
- Se quitaron los botones de test dispersos del front (sidebar `aside.html` +
  kiosk `entrada_hora.html`) y sus endpoints huérfanos
  (`TicketTestPrintView`/`TicketTestBarcodePrintView` → reemplazados por uno solo
  `TicketConfigTestPrintView`, `ticket/config-test-print/`).

### Pendiente de este ítem
- ✅ Nada. La unificación fiscal se resolvió en el ítem 2 (FiscalConfig): el
  comprobante lee de BD por panel, con fallback a settings/.env.

### Estado actual
- **El ticket fiscal (comprobante AFIP) YA es configurable** vía settings/.env:
  - `core/settings.py:326` → `BILLING_COMPANY_NAME` (default `'EMPRESA DEMO'`)
  - `apps/billing/escpos_invoice.py:132,137` → `_cfg('BILLING_COMPANY_NAME')`,
    `_cfg('BILLING_ADDRESS', 'CALLE 123 - CP.1000')`
- **El ticket de parking (no fiscal) tiene los datos HARDCODEADOS como bytes**
  en `apps/ticket/escpos_printer.py`:
  - `:101` → `b'Empresa Demo'`
  - `:106` → `b'Calle 123'`
  - `:199` → `b'www.rottec.ar'`
  - Texto legal ("La empresa no se responsabiliza...") también hardcodeado (`:182`).
- El tipo de código del ticket (QR raster vs nativo vs barcode) hoy se decide por
  `settings.TICKET_QR_PIXEL_SIZE` + arg `use_barcode` en `generate_ticket_escpos`
  (`escpos_printer.py:451`). Es global, no configurable por panel.

### Objetivo
Una sola fuente de verdad para los datos de la empresa que alimente **tanto el
ticket de parking como el comprobante fiscal**, editable desde el panel sin tocar
código ni .env. Que armar el setup de una máquina nueva sea: instalar → cargar
datos en el panel → listo.

Campos a hacer configurables:
- Nombre del parking / razón social
- Dirección (CP incluido)
- Web / pie de página
- Texto legal del ticket
- **Logo** (subir imagen → se imprime como raster en el encabezado ESC/POS)
- **Tipo de código en el ticket**: QR (raster) | QR nativo | barcode CODE128 |
  ninguno. Toggle por panel.

### Opciones a evaluar
- **A) Modelo `CompanyConfig` (singleton en BD)** — un registro editable desde
  `/settings/`. Lo consume `escpos_printer` y `escpos_invoice`. Ventaja: editable
  en caliente, sin reiniciar. Es el patrón que ya se usó para `OCRCamera`/`Pedestal`.
- **B) Seguir con settings/.env** — extender `BILLING_*` y leerlos también en
  `escpos_printer`. Más simple pero requiere editar archivo + reiniciar en cada
  máquina (lo que el usuario quiere evitar).
- Recomendado: **A**, alineado con el patrón de config dinámica del proyecto.
  El logo conviene guardarlo como archivo (MEDIA) + cachear el raster ESC/POS.

### Cuidados
- `escpos_printer` escribe bytes latin-1 → al venir de config hay que encodear
  con `errors='replace'` (como ya hace `escpos_invoice.py:156`).
- Logo raster: las térmicas tienen ancho fijo (típico 384px a 80mm). Redimensionar
  y dither antes de mandar GS v 0.

---

## 2. Carga dinámica de certificados AFIP/ARCA (setup por máquina más fácil)

> **HECHO (2026-06-05).** Modelo `FiscalConfig` (singleton, apps/billing) con datos
> de negocio + parámetros AFIP (PV, entorno, mock) + **upload de cert/clave** a una
> carpeta privada (`AFIP_CERTS_DIR`, fuera de MEDIA_ROOT → no servible por web).
> `afip_service` y `escpos_invoice` leen de `FiscalConfig` con fallback a settings/.env.
> Panel: card "Facturación" → `/billing/fiscal-config/` (datos + upload con validación
> PEM al subir; muestra vencimiento del cert). Migración `billing/0003`. Admin registrado.

### Estado original (referencia)
- Las rutas de los certificados salen de .env (`core/settings.py:320-322`):
  - `AFIP_CERT_PATH` (default `afip/certs/certificado.crt`)
  - `AFIP_KEY_PATH` (default `afip/certs/clave.privada.pem`)
  - `AFIP_TA_PATH` (default `afip/ta.xml`)
- `apps/billing/afip_service.py:99-101,139-142` hace `Path(...)` + `open(...)`
  y carga con `x509.load_pem_x509_certificate` / `load_pem_private_key`.
- Hoy: hay que **copiar los archivos a mano** a esa carpeta y, si cambia la ruta,
  editar .env. No hay validación ni feedback si el cert falta/está vencido.

### Objetivo
Cargar los certificados desde el panel (upload) a una carpeta conocida por máquina,
para que cada setup sea: subir `.crt` + `.key` → el sistema los lee solo. Sin SSH
ni editar archivos.

### Opciones a evaluar
- **A) Upload por panel a carpeta fija** (ej. `MEDIA_ROOT/afip/certs/<cuit>/`).
  El panel valida que el cert sea PEM válido, muestra CUIT/vencimiento extraídos
  del x509, y guarda la ruta en el modelo `CompanyConfig` (ítem 1) o en BD.
  `afip_service` lee la ruta desde ahí en vez de settings.
- **B) Guardar el contenido del cert/key en BD (encriptado)** en vez de archivo.
  Más portable entre máquinas pero suma cripto de claves privadas en BD → más
  superficie de riesgo. Probablemente innecesario para un deploy on-premise.
- Recomendado: **A**. Mantiene los archivos en disco (como espera la lib de firma),
  pero el alta es por UI y validada.

### Cuidados
- La **clave privada AFIP es material sensible**: la carpeta de upload NO debe ser
  servible por el web server (que no quede bajo una URL estática). Permisos de archivo
  restrictivos.
- Validar al subir: que `load_pem_private_key` y `load_pem_x509_certificate` no tiren,
  que el CUIT del cert coincida con `AFIP_CUIT`, y avisar si está vencido.
- `AFIP_ENV` (homo/prod) y `AFIP_PV` deberían entrar también en la misma pantalla
  de config fiscal por máquina.
- `ta.xml` es el token de acceso cacheado (se regenera solo); no es para subir,
  solo dejar que el servicio lo escriba en una ruta con permiso de escritura.

---

## 3. Replantear cómo se guardan/numeran los tickets bajo alta carga

> El usuario marcó: "como se arman hoy no sé si es la manera mejor".
>
> **NUMERACIÓN: RESUELTO (2026-06-05).** Queda abierta solo la parte de
> **throughput bajo carga** (más abajo, punto 1 de "Preocupación a validar").
>
> **NOTA:** el usuario reasignó "ítem 3" al **script de instalación/puesta en
> marcha** (ver `deploy/`, HECHO 2026-06-05): `install.ps1` (DB + Django + npm) +
> `register_tasks.ps1` (reinicio semanal de Memurai domingos 03:00 + autostart de
> parking.ps1 al bootear) + `restart_memurai.ps1`. El throughput sigue abierto y
> de baja prioridad (requiere medir con carga real en prod).

### Numeración — HECHO
- `ticket_number` pasó de `@property` derivada del id global a **campo persistido,
  único e indexado** (`apps/ticket/models.py`). Formato nuevo:
  `T{AAMMDD}{NNNN}` (ej. `T2606050042`), **secuencia que reinicia cada día**.
- Secuencia diaria atómica vía `next_daily_ticket_seq()` (Postgres
  `INSERT ... ON CONFLICT ... RETURNING`, sin lock sostenido). Asignada en
  `Ticket.save()` → cubre las 3 rutas de creación.
- Migración `0017_persist_ticket_number.py`: crea `TicketDailyCounter` y agrega el
  campo `unique`. **Sin backfill**: la 2.0.0 arranca en una base limpia (otro
  parking), así que no hay tickets viejos que migrar; el campo nace vacío y
  `save()` lo completa en cada alta.
- Sitios de salida (QR/RFID/search) ahora **buscan por el campo** en vez de
  parsear el id; el barcode sigue llevando el id (la salida por barcode usa el id,
  que no cambia).

### Estado original (referencia)
- Era `@property` (`f"T{YYYYMMDD}-{self.id:06d}"`) derivada del PK autoincrement
  global → crecía sin techo y obligaba al padding a 6. No colapsaba, solo se alargaba.

### Preocupación a validar
"Hacerlos más largos si el flujo de creación es mayor y que no colapse." Hay que
separar dos cosas distintas:

1. **Throughput del camino de creación** (lo más probable que sea el cuello real):
   `create_ticket_from_pedestal` (`apps/ticket/api/views.py`) hace INSERT + abrir
   barrera + print en el request, y dispara el enriquecimiento OCR en hilo daemon.
   Bajo ráfagas (varios autos juntos / varios pedestales) el límite es:
   - los 16 threads de Waitress (`parking.ps1`),
   - el pool de conexiones a Postgres (`CONN_MAX_AGE=60`, `max_connections=100`),
   - y el publish a Redis (ya centralizado en `core/redis_pool.py`).
   → Medir primero: ¿se cae por threads agotados, por DB, o por la impresora
     bloqueando? No optimizar a ciegas.

2. **Esquema de numeración**: ¿el `T{fecha}-{id}` global alcanza, o se necesita
   secuencia **por día** o **por estación/pedestal** (ej. para conciliación o
   requisito fiscal/operativo)? Esto define si hay que dejar de derivar del `id`.

### Opciones a evaluar (numeración)
- **A) Dejar el id autoincrement** (actual). Simple, sin colisiones, escala bien.
  Solo cambiar el formato de presentación si se quiere algo más largo/legible.
- **B) Campo `ticket_number` persistido + secuencia propia** (por día o por
  estación) generada con `select_for_update` o una secuencia de Postgres dedicada.
  Permite numeración reiniciable por día y conocer el número antes del print, pero
  agrega contención de escritura (el punto que el usuario teme que "colapse").
- **C) Número precalculable sin tocar BD** (ej. UUID corto / snowflake-like con
  timestamp + id de estación). Evita contención, escala horizontalmente a N
  pedestales, pero el número deja de ser secuencial humano-amigable.

### Recomendación preliminar
Antes de cambiar nada: **medir el camino de creación bajo carga** (cuántos
tickets/seg aguanta hoy y qué recurso se satura). Lo más probable es que el
esquema de numeración esté bien y el trabajo real sea endurecer el throughput
(p.ej. mover el print 100% fuera del request, lo que ya está parcialmente hecho
con `PRINTER_WAIT_CONFIRMATION=False`, y revisar el tamaño del pool DB). Decidir
B/C solo si hay un requisito de numeración que el id global no cumple.

---

## 4. Setup por máquina simplificado (transversal a 1 y 2) — HECHO (2026-06-05)

Página **"Puesta en marcha"** (`/settings/setup/`, `SetupView` + card destacada en
el índice de settings) = checklist que junta todos los pasos de config con estado
(hecho / pendiente / opcional) y link a cada panel:
- Datos del parking (settings_general) — obligatorio
- Tipos de vehículo + Tarifas (tariff.index) — obligatorios
- Ticket impreso (settings_ticket) — opcional
- Facturación AFIP: CUIT + certificados (billing.fiscal_config) — done si cargados
- Cámaras OCR (settings_ocr) — done si hay alguna activa
- Usuarios (settings_users)

Calcula obligatorios completos → "Listo para operar". Meta cumplida: instalar y
dejar operativo desde el navegador (el `.env`/DB lo arma `deploy/install.ps1`).

---

## 5. Sistema modular (feature flags por módulo) — base HECHA (2026-06-05)

Objetivo: el sistema es un **paquete base** (parking) al que se le enchufan módulos
opcionales (ej. **lavadero**, un sistema casi autónomo). Si un módulo está
desacoplado/apagado, sus reportes / config / navegación NO se muestran. La
activación es de **ADMIN (superusuario, Django admin)** — NO del panel del operador
que usa cada negocio.

### Hecho
- Modelo `SystemModule` (apps/settings): key, name, is_active, is_core, order.
  Sembrado (migración `settings/0009`): parking/reports/cashier/billing (core,
  siempre on) + **lavadero (opcional, inactivo)**. Toggle en **Django admin**
  (`SystemModuleAdmin`: core no editable, no add/delete; opcionales con `is_active`).
- Helper `apps/settings/modules.py`: `is_module_enabled(key)` (core siempre True;
  opcional según BD, fail-closed) + `get_active_module_keys()`. Context processor
  `apps.settings.context_processors.active_modules` → en templates:
  `{% if 'lavadero' in active_modules %}`.
- Reportes (card "Reportes" activada en settings/index → `reports.index`,
  `dashboard/reports.html`): hub con cards por área (parking, caja, clientes,
  facturación) reusando los endpoints del dashboard (`?format=xlsx`). La sección
  **Lavadero solo aparece si el módulo está activo**. Card "Notificaciones" OCULTA.

### Pendiente
- Construir la app `lavadero` real (modelos/captura de datos + sus reportes) cuando
  se decida; el gating ya está listo (`is_module_enabled('lavadero')`).
- Aplicar el mismo gating a más lugares si hace falta (nav lateral, cards de config
  de cada módulo opcional).
- Nota: el toggle vive en Django admin (superuser). Asume que el rol "ADMIN" del
  negocio NO es superusuario Django → solo el proveedor activa módulos.

## 6. Por completar
<!-- Agregar acá lo que falte revisar/mejorar. -->
- [ ] Throughput del camino de creación de tickets bajo carga (medir en prod).
