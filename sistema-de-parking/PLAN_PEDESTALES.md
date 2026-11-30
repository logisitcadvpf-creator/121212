# Plan técnico — Pedestales dinámicos (2.0)

> Estado: plan aprobado, pendiente de implementar.
> Objetivo: pasar de 3 pedestales con cableado **hardcodeado** (1 entrada-hora + 1 abonados + 1 salida)
> a un parking **configurable**: **2 entradas mixtas + 1 salida mixta**, sin nada hardcodeado,
> administrable desde un formulario en el panel.

---

## 1. Contexto y objetivo

El parking nuevo tiene **2 entradas** y **1 salida**, todas compartidas entre
público por hora y abonados:

- **Entradas (×2):** público toca botón → ticket impreso; abonado → barrera sola (OCR o RFID).
- **Salida (×1):** ticket QR/barcode pagado o abonado (OCR/RFID) → barrera sola; con ventana de 20 min.
- **Todos** los pedestales llevan lector RFID; **solo las entradas** llevan impresora.
- Cada pedestal tiene su **propia identidad** (slug, device_id de barrera, station_id de impresora, cámaras).

Todo debe ser **configurable por formulario** (CRUD de pedestales en settings), porque el `device_id`
y los canales atraviesan muchas capas y hoy están dispersos/hardcodeados.

---

## 2. Decisiones cerradas

| Tema | Decisión |
|---|---|
| Entradas | 2 instancias mixtas = **1 vista parametrizada por slug** (`/entrada/<slug>`) |
| Salida | 1 instancia mixta = **reusar** `SalidaHoraView` / `salida_hora.js` |
| RFID | En los 3 pedestales |
| Impresora | Solo en las 2 entradas (cada una su `station_id`) |
| OCR | **Sí**. Ruteo por canales `pedestal:<slug>:*` |
| Cámaras por entrada | **2**: patente (doble función: ticket + abonado) + categoría |
| Cámara salida | **1**: patente (abonado + match de ticket cerrado) |
| Captura de fotos | **Async, nunca bloquea la impresión** (prioridad = imprimir rápido) |
| Abono vencido | **Abre igual** la barrera, con mensaje prolijo |
| Salida ticket impago | No abre → "Abone en caja" |
| Config | **Form CRUD de pedestales** = única fuente de verdad |
| Caja | Botones de barrera **dinámicos** (uno por barrera) |

---

## 3. Arquitectura objetivo

```
                 ┌─────────────────────────────────────────────┐
                 │  FORM Pedestal (BD) = ÚNICA FUENTE DE VERDAD │
                 │  slug · kind · device_id barrera (+exit) ·   │
                 │  relay · canal barrera · station_id impresora│
                 │  cámara_patente · cámara_categoría · activo  │
                 └───────────────┬─────────────────────────────┘
            (todo resuelve por slug → device_id vía Pedestal.resolve)
   ┌──────────────┬──────────────┼───────────────┬──────────────────┐
   ▼              ▼              ▼               ▼                  ▼
BACKEND web    CAJA/UI       ESTADO Redis     OCR              CLIENTE IO (repo `pedestal`)
api/ticket     botones N     barrier:state:   pedestal_entrada exa_io_minimal.py (device_id)
settings/views barrierCtrl   <device_id>      _abonados.py     printer.py (station_id)
                                              auto_exit_barrier
                                              ocr_enrichment
```

Flujo ENTRADA (dos caminos independientes):

```
ABONADO (pasivo)                         PÚBLICO (activo)
 cám. patente lee continuamente           usuario toca BOTÓN
 ¿match abonado? → "¡Bienvenido!"          1) crea ticket + 2) IMPRIME + 3) barrera   (rápido)
                  + barrera sola           4) async: captura 2 cámaras + enriquece + SSE
 (vencido → abre igual + aviso)           (si las cámaras fallan, NO frena nada)
 fallback OCR falla → tarjeta RFID
```

Flujo SALIDA (reusar lo existente):

```
OCR patente → ¿abonado? → barrera sola
            → ¿ticket cerrado/pagado ≤20 min? → barrera sola   (auto_exit_barrier, ya hecho)
patente no legible → apoya TICKET en lector → ¿pagado? → barrera | "Abone en caja"
abonado → tarjeta RFID → barrera sola
```

---

## 4. Modelo de datos

### 4.1 Cambios en `apps/settings/models.py` → `Pedestal`

Agregar:

- `kind` nuevo choice: `KIND_ENTRADA_MIXTA = 'ENTRADA_MIXTA'` ("Entrada mixta (ticket + abonados)").
  (La salida reusa `KIND_SALIDA_HORA`, que ya es mixta.)
- `barrier_command_channel = CharField(default='barrier:command')` — canal Redis de barrera, normalmente compartido; expuesto para flexibilidad.
- `camera_patente = CharField(blank=True)` — cámara doble función (enriquece ticket + detecta abonado). ⚠ debe coincidir con el nombre que reporta el OCR.
- `camera_categoria = CharField(blank=True)` — cámara de categoría/clasificación (solo entradas).

> Alternativa considerada: FK a `OCRCamera`. Se descarta por ahora — `camera_*` como string
> casa con el contrato actual (`ocr_enrichment.resolve_camera` ya trabaja con nombres) y evita
> acoplar el alta de pedestal a tener cámaras cargadas. Migrable a FK más adelante.

Métodos derivados (ya existen, no cambian): `channel_events`, `channel_barrier_event`,
`channel_latest_detection` (todos `pedestal:<slug>:*`). Extender `as_config()` con los campos nuevos.

`DEFAULTS`: **dejar de sembrar el cableado del cliente por código.** Mantener `ensure_defaults()`
solo como *fallback* idempotente de los 3 históricos (compatibilidad con master). El cableado real
de se carga **desde el form**. Documentar esto en el docstring.

### 4.2 Migración

`apps/settings/migrations/0011_pedestal_barrier_command_channel_and_more.py`:
- `AddField` de `barrier_command_channel`, `camera_patente`, `camera_categoria`.
- `AlterField` de `kind` (nuevo choice).
- Data migration opcional (solo seed defaults vía `ensure_defaults`, no datos del cliente).

---

## 5. Fases de implementación (ordenadas)

### Fase 1 — Modelo + migración  *(base de todo)*  ✅ HECHA
- [x] `apps/settings/models.py`: campos nuevos en `Pedestal` (`barrier_command_channel`, `camera_patente`, `camera_categoria`) + nuevo `kind ENTRADA_MIXTA` + `as_config()` extendido.
- [x] `0011_pedestal_barrier_command_channel_and_more.py` generada y aplicada.
- [x] `apps/settings/admin.py`: fieldsets con campos nuevos + canales derivados read-only + avisos de contrato externo.
- [x] Verificado: `migrate` OK, `check` sin issues, `as_config()` devuelve campos + canales por slug.

### Fase 2 — Form CRUD de pedestales (panel settings)  ✅ HECHA
- [x] `apps/settings/serializers.py`: `PedestalSerializer` (todos los campos + `kind_display` + canales derivados read-only + validación de slug único).
- [x] `apps/settings/views.py`: `PedestalListView`, `PedestalDataTableView`, `PedestalCreate/Detail/Update/DeleteAPIView` (patrón Hardware, permisos `settings.*_pedestal`).
- [x] `apps/settings/urls.py`: rutas `settings/pedestals/…` y `settings/api/pedestals/…`.
- [x] `templates/settings/pedestals/index.html`: tabla + modal con fieldsets (Identidad/Barrera/Impresora/Cámaras), **avisos de contrato externo** y preview de canales por slug.
- [x] `src/js/views/settings/pedestals/index.js`: CRUD (DataTable server-side + modal create/edit + delete + preview de canales).
- [x] Navegación: tarjeta "Pedestales" en `templates/settings/index.html` (gated por `perms.settings.change_pedestal`).
- [x] Verificado: `check` OK, build webpack OK (`static/build/js/views/settings/pedestals/index.js`), serializer (create/kind_display/canales/slug único) y URLs reversean.

### Fase 3 — Backend (slug-aware completo)  ✅ HECHA
- [x] `apps/ticket/api/views.py` → `validate_rfid`:
  - `ENTRADA_MIXTA` en la rama de **abonado**; **vencido abre igual** + respuesta con `subscription_end`/`is_expired`; mensaje entrada/salida por `is_entry`.
  - `ENTRADA_MIXTA` en la lógica de tarjeta maestra: cámara desde `_ped.camera_patente` y SSE a `_ped.channel_events` (por slug) con fallback legacy.
  - `_save_manual_captures`: `ENTRADA_MIXTA` tratado como entrada.
- [x] `create_ticket_from_pedestal`: `enrich_entry_ticket_async(ticket.id, pedestal_slug=ped_slug)`. Camino crítico (crear→imprimir→barrera) **sin tocar**.
- [x] `apps/ticket/ocr_enrichment.py`: `enrich_entry_ticket_async(ticket_id, pedestal_slug=None)` + helper `_pedestal_cameras()`; `_apply_ocr_to_entry_ticket` resuelve cámaras del **Pedestal** (slug) → rol global → fallback. Captura en paralelo intacta.
- [x] `MasterCard.PEDESTAL_CHOICES` + `ENTRADA_MIXTA` (migración `0018`).
- [x] Verificado: `migrate` OK, `check` sin issues, resolución de cámaras por slug confirmada (rollback).

### Fase 4 — Vista ENTRADA MIXTA + JS + template  ✅ HECHA
- [x] `apps/home/views.py`: `EntradaMixtaView(TemplateView)` (por slug) resuelve `Pedestal` (kind `ENTRADA_MIXTA`) e inyecta slug/nombre. + `PedestalSSEView` (SSE por slug → `pedestal:<slug>:events`).
- [x] `apps/home/urls.py`: `entrada` y `entrada/<slug>` + `api/pedestal/<slug>/events/`.
- [x] `templates/home/entrada_mixta.html`: botón (público) + input RFID oculto + vista `abonado-view` (patente/estado/aviso) + audios + master/processing/thanks/error. Inyecta `PEDESTAL_SLUG`, `PEDESTAL_CREATE_URL`, `RFID_VALIDATE_URL`, `PEDESTAL_SSE_URL`. Reusa CSS de entrada por hora.
- [x] `src/js/views/home/entrada_mixta.js`: fusión botón→create (processing/thanks/error) + RFID wedge (master/abonado/silencio) + SSE OCR (abonado). Idle muestra ambas opciones; **abono vencido → bienvenido + aviso** (no bloquea). Guard `isBusy` evita que SSE/RFID pisen un flujo activo.
- [x] Build webpack OK (`static/build/js/views/home/entrada_mixta.js`).
- [x] Verificado: `check` OK, URLs reversean, template renderiza 200 (con y sin slug) con SSE por slug correcto.
- ⏳ Depende de Fase 7 para recibir detecciones OCR por SSE (hasta entonces el RFID ya funciona).

### Fase 5 — SALIDA (reusar + por slug)  ✅ HECHA
- [x] `SalidaHoraView`: resuelve el Pedestal (kind `SALIDA_HORA`) e inyecta `pedestal_slug` (fallback `'SALIDA'`). + ruta `salida-por-hora/<slug>`.
- [x] `salida_hora.html`: inyecta `SALIDA_SLUG`. `salida_hora.js`: la validación RFID manda `SALIDA_SLUG` (antes literal `'SALIDA'`) → usa el device_id del pedestal configurado.
- [x] `validate_rfid`: `SALIDA_HORA` agregado a la rama de **abonado** y al bloque de tarjeta maestra (una salida configurada por slug se reconoce como salida de abonados).
- [x] `force_open_barrier`: la notificación de "apertura manual" a la pantalla de salida vale para la salida configurada (kind `SALIDA_HORA`) además del device legacy.
- [x] Verificado: `check` OK, build OK, render 200 con `SALIDA_SLUG=salida-hora`.
- Nota: la pantalla de salida usa **polling de barrier-event** (no SSE), y hay **1 sola salida**, así que se mantiene la key global `salida_abonados:barrier_event` (sin per-slug). `auto_exit_barrier.py` (auto-salida por ticket cerrado, ventana 20 min) queda intacto.

### Fase 6 — CAJA: botones de barrera dinámicos  ✅ HECHA (corregida)
- [x] `apps/settings/context_processors.py`: `barrier_pedestals` (uno por pedestal activo; bidireccional → 2 botones; vacío si anónimo). Registrado en `core/settings.py`.
- [x] **Los botones viven en `templates/ticket/panel/index.html`** (no en el sidebar): loop sobre `barrier_pedestals` → 3 botones `.panel-barrier-btn` (Entrada 1, Entrada 2, Salida), reemplazando los legacy Entrada/Salida/Abonados.
- [x] `src/js/views/ticket/panel/index.js`: handler delegado `.panel-barrier-btn` → `force-open-barrier` con `{pedestal, direction}`. Quitada la acción por fila "Abrir barrera" (abonados) y sus bindings legacy.
- [x] `templates/components/aside.html`: **removidos** los botones que había agregado (eran el duplicado que mostraba 4 barras).
- [x] `barrierControl.js` quedó refactor a instancia-por-botón (reutilizable), aunque el panel usa su propio handler vía `force-open-barrier`.
- [x] **Defaults corregidos**: `Pedestal.DEFAULTS` ahora es el layout (entrada-1, entrada-2, salida) + migración `0012_pedestal_defaults` que borra los legacy (entrada-hora/salida-hora/abonados) y siembra los 3.
- [x] Verificado: `migrate` OK, `check` OK, build OK; quedan exactamente **3 pedestales/botones** (Entrada 1, Entrada 2, Salida).

### Fase 7 — OCR script (generalización por slug)  ✅ HECHA
- [x] `pedestal_entrada_abonados.py`: quitados `DEVICE_ID`/`CAMERA_NAMES`/`BROWSER_KEYS` hardcodeados → `LEGACY_ROUTING` solo como fallback.
- [x] `_load_routing()` arma `camera → {slug, direction, device_id, relay, command_channel, channel_events, channel_latest}` desde los `Pedestal` activos (cámara = `camera_patente`; dirección por `kind`; salida bidireccional usa `barrier_device_id_exit`). Fallback legacy si no hay pedestales.
- [x] Helpers `_route` / `_is_entrada` / `_is_salida`; reemplazadas TODAS las comparaciones `camera_name == 'Entrada/Salida abonado'` (~17) y `CAMERA_NAMES`.
- [x] `publish_browser_detection` publica a `pedestal:<slug>:events` / `:latest_detection`; `open_barrier(…, camera_name)` usa device/relay/canal ruteados.
- [x] **Cooldown de barrera POR device_id** (abrir entrada-1 no bloquea entrada-2 ni salida); `handle_manual_open` aplica a todos los devices.
- [x] **Entrada con abono vencido → ABRE con aviso** (decisión del cliente; antes bloqueaba).
- [x] Recarga de ruteo periódica en el loop (editar el form aplica sin reiniciar) + `close_old_connections()`.
- [x] Fix: banner sin caracteres no-cp1252 (evita UnicodeEncodeError en consola Windows).
- [x] Verificado: `py_compile` OK; ruteo fallback (legacy) y (per-slug/per-device) probados con filas reales + cleanup.

### Fase 8 — Cliente IO (repo `M:\PROYECTOS\LEAN\pedestal`)
- [ ] Configurar **2 instancias de entrada** (`exa_io_config.json`): distinto `device_id`, COM, impresora.
- [ ] `run_browser.bat` → URL `/entrada/<slug>` de cada entrada.
- [ ] RFID: sin cambios (keyboard-wedge en el navegador).
- [ ] Verificar que `device_id`/`station_id` **coinciden** con el form (contrato externo).

### Fase 9 — Mensajes y pulido  ✅ HECHA
- [x] **Entrada**: aviso de abono vencido ya implementado en Fase 4 (`renderAbonado` → notice rojo "Su abono venció el … — Renuévelo en caja"; amarillo si por vencer). Abre igual.
- [x] **Salida**: `salida_hora.js` `showSuccess(result)` ahora muestra el aviso de vencimiento usando `is_expired`/`subscription_end` de la respuesta RFID (Fase 3) — sale igual con "Abono vencido el … · Renuévelo en caja" + ticker informativo + reset más largo. Helper `formatExitDate`.
- [x] Sonidos: estado vencido usa tono informativo (`por-vencer`), no alarmante.
- [x] Logs/auditoría: `validate_rfid` loguea pedestal+vencido; `create_ticket` el slug; el script OCR el device por comando. Suficiente con el contexto nuevo.
- [x] Verificado: `check` OK, build OK (entrada_mixta + salida_hora).

---

## 6. Contratos externos a sincronizar (checklist por pedestal)

Estos valores viven **mitad en BD (form), mitad en archivos de cada PC** y DEBEN coincidir:

| Valor | En el form (BD) | Debe coincidir con |
|---|---|---|
| `barrier_device_id` | Pedestal | `device_id` de `exa_io_config.json` y key `barrier:state:<id>` |
| `printer_station_id` | Pedestal | estación de `printer_config.json` |
| `camera_patente` / `camera_categoria` | Pedestal | nombre que reporta el OCR |
| `barrier_command_channel` | Pedestal | canal que escucha `exa_io_minimal.py` (default `barrier:command`) |

El form debe **mostrar estos avisos** y, si es posible, validar contra `HardwareDevice`/OCR.

---

## 7. Riesgos y cuidados

- **No tocar el camino crítico de impresión** (`create_ticket_from_pedestal:417-487`): la captura de
  fotos es async y best-effort. La prioridad es la velocidad de impresión de la versión anterior.
- **Compatibilidad con master:** `Pedestal.resolve()` y `ensure_defaults()` deben seguir devolviendo
  los defaults históricos si no hay config → instalaciones existentes no se rompen.
- **Canales legacy:** mantener `entrada_abonados:*` / `salida_abonados:*` como fallback mientras se
  migra el ruteo a `pedestal:<slug>:*`, para no romper pantallas/servicios a medio migrar.
- **`device_id` desincronizado** = barrera muda + estado UNKNOWN en caja. Es el error más probable;
  por eso el form lo destaca.
- **OCR multi-cámara:** validar que el OCR reporta nombres únicos por entrada (cám. patente 1 ≠ 2).

---

## 8. Verificación / testing

- [ ] `test_pedestal.py` del repo cliente: prueba Redis + Arduino + impresora por instancia.
- [ ] Entrada: botón → ticket impreso rápido + barrera; abonado por OCR → Bienvenido + barrera;
      abonado por RFID (OCR caído) → Bienvenido; vencido → abre + aviso.
- [ ] Salida: QR pagado → abre; QR impago → "Abone en caja"; abonado RFID/OCR → abre;
      auto-salida por OCR (ticket cerrado ≤20 min) → abre.
- [ ] Caja: botón por barrera abre la correcta; estado refleja `barrier:state:<id>`.
- [ ] Form: alta de pedestal nuevo → aparece pantalla kiosk, botón en caja y ruteo OCR sin tocar código.

---

## 9. Orden recomendado

`Fase 1` → `Fase 3` (backend slug-aware) → `Fase 2` (form) → `Fase 4` (entrada) →
`Fase 7` (OCR) → `Fase 5` (salida per-slug) → `Fase 6` (caja) → `Fase 8` (cliente) → `Fase 9` (pulido).

Razonamiento: el modelo y el backend slug-aware habilitan todo lo demás; el form se puede probar
apenas el modelo existe; entrada + OCR son el núcleo nuevo; salida/caja son ajustes sobre lo existente.
