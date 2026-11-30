# Configuración del OCR

Toda la configuración vive en **`src/camera_config.json`** (se lee al iniciar y se
guarda desde el botón **⚙ Ajustes**). No hace falta tocar código para reconfigurar
cámaras, categorías, rendimiento ni el reconocimiento de patente.

> **Aplicar cambios (desde v2.2.0, sin detener):** el botón **⚙ Ajustes** se puede
> usar con el sistema corriendo. Al guardar, cada cambio se aplica de la forma menos
> invasiva:
>
> | Qué cambia | Cómo se aplica |
> |---|---|
> | Skip, Promediar, filtros de patente (🧩), rol, URL de la API, limpieza de logs | **En caliente**: ninguna cámara deja de leer |
> | Nombre, URL, tipo, motor, CPU/GPU, grupo, activa/inactiva | Se reinicia **solo esa cámara** (unos segundos); las demás siguen leyendo |
> | Categorización de vehículos | Se reinician **solo las cámaras de vehículo** |
> | Agregar o quitar cámaras | Pide confirmación y reinicia **todas** las cámaras |
>
> El resumen de lo aplicado queda en el log global. Si se edita el JSON **a mano**,
> sí hay que hacer **Detener → Iniciar**.

---

## 1. Estructura general de `camera_config.json`

```jsonc
{
  "device_id": "OCR",                 // ID único del dispositivo (ver §7 Redis)
  "api_endpoint_url": "http://localhost:8000/api/ticket/ocr-detection/",
  "log_clear_interval_minutes": 10,   // limpia logs de la UI cada N min (0 = nunca)
  "cameras": [ /* §2 */ ],
  "vehicle_classification": { /* §3 */ },
  "plate_recognition": { /* §4 */ },
  "performance": { /* §5 */ },
  "console_log": { /* §6 */ }
}
```

---

## 2. Cámaras (`cameras[]`)

Una entrada por cámara. **Agregar la cámara N+1 es solo sumar un objeto acá** (o
con el boton "➕ Añadir Cámara" en Ajustes); el resto del sistema escala solo.

| Campo | Tipo | Default | Descripción |
|---|---|---|---|
| `name` | string | — | Nombre único. **Debe coincidir con el nombre que espera el parking** (ver §8). |
| `url` | string | — | URL RTSP del stream. |
| `processing_type` | `"plate"` \| `"vehicle"` | — | `plate` = lee patente; `vehicle` = categoriza vehículo. |
| `plate_engine` | `"fast_alpr"` \| `"legacy_cv"` | `"fast_alpr"` | Solo aplica si `processing_type: "plate"`. `fast_alpr` = motor nuevo (detector YOLO + OCR especializado). `legacy_cv` = motor original de `LPR-2.0.0` (Canny+contornos+EasyOCR), elegible por cámara desde Ajustes ("Motor:"). Necesita el paquete `easyocr` instalado. |
| `device` | `"gpu"` \| `"cpu"` | `"gpu"` | Dónde corre el modelo. GPU recomendado; cae a CPU si no hay CUDA. |
| `frame_skip` | int (string) | `"10"` (plate) | Procesa 1 de cada N frames. **Subirlo baja CPU** (ver §5). |
| `averaging_enabled` | bool | `true` | Publica la moda de varias detecciones en vez de cada una. |
| `enabled` | bool | `true` | `false` = no se inicia la cámara (sin borrarla). |
| `role` | string | `""` | Rol en el flujo del parking (ver §8). Se publica en el heartbeat. |
| `detection_group` | string | `""` | Carril/grupo: cámaras del mismo grupo comparten detección (patente+vehículo). Vacío = comparten todo el dispositivo. |
| `roi_points` | array | — | Polígono de región de interés (se edita con los botones "ROI Polígono"). |
| `filter_rules` | objeto | ver §2b | Solo aplica si `processing_type: "plate"`. Reglas de filtro de patentes: tamaño (distancia), sentido, confianza del OCR y patente completa, combinadas con Y / O (botón "🧩 Filtros" de la fila de la cámara en Ajustes). |

**`detection_group` (carriles):** si tenés, por ejemplo, una cámara de patente y
una de categorización que son del **mismo carril**, ponéles el mismo grupo (`"A"`)
para que compartan la lectura. Otro carril con su propio grupo (`"B"`) no se mezcla.
Sin grupo = comportamiento histórico (todas comparten a nivel dispositivo).

---

## 2b. Reglas de filtro de patentes por cámara (`filter_rules`)

**Nuevo en v2.2.0.** Reemplaza a los filtros separados de tamaño
(`plate_size_filter`) y de sentido (`direction_filter`). Las configuraciones
que tengan esos filtros viejos **se convierten solas** al abrir el OCR, a reglas
equivalentes, así ninguna cámara cambia de comportamiento. Al guardar desde
Ajustes, el archivo queda con el formato nuevo.

### Cómo funciona

Cada cámara tiene una lista de **casos** unidos por **"O"**. Cada caso tiene
**condiciones** unidas por **"Y"**. La patente se publica si cumple **al menos
un caso**; un caso se cumple si se cumplen **todas** sus condiciones. **Sin
casos, se publica todo** (filtro desactivado).

Ejemplo: una salida que lee a los autos que **vienen** desde lejos, o a
cualquier auto que ya esté **cerca**, venga como venga:

```
Caso 1:  Sentido = Viene hacia la cámara   Y   Tamaño >= 0.04
   O
Caso 2:  Tamaño >= 0.10
```

```jsonc
"filter_rules": {
  "cases": [
    {"conditions": [{"type": "direction", "value": "approaching"},
                    {"type": "size", "op": ">=", "value": 0.04}]},
    {"conditions": [{"type": "size", "op": ">=", "value": 0.10}]}
  ],
  "direction": {                  // seguimiento del sentido (solo si algún caso usa "direction")
    "min_observations": 3,        // lecturas del mismo vehículo para decidir el sentido (mínimo 2)
    "min_change_ratio": 0.10,     // cambio de tamaño para considerar que se mueve (0.10 = 10%)
    "track_timeout_seconds": 2.0  // segundos sin verlo para darlo por terminado
  },
  "debug_enabled": false          // "modo prueba": ver abajo
}
```

### Condiciones disponibles

| Tipo (`type`) | En pantalla | Valores | Qué mide |
|---|---|---|---|
| `size` | Tamaño de patente (alto/video) | `op` `>=` / `<=`, `value` 0.0–1.0 | Alto de la patente / alto del video. **Más grande = más cerca.** No depende de la resolución de la cámara. |
| `direction` | Sentido | `approaching` (viene), `leaving` (se va), `undetermined` (quieto / sin determinar) | Se deduce de cómo cambia el tamaño de la patente entre lecturas: si crece, viene; si se achica, se va. |
| `confidence` | Confianza del OCR | `op` `>=` / `<=`, `value` 0.0–1.0 | Confianza de la lectura según el motor de patente. |
| `complete_plate` | Patente completa | `yes` / `no` | Si la lectura tiene formato de patente completa (AA999AA o AAA999). `no` = lecturas parciales. |

Para **agregar un tipo de condición nuevo** en el código: sumar una entrada en
`FILTER_CONDITION_TYPES` (`src/OCR.py`) y su evaluación en
`PlateRuleFilter._eval_condition`. El editor de Ajustes lo muestra solo.

### Sentido: lecturas retenidas

Si algún caso usa **Sentido**, las lecturas de un vehículo cuyo sentido todavía
no se sabe se **retienen**. Cuando el sentido se decide (normalmente en menos
de un segundo, con 3 lecturas) o el vehículo deja de verse, se evalúan de
nuevo y se publican o descartan.
- Un caso que **no** depende del sentido (como el Caso 2 del ejemplo) publica
  **en el acto**, sin esperar.
- Un vehículo que llega y queda **quieto** antes de poder medirlo termina como
  "Quieto / sin determinar". Si querés que igual se publique, agregá un caso
  con `Sentido = Quieto / sin determinar` (es lo que hace la conversión de los
  filtros viejos que tenían "publicar si no se sabe el sentido").
- Las lecturas descartadas no llegan a Redis ni quedan como "última patente"
  de la cámara (no se asignan a un ticket).

### Modo prueba (`debug_enabled`)

Con "🧪 Modo prueba" tildado en el editor de filtros:
- En el **video**, cada patente muestra su tamaño, sentido y cambio de tamaño
  (`AB123CD 6.2% VIENE +35%`). El color del recuadro indica el resultado:
  **verde** = publicada, **amarillo** = retenida (esperando el sentido),
  **rojo** = descartada.
- En la pestaña **Debug**, una línea por lectura con el resultado y el motivo
  (`DESCARTADA (caso 1 no (Sentido = Viene hacia la cámara); caso 2 no (Tamaño
  de patente (alto/video) >= 0.1))`) y un resumen al terminar cada vehículo.

Flujo recomendado para una cámara nueva: tildar el modo prueba **sin casos**,
mirar tráfico real en los dos sentidos y anotar los tamaños y sentidos que
aparecen; recién después armar los casos.

### Motor clásico (`legacy_cv`)

Con el motor clásico, si el tamaño de un candidato no puede cumplir **ningún**
caso, ni siquiera se lee con EasyOCR (ahorro de procesador, igual que hacía el
filtro de tamaño viejo).

---

## 3. Localización de vehículos (`vehicle_classification`)

**LPR PRUEBAS CATEGORIZACION:** la categoría final ya NO se calcula acá con un
corte de aspect ratio — la decide el clasificador entrenado en
`vehicle_classifier/model/` (ver su README). Lo que queda en este JSON (y en
Ajustes → "🚗 Localización de Vehículos (YOLO)…") es solo la etapa previa: qué
clases YOLO se consideran candidatas a "vehículo" (para recortarlas y mandarle
el recorte al clasificador) y con qué confianza.

```jsonc
"vehicle_classification": {
  "global_confidence_threshold": 0.2,   // confianza mínima global de YOLO
  "classifier_confidence_threshold": 0.5, // confianza mínima del clasificador
  "categorization_mode": "classifier",  // "classifier" | "legacy_truck" | "mixed_truck"
  "classes": [
    { "yolo_class": "car", "confidence_threshold": 0.4 },
    { "yolo_class": "truck", "confidence_threshold": 0.3 },
    { "yolo_class": "bus", "confidence_threshold": 0.4 },
    { "yolo_class": "motorcycle", "confidence_threshold": 0.4 },
    { "yolo_class": "bicycle", "confidence_threshold": 0.4 }
  ]
}
```

- El clasificador devuelve una de: `Auto, Camioneta, SUV, Pickup, Moto, Bicicleta`.
- Si su confianza no llega a `classifier_confidence_threshold`, se publica
  **`Vehiculo`** genérico en vez de arriesgar una categoría específica
  equivocada (pasa por ejemplo con un bus: YOLO lo localiza como `bus`, pero
  el clasificador no tiene esa clase, así que cae a `Vehiculo`).
- ⚠️ **El resultado viaja al parking igual que antes.** Si cambian las
  categorías (nuevas: `SUV`, `Bicicleta`, `Vehiculo`), hay que actualizar
  `OCR_VEHICLE_TYPE_MAP` en Django — ver §8c, **todavía no está hecho** (fuera
  de alcance de este cambio, que se limitó al OCR).

### `categorization_mode` — 3 modos (editable desde Ajustes → "🚗 Localización de Vehículos…")

Solo cambia cómo se trata específicamente la clase YOLO `truck`. Todo lo
demás (`car`, `bus`, `motorcycle`, `bicycle`) siempre usa el clasificador,
en los 3 modos por igual.

| Modo | Qué hace con `truck` |
|---|---|
| `classifier` (default) | Pasa por el clasificador entrenado, entre las 6 categorías, igual que las demás clases. |
| `legacy_truck` | Siempre `"Pickup"` directo, sin clasificador — comportamiento original de `LPR-2.0.0`. |
| `mixed_truck` | Pasa por el clasificador; si da `Auto` → queda `Auto`; si da `SUV`/`Camioneta`/`Pickup` → se colapsa a `Pickup`; si da `Moto`/`Bicicleta` (inconsistente para una caja que YOLO ya tipificó como `truck`) → cae a `Vehiculo` genérico. |

---

## 4. Reconocimiento de patente (`plate_recognition`)

Spike para evaluar un modelo secundario especializado en patentes argentinas
(`fast-plate-ocr`), bueno con las viejas (LLL NNN) y nuevas (LL NNN LL).

```jsonc
"plate_recognition": {
  "secondary_enabled": false,                          // corre fast-plate-ocr en paralelo
  "secondary_model": "argentinian-plates-cnn-synth-model",
  "ensemble": false                                    // placeholder (aún sin efecto)
}
```

- Con `secondary_enabled: true` se corre el modelo secundario sobre las **mismas
  ROIs** que EasyOCR y se loguea la comparación en `src/logs/ocr_info.log`
  (`[COMPARE] EasyOCR='...' | fast-plate='...'`). **No cambia lo que se publica.**
- Requiere `fast-plate-ocr` instalado (está en `requirements.txt`). Si falta, queda
  deshabilitado con un warning (no rompe). La 1ª vez descarga el modelo ONNX (internet).

---

## 5. Rendimiento (`performance`)

```jsonc
"performance": {
  "plate_reader_pool_size": 2,  // modelos EasyOCR en el pool compartido
  "max_plate_candidates": 8,    // tope de ROIs con OCR por frame (antes 20)
  "torch_num_threads": 0,       // 0 = no tocar; >0 limita hilos de torch
  "opencv_num_threads": 0       // 0 = no tocar; >0 limita hilos de OpenCV
}
```

### `plate_reader_pool_size` — paralelismo de OCR vs memoria

La **captura, decode y localización** de TODAS las cámaras corren siempre en
paralelo. El pool solo controla cuántas cámaras hacen el **OCR final** a la vez,
compartiendo K modelos en vez de uno por cámara.

| Valor | OCR en paralelo | Memoria |
|---|---|---|
| `1` | serializado (1 a la vez) | mínima (1 modelo) |
| `2` (default) | hasta 2 vías a la vez | 2 modelos |
| `3` | hasta 3 vías a la vez | 3 modelos |
| `0` | todas (1 modelo por cámara) | máxima |

> Una patente es visible ~1-2 s (muchos frames), así que con **2** se leen varias
> vías aunque lleguen autos casi juntos. Si tus vías se disparan las 4 exactamente
> a la vez y querés garantía total, subí a 3-4 (más memoria). Poca RAM → 1.

### Guía rápida de tuning

| Síntoma | Ajuste |
|---|---|
| Mucha RAM/VRAM | `plate_reader_pool_size` 1; pasar cámaras lentas a `enabled:false` |
| CPU al 100% | subir `frame_skip` (3→5/8); `torch_num_threads: 2`; bajar `max_plate_candidates` |
| Vías que tardan en leer con tráfico | subir `plate_reader_pool_size` (2→3) |
| Categorización lenta | `device: "gpu"` en la cámara de categorización |

---

## 6. Logs de consola (`console_log`)

```jsonc
"console_log": {
  "only_frame_requests": true, // true silencia el log del bucle de detección continua
  "cameras": []                // nombres a loguear; vacío = todas (si only_frame_requests=false)
}
```

Archivos en `src/logs/`: `ocr_info.log` (INFO, 14 días) y `ocr_warnings.log`
(WARNING+, 30 días).

---

## 7. Comunicación con el sistema parking (Redis)

El OCR **no llama HTTP al parking**: se comunican por **Redis (Memurai)** vía
pub/sub. El parking (Django) pide frames y el OCR responde; el OCR publica su
estado (heartbeat) y detecciones.

### Conexión

| Parámetro | OCR (publisher) | Django (cliente) |
|---|---|---|
| host | `localhost` | `REDIS_HOST` (.env, def. localhost) |
| port | `6379` | `REDIS_PORT` (def. 6379) |
| db | **`1`** | `REDIS_DB` (def. `0`) |
| password | **`CAMBIAR_CLAVE`** | `REDIS_PASSWORD` (.env) |

> **Importante:** el OCR está fijado a **db 1** y password **`CAMBIAR_CLAVE`** (en
> `OCR.py`, al crear `OCRRedisPublisher`). El **pub/sub de Redis es global a la
> instancia** (no por DB), así que los canales funcionan aunque las DB difieran;
> lo que **sí debe coincidir es host/puerto/password** (misma instancia de Redis).
> Si cambiás el password de Redis, hay que cambiarlo en **ambos** lados.

### Canales y keys

| Canal / key | Dirección | Para qué |
|---|---|---|
| `hardware:heartbeat` (pub/sub) | OCR → parking | Estado del dispositivo + cámaras (cada 5 s). |
| `hardware:status:<device_id>` (key, TTL 15 s) | OCR escribe | Último estado (db 1). |
| `ocr:frame:request` (pub/sub) | parking → OCR | Pedido de frame de una cámara. |
| `ocr:frame:response` (pub/sub) | OCR → parking | Frame + patente + tipo de vehículo. |
| `ocr:commands` (pub/sub) | parking → OCR | Comandos (ej. `clear_detection`). |
| `ocr:detections` (pub/sub) | OCR → parking | Cada detección (patente/vehículo) en vivo. |

### Heartbeat (OCR → parking)

```jsonc
{
  "device_id": "OCR",
  "action": "heartbeat",            // started | heartbeat | stopped
  "status": "running",
  "device_data": {
    "cameras": {
      "ocr 1": { "connected": true, "error": null, "role": "ENTRY_PLATE", "last_update": "..." },
      "Categorizacion": { "connected": true, "role": "ENTRY_CATEGORY", ... }
    }
  }
}
```

El parking guarda esto en `OCRSystemStatus.cameras_status` y, con el **`role`** de
cada cámara, **autosincroniza** la tabla `OCRCamera` (no hay que tipear nombres a
mano en el panel). Lo hace `listen_hardware` (comando de Django).

### Frame request / response

`request` → `{ "request_id": "...", "camera_name": "ocr 1", "timestamp": ... }`
(`camera_name: "any"` = primera disponible).

`response` → `{ "request_id": "...", "success": true, "image": "<b64 jpg>",
"camera_name": "ocr 1", "license_plate": "AB123CD", "confidence": 0.92,
"vehicle_type": "Auto" }`.

> El parking espera la respuesta hasta `OCR_RESPONSE_TIMEOUT` (def. **2 s**). Si el
> OCR no responde 3 veces seguidas, abre un **circuit breaker** 10 s (no bloquea la
> web). La patente sale **estricta por cámara** (no se mezcla entre cámaras).

### Comando `clear_detection`

Tras crear un ticket, el parking manda `{ "action": "clear_detection",
"camera_name": "ocr 1" }` por `ocr:commands` para que el OCR borre la última
detección de esa cámara y no se dupliquen tickets.

---

## 8. Puntos de acoplamiento OCR ↔ Parking (¡tener en cuenta!)

Estos tres "contratos" deben mantenerse alineados entre el OCR y Django:

### a) Nombres de cámara
El `name` de cada cámara en el OCR **debe ser idéntico** al que usa el parking.
Defaults que Django espera (configurables por `.env` o por el panel `OCRCamera`):

| Rol | Default de cámara (Django `OCR_CAMERA_*`) |
|---|---|
| `ENTRY_PLATE` | `ocr 1` |
| `ENTRY_CATEGORY` | `Categorizacion` |
| `SUBSCRIBER_ENTRY` | `Entrada abonado` |
| `SUBSCRIBER_EXIT` | `Salida abonado` |

### b) Roles
Las keys de `role` en el OCR coinciden con `OCRRole` de Django:
`ENTRY_PLATE`, `ENTRY_CATEGORY`, `SUBSCRIBER_ENTRY`, `SUBSCRIBER_EXIT`
(`""` = solo monitoreo). Asignás el rol en el OCR → el parking autosincroniza
`OCRCamera` desde el heartbeat. El parking resuelve **rol → cámara** y le pide el
frame por nombre (`ocr_enrichment.resolve_camera`).

### c) Tipos de vehículo  ⚠️
El `vehicle_type` que publica el OCR se mapea a un `VehicleType.code` de
Django vía **`OCR_VEHICLE_TYPE_MAP`** (`.env` de parking). Mapa por defecto
(heredado de `LPR pruebas`, **desactualizado para esta carpeta**):

```json
{ "Auto": "AUTO", "Moto": "MOTO", "Camioneta": "CAMIONETA",
  "Pickup": "PICKUP", "Colectivo": "GENERICO" }
```

> ⚠️ **Pendiente:** el clasificador de esta carpeta devuelve `SUV`, `Bicicleta` y
> `Vehiculo` (genérico, cuando el clasificador no está seguro) además de las
> categorías de arriba — ninguna de esas tres está en el mapa. Hay que sumarlas
> a `OCR_VEHICLE_TYPE_MAP` en Django (y probablemente crear los `VehicleType.code`
> correspondientes) antes de llevar esto a un cliente real. No se tocó porque
> queda fuera de esta carpeta (solo OCR) — ver README de `vehicle_classifier/`.

### d) Redis
host/puerto/password del OCR y de Django deben apuntar a la **misma instancia**
(ver §7).

---

## 9. Flujo completo (entrada por hora, resumido)

1. Auto llega al pedestal → se crea el ticket y se abre la barrera (NO depende del OCR).
2. En segundo plano, Django (`ocr_enrichment`) resuelve `ENTRY_PLATE`→`ocr 1` y
   `ENTRY_CATEGORY`→`Categorizacion`, y pide ambos frames por Redis (en paralelo).
3. El OCR responde con imagen + patente (cámara de patente) + `vehicle_type`
   (cámara de categorización, compartido por scope/grupo).
4. Django completa el ticket (patente, tipo, imagen), publica el SSE al panel y
   manda `clear_detection` para evitar duplicados.
5. Si el OCR está apagado/lento, el ticket queda igual con su patente provisoria
   (sistema desacoplado: `OCR_ENRICHMENT_ENABLED`).
