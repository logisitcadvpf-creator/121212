# LPR PRUEBAS — qué cambió respecto a LPR-2.0.0

> Este documento es el original de `LPR pruebas` y describe **solo el cambio
> del motor de lectura de patente**. Esta carpeta (`LPR pruebas categorizacion`)
> parte de `LPR pruebas` y además reemplaza la **categorización de vehículos**
> (antes: aspect ratio hardcodeado; ahora: clasificador entrenado) — ver
> **[vehicle_classifier/README.md](vehicle_classifier/README.md)** para eso.
> Lo de abajo sigue siendo válido para la parte de patente, que no se tocó acá.

Este repo es una copia de `LPR-2.0.0` con el pipeline de **lectura de patente**
reemplazado de punta a punta. La comunicación Redis, la UI PyQt5, el frame
server, el heartbeat, el ROI por polígono, etc. — todo eso sigue **exactamente
igual** que en `LPR-2.0.0`. Solo cambió cómo se detecta y se lee la patente
dentro de un frame (y, en esta carpeta puntualmente, cómo se categoriza el
vehículo — ver nota arriba).

## Qué había antes (LPR-2.0.0 / LPR-master)

1. **Detección de la ROI de la patente**: visión clásica — escala de grises,
   CLAHE, Canny, `findContours`, filtrado por área/aspect-ratio/rectangularidad.
   Nada de esto es un modelo entrenado; son heurísticas de OpenCV ajustadas a
   mano.
2. **Lectura del texto**: EasyOCR (`easyocr.Reader(['es'])`), un OCR **genérico**
   de texto en escena, corriendo sobre PyTorch. Pesado, y no especializado en
   patentes.
3. Existía un "reconocedor secundario" (`fast-plate-ocr`, modelo
   `argentinian-plates-cnn-synth-model`) pero **solo como spike de comparación**:
   corría en paralelo, solo para loguear qué tan distinto leía de EasyOCR, sin
   afectar lo que se publicaba. Además, ese spike estaba roto en la práctica:
   usaba `from fast_plate_ocr import ONNXPlateRecognizer`, un nombre de clase
   que ya no existe en la versión actual de la librería (ahora se llama
   `LicensePlateRecognizer`) — con `fast-plate-ocr>=0.3.0` sin techo de versión,
   una instalación nueva se rompía silenciosamente (quedaba deshabilitado con
   un warning, sin romper el resto).

## Qué hay ahora (este repo)

Se reemplazaron los dos pasos por **[`fast-alpr`](https://github.com/ankandrew/fast-alpr)**
(MIT, mismo autor de `fast-plate-ocr`), que combina:

1. **Detector**: un modelo YOLO (`yolo-v9-t-384-license-plate-end2end`, del
   paquete [`open-image-models`](https://github.com/ankandrew/open-image-models),
   también del mismo autor) que encuentra el rectángulo de la patente
   **directamente sobre el frame completo** (ya con la máscara de ROI aplicada).
   Reemplaza todo el bloque de Canny/contornos.
2. **OCR**: `fast-plate-ocr` con el modelo `argentinian-plates-cnn-synth-model`
   — ahora como motor **principal**, no como spike de comparación.

Todo corre sobre **ONNX Runtime**, no PyTorch — más liviano que EasyOCR (que
carga dos redes, detección CRAFT + reconocimiento CRNN, ambas genéricas).
La categorización de vehículos sigue necesitando `torch`/`ultralytics`
(YOLO para eso no se tocó), así que `torch` sigue siendo una dependencia, pero
ya no carga el peso extra de EasyOCR encima.

### ¿El modelo argentino lee patentes viejas Y nuevas?

Sí. Lo confirmé leyendo directamente el archivo de configuración real del
modelo en el repo de `fast-plate-ocr`
(`config/argentinian_plate_config.yaml`):

```yaml
# The old license plates contain 6 slots/characters (i.e. JUH697)
# and new 'Mercosur' contain 7 slots/characters (i.e. AB123CD)
max_plate_slots: 7
alphabet: '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_'
pad_char: '_'
```

Soporta ambos formatos: el modelo siempre predice 7 posiciones, y para patentes
viejas de 6 caracteres rellena con el carácter de padding (`_`), que la
librería descarta automáticamente al decodificar. No hace falta configurar
nada aparte para esto — es transparente.

### Qué se sacó del código

- `easyocr` (import y todo el uso).
- La clase `SecondaryPlateRecognizer` (el spike, ya no hace falta — el modelo
  que comparaba ahora es el principal).
- El pool de readers EasyOCR (`get_plate_reader_pool`, `_acquire_reader`,
  `_release_reader`, `plate_reader_pool_size`) — `fast-alpr` no necesita un pool
  de modelos por cámara de la misma manera (ver "Limitaciones" abajo).
- Todo el bloque de detección por Canny/contornos (`is_rectangular`,
  `is_plate_like_texture`, y el cuerpo viejo de `get_plate_detections`).
- El duplicado confuso `src/camera_config.json` (en `LPR-2.0.0` había dos
  archivos de config con contenido distinto y desincronizado; el código carga
  el de la raíz porque el proceso arranca con `python src\OCR.py` desde ahí —
  quedaba el de `src/` como trampa. Acá directamente se eliminó ese duplicado).

### Qué se agregó

- `fast-alpr[onnx]` en `requirements.txt` (cambiar a `fast-alpr[onnx-gpu]` si
  hay GPU NVIDIA — ver más abajo).
- `redis` en `requirements.txt` (faltaba en la versión anterior pese a que el
  código lo usa — no relacionado con este cambio, era un bug preexistente).
- Nueva sección `plate_recognition` en `camera_config.json`:
  ```json
  "plate_recognition": {
      "detector_model": "yolo-v9-t-384-license-plate-end2end",
      "detector_conf_thresh": 0.4,
      "ocr_model": "argentinian-plates-cnn-synth-model",
      "min_confidence": 0.35
  }
  ```
  - `detector_conf_thresh`: confianza mínima para que el detector considere que
    encontró una patente (no la lectura del texto, solo la ubicación).
  - `min_confidence`: confianza mínima del OCR para publicar la lectura
    (equivalente al `> 0.35` que usaba la versión con EasyOCR).

### Uso de GPU

`ocr_device` se pasa como `'cuda'` o `'cpu'` según el `device` que ya tenía
configurado cada cámara en `camera_config.json` (`"device": "gpu"` / `"cpu"`) —
no hay que tocar nada ahí. Para que la GPU realmente se use hace falta instalar
`fast-alpr[onnx-gpu]` en vez de `fast-alpr[onnx]` (editar `requirements.txt`
antes de instalar).

## Cómo probarlo

1. Editar `camera_config.json`: la entrada `"ocr 1"` viene con
   `"url": "C:\\ruta\\a\\tu\\video_de_prueba.mp4"` — poné ahí la ruta a un video
   real (o una URL RTSP) con patentes argentinas visibles.
2. Instalar dependencias (`pip install -r requirements.txt`).
3. `python src\OCR.py`, apretar "▶ Iniciar".
4. La primera vez que arranca, `fast-alpr` **descarga los modelos ONNX**
   (detector + OCR) desde GitHub Releases del proyecto — necesita internet la
   primera vez; después quedan cacheados en `~/.cache/fast-plate-ocr` /
   `~/.cache/open-image-models` (o equivalente en Windows) y arranca offline.
5. Mirar los logs: cada patente detectada se loguea como
   `PATENTE DETECTADA (fast-alpr): XXX000 (confidence: 0.NN)`.

También se puede probar el motor de patente aislado, sin la UI completa, con
`test_gpu_ocr.py` (mide velocidad end-to-end del detector+OCR sobre un frame
sintético — no mide precisión, para eso hace falta video real).

## Limitaciones honestas — qué NO está validado todavía

Soy directo con esto porque importa antes de usarlo en un cliente real:

- **No probé esto contra cámaras/video reales de ningún cliente.** Toda la
  integración la armé leyendo el código fuente de `fast-alpr`/`fast-plate-ocr`
  y verificando que la API encaje con el contrato que esperaba el resto del
  pipeline (mismo formato de retorno, mismos canales Redis, etc.) — pero no
  hay una sola corrida con patentes argentinas reales todavía. Antes de
  instalar esto en un pedestal de producción, hay que probarlo con horas de
  video real y comparar la tasa de acierto contra la versión anterior.
- **El detector (`yolo-v9-t-384-license-plate-end2end`) es un modelo genérico
  de detección de patentes**, no fue entrenado específicamente con patentes
  argentinas — folio/color/tipografía puede variar respecto a lo que vio en
  entrenamiento. Es razonable esperar que generalice bien (una patente es un
  rectángulo con texto más o menos en cualquier país), pero "razonable esperar"
  no es lo mismo que "medido".
- **`detector_conf_thresh` y `min_confidence` (0.4 y 0.35) son valores de
  partida**, tomados del umbral que ya usaba la versión anterior para el OCR.
  Van a necesitar ajuste fino mirando logs reales — capaz hay que subirlos
  (menos falsos positivos) o bajarlos (si se están perdiendo patentes válidas).
- **Se sacó el pool de readers** porque `fast-alpr`/ONNX Runtime maneja la
  concurrencia distinto a EasyOCR (cada `ALPR` es una instancia por cámara,
  sin compartir modelo entre hilos). Con pocas cámaras (2-5) esto debería ir
  bien tal cual está: no medí memoria/CPU con muchas cámaras de patente
  corriendo en simultáneo — si en algún momento se ven problemas de memoria
  con varias cámaras, ahí sí habría que pensar en compartir instancias.
- **La corrección de confusiones letra/número (`apply_position_aware_correction`)
  se dejó como estaba**, heredada de la época de EasyOCR. Con un modelo
  especializado por posición como este, es probable que ya no aporte mucho (o
  incluso que en algún caso puntual "corrija" algo que el modelo nuevo ya leyó
  bien) — la dejé como red de seguridad barata, pero es candidata a sacarse
  una vez que haya datos reales para comparar con/sin ella.

## Fuentes

- [github.com/ankandrew/fast-plate-ocr](https://github.com/ankandrew/fast-plate-ocr) (MIT)
- [github.com/ankandrew/fast-alpr](https://github.com/ankandrew/fast-alpr) (MIT)
- [github.com/ankandrew/open-image-models](https://github.com/ankandrew/open-image-models) (detector YOLO)
