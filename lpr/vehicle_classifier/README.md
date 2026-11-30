# Clasificador de categoría de vehículo

Reemplaza el corte de aspect ratio (alto/ancho) que separaba Auto de
Camioneta en `LPR pruebas` por un **clasificador entrenado** (CNN,
transfer learning) que distingue:

**Auto** (sedán, hatchback, coupé, convertible) · **Camioneta** (van, minivan,
utilitario) · **SUV** · **Pickup** (caja atrás) · **Moto** · **Bicicleta**

No se sacó ni etiquetó ninguna foto a mano: todo el dataset sale de repos
públicos gratuitos (Roboflow Universe).

## Arquitectura

Dos etapas, separadas a propósito:

1. **Localización** (`VehicleDetector` en `src/OCR.py`): el YOLO existente
   (`yolov5su.pt`, COCO) sigue localizando la caja del vehículo — ahora
   incluye también la clase `bicycle` (antes faltaba). Esta etapa NO decide
   la categoría final, solo "acá hay algo que parece un vehículo".
2. **Categorización** (este módulo): se recorta la caja detectada y se le
   pasa el recorte a `model/best_classifier.pt` (MobileNetV3-Small,
   fine-tuned), que devuelve la categoría final. Si su confianza no supera
   `classifier_confidence_threshold` (configurable en `camera_config.json`),
   se publica `Vehiculo` genérico en vez de arriesgar una categoría
   específica equivocada — por ejemplo con un bus, que YOLO localiza pero el
   clasificador no tiene esa clase.

## De dónde salen los datos

| Dataset (Roboflow Universe) | Licencia | Clases usadas | Mapeo a la taxonomía |
|---|---|---|---|
| [`a-si0ke/type-c2qvj`](https://universe.roboflow.com/a-si0ke/type-c2qvj) | CC BY 4.0 | Sedan, Hatchback, Coupe, Convertible, VAN, SUV, Pick-Up | Sedan/Hatchback/Coupe/Convertible → **Auto**; VAN → **Camioneta**; SUV → **SUV**; Pick-Up → **Pickup** |
| [`project-2yojb/fin-ld5wr`](https://universe.roboflow.com/project-2yojb/fin-ld5wr) | Public Domain | Car, Bicycle, Motorcycle (+ otras no-vehículo, descartadas) | Car → **Auto**; Bicycle → **Bicicleta**; Motorcycle → **Moto** |

Se probó también `vehicleclassifier/vehicle-class-cr0z4` (que en la página de
Universe listaba clases 'Bicycle'/'Two-Wheeler'/'LCV'/etc.), pero al
descargarlo el export resultaba corrupto — las carpetas de clase contenían
imágenes placeholder de Roboflow ("Roboflow is an end-to-end computer vision
platform...") en vez de fotos reales. Se descartó por completo; no aporta
ninguna imagen al dataset final. Queda documentado acá por si alguien
reintenta con ese dataset en el futuro y se encuentra con lo mismo.

`download_datasets.py` descarga estos 2 datasets (necesita una API key de
Roboflow, ver más abajo). `prepare_dataset.py` mapea sus clases a la
taxonomía final, arma un split estratificado 80/10/10 y borra los datasets
crudos para no ocupar espacio de más.

### Dataset final (último merge)

| Categoría | Train | Val | Test | Total |
|---|--:|--:|--:|--:|
| Auto | 10910 | 1363 | 1365 | 13638 |
| SUV | 2308 | 288 | 290 | 2886 |
| Camioneta | 2088 | 261 | 262 | 2611 |
| Pickup | 2083 | 260 | 261 | 2604 |
| Bicicleta | 1960 | 245 | 245 | 2450 |
| Moto | 709 | 88 | 90 | 887 |
| **Total** | | | | **25076** |

⚠️ **Moto es la categoría con menos datos** (887 imágenes vs. 2400-13600 del
resto). El `WeightedRandomSampler` en `train.py` compensa el desbalance
durante el entrenamiento — el resultado final igual quedó fuerte en esa
categoría (ver métricas abajo), pero con menos imágenes de base es la que
más se beneficiaría de sumar más datos a futuro.

### Resultado del entrenamiento

**Accuracy global en el set de test (held-out, nunca visto en entrenamiento
ni validación): 97.1%**

| Categoría | Precision | Recall | F1 |
|---|--:|--:|--:|
| Auto | 0.997 | 0.960 | 0.978 |
| Camioneta | 0.967 | 1.000 | 0.983 |
| SUV | 0.904 | 0.976 | 0.939 |
| Pickup | 0.973 | 0.985 | 0.979 |
| Moto | 0.865 | 1.000 | 0.928 |
| Bicicleta | 0.968 | 0.976 | 0.972 |

Detalle completo (matriz de confusión, etc.) en `reports/metrics_report.md`
y `reports/confusion_matrix.png`, generados por `evaluate.py`.

SUV y Moto son las categorías con precision más baja (0.90 y 0.87) — cuando
el modelo se equivoca, tiende a confundirlas ocasionalmente con Auto/
Camioneta (SUV) o a "sobre-predecir" Moto en casos ambiguos. Igual, 0.90+
en las seis categorías es un resultado sólido para producción; si en algún
momento se nota que una categoría específica falla seguido con las cámaras
reales del cliente, el camino es sumar más imágenes de esa clase (ver
sección de abajo) y reentrenar.

**Nota sobre cómo se llegó a este número:** el entrenamiento corrió en CPU
(esta PC no tiene GPU NVIDIA) y se cortó dos veces a mitad de camino por
límites de tiempo de ejecución en segundo plano del entorno — no por un
error del código. `train.py` soporta retomar automáticamente desde el
último checkpoint guardado (si `model/best_classifier.pt` ya existe, sigue
entrenando desde ahí en vez de arrancar de cero), así que no se perdió
progreso entre cortes.

## Cómo reentrenar desde cero

```powershell
cd "vehicle_classifier"
..\.venv\Scripts\python.exe download_datasets.py   # necesita ROBOFLOW_API_KEY (ver abajo)
..\.venv\Scripts\python.exe prepare_dataset.py      # mergea, mapea, splitea, borra crudos
..\.venv\Scripts\python.exe train.py                # entrena (CPU, puede tardar 1-3 horas)
..\.venv\Scripts\python.exe evaluate.py             # genera reports/metrics_report.md
```

### API key de Roboflow

`download_datasets.py` necesita una API key gratuita. Se guarda en la
variable de entorno `ROBOFLOW_API_KEY` o en un archivo `.roboflow_api_key`
en esta misma carpeta (gitignored, **nunca subir esa key a git**). Se saca
gratis en <https://app.roboflow.com> → Settings → API Keys.

## Cómo agregar/mejorar datos más adelante

Si en el futuro se quiere sumar más ejemplos (por ejemplo, para reforzar
Moto o para adaptar el modelo a las cámaras/ángulos reales de un cliente):

1. Agregar el dataset a `DATASETS` en `download_datasets.py` (workspace,
   project slug, versión).
2. Agregar su mapeo de clases en `CLASS_MAPS` de `prepare_dataset.py`
   (nombre de carpeta de clase → categoría final; lo que no se mapea se
   descarta automáticamente).
3. Volver a correr `prepare_dataset.py` y `train.py`.

No hace falta etiquetar nada a mano mientras el dataset nuevo ya venga con
carpetas por clase (formato "Classification" de Roboflow, export "folder").

## Integración con la app

`VehicleDetector` en `src/OCR.py` carga automáticamente
`model/best_classifier.pt` y `model/classes.json` al iniciar. Si no
existen (por ejemplo, antes de la primera vez que se corre `train.py`), la
app sigue funcionando pero publica `Vehiculo` genérico para toda detección
(con un warning en el log) en vez de romperse.

## Reentrenamiento con fotos reales (octubre 2026)

Con el modelo anterior (solo fotos públicas) el clasificador acertaba el 56%
en las cámaras reales: la mayoría de las SUV salían como Auto. Se
reentrenó partiendo de ese modelo con ~950 recortes reales
etiquetados y revisados a mano (más 300 fotos públicas por clase, para no
olvidar lo aprendido), con este criterio:

- **Auto**: sedán y hatchback (Kwid, Up incluidos) y monovolúmenes chicos
  (Xsara Picasso, Meriva, C3 Aircross viejo).
- **SUV**: SUV, Chevrolet Spin, Subaru Outback, C3 Aircross nuevo, minivan grande.
- **Camioneta**: utilitarios (Berlingo, Partner, Kangoo, Fiorino) y vans.
- **Pickup**: con caja.

Examen con 312 fotos reales que el modelo nunca vio:

| | Anterior | Nuevo |
|---|---|---|
| Acierto general | 56% | 91% |
| SUV | 16/97 | 86/97 |
| Pickup | 4/19 | 13/19 |
| Auto | 146/185 | 174/185 |
| Errores con umbral 0,50 | 73 | 10 |

Mismas 6 clases y mismo preprocesamiento: no hay que cambiar la
configuración. `best_classifier.onnx` se reexportó desde el `.pt` nuevo en un
solo archivo (el código usa el `.pt`). Pickup es lo más flojo por tener pocos
ejemplos.
