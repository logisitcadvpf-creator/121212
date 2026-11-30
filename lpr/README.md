# OCR — Reconocimiento de patentes y categorización de vehículos (LPR PRUEBAS CATEGORIZACION)

> **Esta carpeta es una variante experimental de `LPR pruebas`, NO la versión de
> producción.** Además de todo lo que ya cambiaba `LPR pruebas` (motor de
> patente `fast-alpr`), acá se reemplaza la categorización de vehículos: en vez
> de un corte de aspect ratio (alto/ancho) hardcodeado para separar Auto de
> Camioneta, hay un **clasificador entrenado** (CNN, `vehicle_classifier/`) que
> distingue **Auto, Camioneta, SUV, Pickup, Moto y Bicicleta** a partir del
> recorte de cada detección. Ver **[vehicle_classifier/README.md](vehicle_classifier/README.md)**
> para el detalle de datasets, entrenamiento y métricas reales.

Sistema de visión para el parking **LEAN / parking-rottec**. Lee patentes y
clasifica vehículos (YOLO + clasificador propio) desde cámaras RTSP, y se
comunica con el sistema de parking (Django) vía Redis.

## Documentación

| Documento | Para qué |
|---|---|
| **[CAMBIOS_LPR_PRUEBAS.md](CAMBIOS_LPR_PRUEBAS.md)** | Qué cambió respecto a `LPR-2.0.0` (motor de patente `fast-alpr`), heredado de `LPR pruebas`. |
| **[vehicle_classifier/README.md](vehicle_classifier/README.md)** | **Empezar por acá para la categorización.** De dónde salen los datos, cómo se entrenó el clasificador, qué tan confiable es cada categoría, y cómo reentrenar. |
| **[INSTALACION.md](INSTALACION.md)** | Poner el OCR a correr en una PC nueva desde cero (Python, `.venv`, PyTorch, dependencias, arranque). |
| **[CONFIGURACION.md](CONFIGURACION.md)** | Todos los parámetros de `camera_config.json` (cámaras, roles, localización de vehículos, performance) y la comunicación Redis con el parking. |

## Arranque rápido

```powershell
.venv\Scripts\activate
python src\OCR.py
```

> Primera vez en una PC nueva → seguí **[INSTALACION.md](INSTALACION.md)**.

## Estructura

```
OCR/
├─ src/
│  ├─ OCR.py                 # App principal (PyQt5): UI, cámaras, OCR, YOLO + clasificador
│  ├─ ocr_redis_publisher.py # Heartbeat y estado de cámaras hacia el parking
│  ├─ ocr_frame_server.py    # Sirve frames al parking vía Redis
│  └─ camera_config.json     # Configuración (ver CONFIGURACION.md)
├─ vehicle_classifier/       # Todo lo de la categorización (ver su README)
│  ├─ download_datasets.py   # Descarga los datasets públicos (Roboflow)
│  ├─ prepare_dataset.py     # Mergea/mapea/splitea a la taxonomía final
│  ├─ train.py                # Entrena el clasificador (MobileNetV3-Small)
│  ├─ evaluate.py             # Métricas reales sobre test held-out
│  ├─ model/                  # best_classifier.pt / .onnx + classes.json
│  └─ reports/                # metrics_report.md + confusion_matrix.png
├─ camera_config.json        # Config de referencia
├─ yolov5su.pt               # Modelo YOLO (localización de vehículos)
├─ check_gpu.py              # Diagnóstico GPU/CUDA/EasyOCR
├─ requirements.txt          # Dependencias (torch se instala aparte, ver INSTALACION.md)
├─ INSTALACION.md
├─ CONFIGURACION.md
└─ README.md
```

## Requisitos

- Windows 10/11 64-bit, Python 3.10/3.11
- GPU NVIDIA recomendada (corre en CPU, más lento)
- Acceso por red a las cámaras RTSP y al host de Redis del parking

Detalle completo en **[INSTALACION.md](INSTALACION.md)**.
