import sys
import cv2
import base64
import re
import torch
import gc
from ocr_redis_publisher import OCRRedisPublisher
from ocr_frame_server import OCRFrameServer
import lpr_sombra
from detection_averager import DetectionAverager
from datetime import datetime
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QLabel,
                             QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton,
                             QFrame, QStatusBar, QTabWidget, QSplitter, QSizePolicy, QComboBox,
                             QScrollArea, QLayout, QDialog, QFormLayout, QLineEdit,
                             QMessageBox, QCheckBox)
from PyQt5.QtCore import Qt, QRect, QSize, QPoint, QObject, QThread, pyqtSignal, pyqtSlot, QTimer
from PyQt5.QtGui import QImage, QPixmap, QFont, QColor, QPalette, QPainter, QPen
import numpy as np
import json
import os
from threading import Thread, Lock
import logging
import logging.handlers

# Establece un timeout de 5 segundos para las operaciones de stream RTSP.
# El transporte es UDP (estándar Rottec). Solo en MODO SOMBRA se puede pedir TCP
# con LPR_SOMBRA_RTSP=tcp, porque el video llega por un reenvío de puerto (TCP).
_rtsp_transport = 'udp'
if lpr_sombra.ACTIVO and os.environ.get('LPR_SOMBRA_RTSP', '').strip().lower() == 'tcp':
    _rtsp_transport = 'tcp'
os.environ['OPENCV_FFMPEG_CAPTURE_OPTIONS'] = f'rtsp_transport;{_rtsp_transport}|timeout;5000000'

# Raíz del proyecto (un nivel arriba de src/, donde vive OCR.py). Se usa para
# resolver rutas de recursos SIN depender del directorio de trabajo actual
# (cwd) del proceso -- ver CONFIG_FILE justo abajo.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Ruta absoluta, NO relativa al cwd: 'camera_config.json' a secas solo
# resolvía bien si el proceso arrancaba con cwd = raíz del proyecto (ej.
# "python src\OCR.py" desde ahí). Si se arranca de otra forma (doble click en
# OCR.py dentro de src\, acceso directo con "Iniciar en" apuntando a src\, IDE
# con cwd distinto, etc.) el archivo no se encontraba y la app caía en
# silencio a self.default_camera_configs (cámaras genéricas de ejemplo) sin
# avisar con un error visible -- solo quedaba un mensaje en la pestaña Debug.
CONFIG_FILE = os.path.join(_PROJECT_ROOT, 'camera_config.json')
# Solo en MODO SOMBRA se puede usar otro archivo de configuración (LPR_SOMBRA_CONFIG),
# para no mezclar la config de la prueba con la de la instalación.
if lpr_sombra.ACTIVO and os.environ.get('LPR_SOMBRA_CONFIG', '').strip():
    CONFIG_FILE = os.path.abspath(os.environ['LPR_SOMBRA_CONFIG'].strip())

# --- Configuración de Localización de Vehículos (por defecto) ---
# Externalizable vía camera_config.json -> "vehicle_classification".
#
# LPR PRUEBAS CATEGORIZACION: la categoría final (Auto, Camioneta, SUV,
# Pickup, Moto, Bicicleta) YA NO se decide con un corte de aspect ratio
# (alto/ancho) hardcodeado — la decide un clasificador entrenado
# (vehicle_classifier/model/best_classifier.pt) sobre el recorte de la
# detección. Ver vehicle_classifier/README o el README de esta carpeta.
#
# Lo que queda configurable acá es solo la etapa de LOCALIZACIÓN: qué clases
# YOLO (COCO) se consideran candidatas a "vehículo" y con qué confianza, más
# el umbral de confianza del clasificador (por debajo de ese umbral se
# publica "Vehiculo" genérico en vez de arriesgar una categoría específica).
#
# También es configurable "category_overrides": una reasignación opcional de
# la categoría final (p. ej. publicar SUV como Camioneta, para parkings que
# no tienen tarifa diferenciada entre ambas). Ver VehicleDetector._categorize.

# Categorías finales que puede devolver el clasificador entrenado. Si por
# algún motivo el modelo/clases.json no está disponible, se usa esta lista
# como referencia y se cae a un modo degradado (ver VehicleDetector).
VEHICLE_TAXONOMY = ["Auto", "Camioneta", "SUV", "Pickup", "Moto", "Bicicleta"]

DEFAULT_VEHICLE_CLASSIFICATION = {
    "global_confidence_threshold": 0.2,
    "classifier_confidence_threshold": 0.5,
    # Modo de categorización para la clase YOLO 'truck' (ver VehicleDetector.detect):
    #   "classifier"    -> (default) el clasificador decide entre las 6 categorías, igual que car/bus/motorcycle/bicycle.
    #   "legacy_truck"  -> como en LPR-2.0.0: 'truck' es siempre "Pickup", sin pasar por el clasificador.
    #   "mixed_truck"   -> 'truck' pasa por el clasificador; si da Auto queda Auto, si da SUV/Camioneta/Pickup se colapsa a Pickup.
    "categorization_mode": "classifier",
    "classes": [
        {"yolo_class": "car", "confidence_threshold": 0.4},
        {"yolo_class": "truck", "confidence_threshold": 0.3},
        {"yolo_class": "bus", "confidence_threshold": 0.4},
        {"yolo_class": "motorcycle", "confidence_threshold": 0.4},
        {"yolo_class": "bicycle", "confidence_threshold": 0.4},
    ],
    # Identidad por defecto: cada categoría se publica tal cual la decide el
    # clasificador. Cambiar el valor para reasignar (ej. "SUV": "Camioneta").
    "category_overrides": {category: category for category in VEHICLE_TAXONOMY},
}

CATEGORIZATION_MODES = ("classifier", "legacy_truck", "mixed_truck")

# Clases YOLO (COCO) que tiene sentido ofrecer para localización de vehículos.
KNOWN_YOLO_VEHICLE_CLASSES = ['car', 'truck', 'motorcycle', 'bus', 'bicycle']

# Roles del flujo del parking. Las keys DEBEN coincidir con las de
# apps.settings.models.OCRRole.SYSTEM_ROLES en Django (parking-rottec). El set es
# extensible: el combo de la UI permite texto libre para roles propios. El rol de
# cada cámara se publica en el heartbeat para que Django autodescubra rol→cámara.
OCR_CAMERA_ROLES = [
    ('', 'Sin rol (solo monitoreo)'),
    ('ENTRY_PLATE', 'Patente — entrada por hora'),
    ('ENTRY_CATEGORY', 'Categorización de vehículo'),
    ('SUBSCRIBER_ENTRY', 'Entrada de abonados'),
    ('SUBSCRIBER_EXIT', 'Salida de abonados'),
]

# --- Reconocimiento de patente: fast-alpr (detector YOLO + fast-plate-ocr) ---
# Configurable vía camera_config.json -> "plate_recognition".
#
# LPR PRUEBAS: acá el pipeline de patente de la versión original (contornos+Canny
# para encontrar la ROI, EasyOCR para leer el texto) se REEMPLAZÓ por completo por
# fast-alpr (https://github.com/ankandrew/fast-alpr, MIT), que combina:
#   - detector_model: un modelo YOLO (ONNX) que encuentra el rectángulo de la
#     patente directamente sobre el frame completo — reemplaza la detección
#     clásica por contornos, que era el cuello de botella más grande de la
#     versión anterior (fallaba con ángulo/luz/suciedad).
#   - ocr_model: un modelo chico especializado en LEER patentes (no un OCR
#     genérico de texto en escena como EasyOCR). 'argentinian-plates-cnn-synth-model'
#     está entrenado específicamente para patentes argentinas, viejas (6
#     caracteres, ej. JUH697) y nuevas Mercosur (7 caracteres, ej. AB123CD) —
#     confirmado en su config real (max_plate_slots=7, con padding para las de 6).
# Todo corre sobre ONNX Runtime (no PyTorch para esta parte), más liviano que
# EasyOCR. min_confidence filtra detecciones de OCR poco confiables antes de
# publicarlas (equivalente al umbral 0.35 que usaba la versión con EasyOCR).
DEFAULT_PLATE_RECOGNITION = {
    "detector_model": "yolo-v9-t-384-license-plate-end2end",
    "detector_conf_thresh": 0.4,
    "ocr_model": "argentinian-plates-cnn-synth-model",
    "min_confidence": 0.35
}

# --- Configuración de rendimiento ---
# Configurable vía camera_config.json -> "performance".
# - torch_num_threads / opencv_num_threads: tope de hilos para evitar que varias
#   cámaras saturen todos los núcleos (0 = no tocar, usa el default de la librería).
# - plate_reader_pool_size / max_plate_candidates: solo los usa el motor de patente
#   "legacy_cv" (Canny+contornos+EasyOCR, ver camera_config.json -> cameras[].plate_engine).
#   El motor "fast_alpr" (default) no los necesita, no hace pool de readers ni
#   recorta ROIs a mano.
# - averaging_*: promediado de lecturas (cámaras con averaging_enabled), ver
#   detection_averager.py.
#     averaging_buffer_size     lecturas que se juntan antes de publicar la más repetida.
#     averaging_max_gap_seconds si pasa más de este tiempo sin lecturas, lo que quedaba
#                               en el búfer era de OTRO auto y se descarta (0 = no vence,
#                               como antes). Tiene que ser mayor al tiempo entre dos
#                               lecturas seguidas (depende de frame_skip).
#     averaging_min_votes       votos mínimos de la ganadora para publicar (1 = sin mínimo).
DEFAULT_PERFORMANCE = {
    "torch_num_threads": 0,
    "opencv_num_threads": 0,
    "plate_reader_pool_size": 2,
    "max_plate_candidates": 8,
    "averaging_buffer_size": 3,
    "averaging_max_gap_seconds": 4.0,
    "averaging_min_votes": 1
}

# --- Reglas de filtro de patentes (por cámara) ---
# Configurable vía camera_config.json -> cameras[].filter_rules. Reemplaza a los
# filtros separados de tamaño (plate_size_filter) y sentido (direction_filter)
# de versiones anteriores; esas configs se convierten solas (ver
# migrate_camera_filters), así ninguna cámara cambia de comportamiento.
#
# Una lectura se PUBLICA si cumple AL MENOS UN CASO ("O"); un caso se cumple si
# se cumplen TODAS sus condiciones ("Y"). Sin casos = no se filtra nada.
#
# Ejemplo (salida que lee autos que vienen desde lejos, o cualquiera ya cerca):
#   "filter_rules": {
#     "cases": [
#       {"conditions": [{"type": "direction", "value": "approaching"},
#                       {"type": "size", "op": ">=", "value": 0.04}]},
#       {"conditions": [{"type": "size", "op": ">=", "value": 0.10}]}
#     ]
#   }
#
# Tipos de condición (FILTER_CONDITION_TYPES; para sumar uno nuevo, agregar una
# entrada ahí y su evaluación en PlateRuleFilter._eval_condition):
#   - size:           alto de la patente / alto del video (0.0-1.0). Más grande =
#                     más cerca. ops ">=" / "<=".
#   - direction:      sentido del vehículo, deducido de cómo cambia el tamaño de
#                     su patente entre lecturas: "approaching" (viene),
#                     "leaving" (se va), "undetermined" (quieto o visto muy
#                     pocas veces; se sabe recién al terminar de verlo).
#   - confidence:     confianza del OCR en la lectura (0.0-1.0). ops ">=" / "<=".
#   - complete_plate: la lectura tiene formato de patente completa (AA999AA o
#                     AAA999): "yes" / "no". "no" = candidatos parciales.
#
# Si algún caso usa "direction", las lecturas de un vehículo cuyo sentido todavía
# no se sabe se RETIENEN; cuando se decide (o el vehículo deja de verse) se
# evalúan de nuevo y se publican o descartan. Los parámetros del seguimiento
# están en "direction" (ver DEFAULT_DIRECTION_TRACKING).
FILTER_CONDITION_TYPES = {
    'size': {
        'label': 'Tamaño de patente (alto/video)',
        'ops': ['>=', '<='],
        'default': 0.04,
        'help': 'Alto de la patente como fracción del alto del video. Más grande = más cerca.',
    },
    'direction': {
        'label': 'Sentido',
        'choices': [('approaching', 'Viene hacia la cámara'),
                    ('leaving', 'Se va de la cámara'),
                    ('undetermined', 'Quieto / sin determinar')],
        'default': 'approaching',
    },
    'confidence': {
        'label': 'Confianza del OCR',
        'ops': ['>=', '<='],
        'default': 0.5,
        'help': 'Confianza de la lectura según el motor de patente (0 a 1).',
    },
    'complete_plate': {
        'label': 'Patente completa',
        'choices': [('yes', 'Sí (AA999AA / AAA999)'), ('no', 'No (lectura parcial)')],
        'default': 'yes',
    },
}

DEFAULT_DIRECTION_TRACKING = {
    "min_observations": 3,        # lecturas del mismo vehículo para decidir el sentido
    "min_change_ratio": 0.10,     # cambio relativo de tamaño para considerar que se mueve
    "track_timeout_seconds": 2.0, # sin verlo este tiempo, se da por terminado
}

DEFAULT_FILTER_RULES = {
    "cases": [],
    "direction": dict(DEFAULT_DIRECTION_TRACKING),
    "debug_enabled": False,
}

_PLATE_FORMAT = re.compile(r'^([A-Z]{2}\d{3}[A-Z]{2}|[A-Z]{3}\d{3})$')


def migrate_camera_filters(config):
    """
    Convierte plate_size_filter / direction_filter (v2.1.x y primeras pruebas
    de 2.2.0) a filter_rules equivalente. Devuelve una config NUEVA; si ya tiene
    filter_rules, solo descarta las claves viejas.
    """
    config = dict(config)
    old_size = config.pop('plate_size_filter', None) or {}
    old_dir = config.pop('direction_filter', None) or {}
    if 'filter_rules' in config:
        return config

    size_conds = []
    if old_size.get('min_enabled'):
        size_conds.append({'type': 'size', 'op': '>=', 'value': float(old_size.get('min_height_ratio', 0.04))})
    if old_size.get('max_enabled'):
        size_conds.append({'type': 'size', 'op': '<=', 'value': float(old_size.get('max_height_ratio', 0.5))})

    mode = old_dir.get('mode', 'both')
    cases = []
    if mode in ('approaching', 'leaving'):
        cases.append({'conditions': size_conds + [{'type': 'direction', 'value': mode}]})
        if old_dir.get('undetermined', 'publish') == 'publish':
            cases.append({'conditions': size_conds + [{'type': 'direction', 'value': 'undetermined'}]})
    elif size_conds:
        cases.append({'conditions': size_conds})

    if cases or old_size or old_dir:
        tracking = dict(DEFAULT_DIRECTION_TRACKING)
        for key in tracking:
            if key in old_dir:
                tracking[key] = old_dir[key]
        config['filter_rules'] = {
            'cases': cases,
            'direction': tracking,
            'debug_enabled': bool(old_size.get('debug_enabled') or old_dir.get('debug_enabled')),
        }
    return config


def describe_condition(cond):
    """Texto corto de una condición, para logs y resúmenes."""
    ctype = cond.get('type')
    spec = FILTER_CONDITION_TYPES.get(ctype, {})
    if 'choices' in spec:
        label = dict(spec['choices']).get(cond.get('value'), cond.get('value'))
        return f"{spec.get('label', ctype)} = {label}"
    return f"{spec.get('label', ctype)} {cond.get('op', '>=')} {cond.get('value')}"


class PlateRuleFilter:
    """
    Evalúa las reglas de filtro de UNA cámara (ver FILTER_CONDITION_TYPES).

    No depende de Qt ni de la cámara: recibe observaciones (caja, texto, alto y
    ancho del frame, confianza, timestamp) y devuelve qué lecturas publicar.
    Para la condición de sentido sigue a cada vehículo entre lecturas: por texto
    igual o, si el OCR leyó distinto, por cercanía de la caja a su última posición.
    """

    MAX_CENTER_DISTANCE = 0.25  # fracción del ancho del frame

    def __init__(self, config=None):
        self.tracks = []
        self._next_id = 1
        self.update_config(config)

    # ---------------- configuración ----------------
    def update_config(self, config):
        config = config or {}
        cfg = json.loads(json.dumps(DEFAULT_FILTER_RULES))
        cfg['debug_enabled'] = bool(config.get('debug_enabled', False))
        tracking = dict(DEFAULT_DIRECTION_TRACKING)
        tracking.update(config.get('direction') or {})
        try:
            tracking['min_observations'] = max(2, int(tracking['min_observations']))
        except (TypeError, ValueError):
            tracking['min_observations'] = DEFAULT_DIRECTION_TRACKING['min_observations']
        for key in ('min_change_ratio', 'track_timeout_seconds'):
            try:
                tracking[key] = max(0.0, float(tracking[key]))
            except (TypeError, ValueError):
                tracking[key] = DEFAULT_DIRECTION_TRACKING[key]
        cfg['direction'] = tracking

        cases = []
        for case in config.get('cases') or []:
            conds = []
            for cond in (case or {}).get('conditions') or []:
                spec = FILTER_CONDITION_TYPES.get(cond.get('type'))
                if not spec:
                    continue  # tipo desconocido (config de una versión más nueva): se ignora
                c = {'type': cond['type'], 'value': cond.get('value', spec['default'])}
                if 'ops' in spec:
                    c['op'] = cond.get('op') if cond.get('op') in spec['ops'] else spec['ops'][0]
                    try:
                        c['value'] = float(c['value'])
                    except (TypeError, ValueError):
                        c['value'] = spec['default']
                elif c['value'] not in dict(spec['choices']):
                    c['value'] = spec['default']
                conds.append(c)
            if conds:
                cases.append({'conditions': conds})
        cfg['cases'] = cases
        self.config = cfg
        self.needs_direction = any(c['type'] == 'direction' for case in cases for c in case['conditions'])
        # Cambio de reglas en caliente: lo retenido se reevalúa con las reglas nuevas.
        for track in self.tracks:
            track['dirty'] = True

    @property
    def active(self):
        return bool(self.config['cases'])

    def size_could_pass(self, size):
        """False solo si NINGÚN caso puede cumplirse con este tamaño (todas sus
        condiciones de tamaño fallan). Permite saltear la lectura OCR de
        candidatos que igual se van a descartar (motor clásico)."""
        if not self.active:
            return True
        for case in self.config['cases']:
            sizes = [c for c in case['conditions'] if c['type'] == 'size']
            if all(self._cmp(size, c['op'], c['value']) for c in sizes):
                return True
        return False

    # ---------------- evaluación ----------------
    @staticmethod
    def _cmp(actual, op, value):
        return actual >= value if op == '>=' else actual <= value

    def _eval_condition(self, cond, obs, direction):
        """True / False, o None si todavía no se puede saber (sentido sin decidir)."""
        ctype = cond['type']
        if ctype == 'size':
            return self._cmp(obs['size'], cond['op'], cond['value'])
        if ctype == 'confidence':
            if obs['confidence'] is None:
                return True  # el motor no informó confianza: no se filtra por esto
            return self._cmp(obs['confidence'], cond['op'], cond['value'])
        if ctype == 'complete_plate':
            return obs['complete'] == (cond['value'] == 'yes')
        if ctype == 'direction':
            if direction is None:
                return None
            return direction == cond['value']
        return True

    def evaluate(self, obs, direction):
        """
        Devuelve (resultado, detalle): resultado True (publicar), False
        (descartar) o None (retener: depende del sentido, aún no decidido).
        """
        if not self.active:
            return True, 'sin reglas'
        pending = False
        detalle = []
        for i, case in enumerate(self.config['cases'], 1):
            results = [self._eval_condition(c, obs, direction) for c in case['conditions']]
            if all(r is True for r in results):
                return True, f'cumple caso {i}'
            if any(r is False for r in results):
                fallas = [describe_condition(c) for c, r in zip(case['conditions'], results) if r is False]
                detalle.append(f'caso {i} no ({", ".join(fallas)})')
            else:
                pending = True
                detalle.append(f'caso {i} espera el sentido')
        return (None if pending else False), '; '.join(detalle)

    # ---------------- seguimiento (sentido) ----------------
    def _find_track(self, text, center, frame_width):
        for track in self.tracks:
            if text in track['texts']:
                return track
        best, best_dist = None, None
        for track in self.tracks:
            lx, ly = track['last_center']
            dist = ((center[0] - lx) ** 2 + (center[1] - ly) ** 2) ** 0.5
            if dist <= self.MAX_CENTER_DISTANCE * frame_width and (best_dist is None or dist < best_dist):
                best, best_dist = track, dist
        return best

    def _decide(self, track, final=False):
        heights = [h for _, h in track['heights']]
        n = len(heights)
        cfg = self.config['direction']
        if n >= cfg['min_observations']:
            k = max(1, n // 3)
            start = sorted(heights[:k])[k // 2]
            end = sorted(heights[-k:])[k // 2]
            change = (end - start) / start if start else 0.0
            track['change'] = change
            if change >= cfg['min_change_ratio']:
                return 'approaching'
            if change <= -cfg['min_change_ratio']:
                return 'leaving'
            if n >= 2 * cfg['min_observations']:
                return 'undetermined'  # visto varias veces sin cambiar de tamaño: quieto
        return 'undetermined' if final else None

    def _release(self, track):
        """Reevalúa lo retenido de un vehículo con el sentido y las reglas actuales."""
        publish, still_held = [], []
        for obs in track['held']:
            result, _ = self.evaluate(obs, track['direction'])
            if result is True:
                publish.append(obs['text'])
            elif result is None:
                still_held.append(obs)
        track['held'] = still_held
        track['dirty'] = False
        return publish

    def observe(self, bbox, text, frame_height, frame_width, now, confidence=None):
        """
        Registra una lectura. Devuelve (publicar, info):
          - publicar: textos a publicar AHORA (puede incluir lecturas retenidas).
          - info: datos para el modo prueba (tamaño, sentido, resultado, detalle).
        """
        x, y, w, h = bbox
        obs = {
            'text': text,
            'size': (h / frame_height) if frame_height else 0.0,
            'confidence': confidence,
            'complete': bool(_PLATE_FORMAT.match(text or '')),
        }
        info = {'size': obs['size'], 'direction': None, 'change': None, 'id': None}
        if not self.active:
            info.update(result='publicada', detalle='sin reglas')
            return [text], info

        publish = []
        direction = None
        track = None
        if self.needs_direction:
            center = (x + w / 2.0, y + h / 2.0)
            track = self._find_track(text, center, frame_width)
            if track is None:
                track = {'id': self._next_id, 'texts': set(), 'heights': [], 'held': [],
                         'direction': None, 'change': None, 'last_seen': now,
                         'last_center': center, 'dirty': False}
                self._next_id += 1
                self.tracks.append(track)
            track['texts'].add(text)
            track['heights'].append((now, obs['size']))
            track['last_seen'] = now
            track['last_center'] = center
            if track['direction'] is None:
                track['direction'] = self._decide(track)
                if track['direction'] is not None:
                    publish.extend(self._release(track))
            elif track['dirty']:
                publish.extend(self._release(track))
            direction = track['direction']
            info.update(direction=direction or 'pending', change=track['change'], id=track['id'])

        result, detalle = self.evaluate(obs, direction)
        if result is True:
            publish.append(text)
            info['result'] = 'publicada'
        elif result is None:
            track['held'].append(obs)
            info['result'] = 'retenida'
        else:
            info['result'] = 'descartada'
        info['detalle'] = detalle
        return publish, info

    def expire(self, now):
        """
        Cierra los vehículos que no se vieron en track_timeout_seconds y
        reevalúa sus lecturas retenidas con el sentido final. Devuelve
        (publicar, cerrados).
        """
        publish, closed, alive = [], [], []
        timeout = self.config['direction']['track_timeout_seconds']
        for track in self.tracks:
            if self.needs_direction and now - track['last_seen'] <= timeout:
                if track['dirty']:
                    publish.extend(self._release(track))
                alive.append(track)
                continue
            closed.append(track)
            if track['direction'] is None:
                track['direction'] = self._decide(track, final=True)
            publish.extend(self._release(track))
            # Lo que siga pendiente con el sentido final ya no puede cumplirse: se descarta.
            track['held'] = []
        self.tracks = alive
        return publish, closed


# --- Pool de modelos EasyOCR compartido entre cámaras que usan plate_engine="legacy_cv" ---
# En vez de un Reader por cámara (N× memoria), un POOL de K modelos que las cámaras
# de patente toman prestados por cada readtext. Permite hasta K OCR en paralelo con
# solo K modelos en memoria. Una cámara saca un reader del pool, lo usa en exclusiva
# (el checkout garantiza que ningún otro hilo lo use a la vez) y lo devuelve.
import queue as _queue
_plate_reader_pools = {}
_plate_reader_pools_lock = Lock()


def get_plate_reader_pool(use_gpu, size):
    """
    Devuelve (creando una vez) el pool de K=size Readers EasyOCR para (use_gpu).
    El pool es una Queue: get() saca un reader libre, put() lo devuelve.
    Import perezoso de easyocr: solo hace falta tenerlo instalado si alguna
    cámara usa plate_engine="legacy_cv".
    """
    import easyocr as _easyocr
    key = bool(use_gpu)
    size = max(1, int(size))
    with _plate_reader_pools_lock:
        pool = _plate_reader_pools.get(key)
        if pool is None:
            pool = _queue.Queue()
            for _ in range(size):
                reader = _easyocr.Reader(['es'], gpu=use_gpu)
                _ = reader.readtext(np.zeros((100, 100, 3), dtype=np.uint8))  # warm-up
                pool.put(reader)
            _plate_reader_pools[key] = pool
            logger.info(f"Pool EasyOCR creado: {size} modelo(s) (gpu={key}).", extra={'is_startup': True})
        return pool

# --- Logging ---
_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')

class _StartupConsoleFilter(logging.Filter):
    """
    Deja pasar a consola únicamente:
    - WARNING y superior (errores de conexión, stream caído, etc.)
    - INFO marcados con extra={'is_startup': True} (modelo cargado, warm-up, etc.)
    El bucle de detección continua (patentes, Redis, SHARED...) queda en archivos.
    """
    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        return bool(getattr(record, 'is_startup', False))


def _setup_logging() -> logging.Logger:
    os.makedirs(_LOG_DIR, exist_ok=True)
    root = logging.getLogger('ocr')
    if root.handlers:
        return root
    root.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        '%(asctime)s | %(levelname)-8s | %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    # INFO rotativo: diario, retiene 14 días
    info_h = logging.handlers.TimedRotatingFileHandler(
        os.path.join(_LOG_DIR, 'ocr_info.log'),
        when='midnight', interval=1, backupCount=14,
        encoding='utf-8', utc=False
    )
    info_h.setLevel(logging.INFO)
    info_h.setFormatter(fmt)

    # WARNING/ERROR acumulativo: diario, retiene 30 días
    warn_h = logging.handlers.TimedRotatingFileHandler(
        os.path.join(_LOG_DIR, 'ocr_warnings.log'),
        when='midnight', interval=1, backupCount=30,
        encoding='utf-8', utc=False
    )
    warn_h.setLevel(logging.WARNING)
    warn_h.setFormatter(fmt)

    # Consola: solo startup INFO + WARNING/ERROR (filtrado por _StartupConsoleFilter)
    console_h = logging.StreamHandler()
    console_h.setLevel(logging.INFO)
    console_h.addFilter(_StartupConsoleFilter())
    console_h.setFormatter(logging.Formatter('%(levelname)s | %(message)s'))

    root.addHandler(info_h)
    root.addHandler(warn_h)
    root.addHandler(console_h)
    return root

logger = _setup_logging()

# --- Configuración de Logs de consola ---
# Configurable vía camera_config.json (no más nombres de cámara hardcodeados):
#   "console_log": {"only_frame_requests": true, "cameras": []}
# - only_frame_requests=True: silencia los logs del bucle de detección continua.
# - cameras: lista de nombres a loguear; vacío => todas (si only_frame_requests=False).
CAMERAS_TO_LOG = []
# Mostrar solo logs de frame requests (cuando Django solicita frames)
ONLY_FRAME_REQUESTS = True

def configure_console_logging(only_frame_requests=True, cameras_to_log=None):
    """Ajusta el filtro de logs de consola desde la configuración (camera_config.json)."""
    global ONLY_FRAME_REQUESTS, CAMERAS_TO_LOG
    ONLY_FRAME_REQUESTS = bool(only_frame_requests)
    CAMERAS_TO_LOG = list(cameras_to_log) if cameras_to_log else []

def should_log_camera(camera_name):
    """Determina si se deben mostrar logs para esta cámara"""
    if ONLY_FRAME_REQUESTS:
        return False  # Desactivar todos los logs de detección continua
    if not CAMERAS_TO_LOG:
        return True  # Si está vacío, mostrar todas
    return camera_name in CAMERAS_TO_LOG

# --- Registro Global de Detecciones Compartidas ---
# Diccionario compartido entre cámaras de un mismo "scope" (carril/grupo).
# El scope por defecto es el device_id (comportamiento histórico: todas las
# cámaras del dispositivo comparten). Si una cámara define 'detection_group' en
# su config, comparte SOLO con las del mismo grupo → permite múltiples carriles
# (p. ej. varias cámaras de categorización) sin que se pisen entre sí.
# Estructura: {scope: {'license_plate': ..., 'vehicle_type': ..., 'timestamps': ...}}
_shared_detections = {}
_shared_detections_lock = Lock()

def update_shared_detection(device_id, detection_type, value, confidence=0.0):
    """
    Actualiza el registro compartido de detecciones para un dispositivo.

    Args:
        device_id: ID del dispositivo (ej: 'OCR')
        detection_type: 'license_plate' o 'vehicle_type'
        value: Valor detectado
        confidence: Nivel de confianza (solo para patentes)
    """
    with _shared_detections_lock:
        if device_id not in _shared_detections:
            _shared_detections[device_id] = {
                'license_plate': None,
                'license_plate_confidence': 0.0,
                'license_plate_time': None,
                'vehicle_type': None,
                'vehicle_type_time': None
            }

        if detection_type == 'license_plate':
            _shared_detections[device_id]['license_plate'] = value
            _shared_detections[device_id]['license_plate_confidence'] = confidence
            _shared_detections[device_id]['license_plate_time'] = datetime.now()
        elif detection_type == 'vehicle_type':
            _shared_detections[device_id]['vehicle_type'] = value
            _shared_detections[device_id]['vehicle_type_time'] = datetime.now()

def get_shared_detection(device_id):
    """
    Obtiene las detecciones compartidas para un dispositivo.

    Args:
        device_id: ID del dispositivo (ej: 'OCR')

    Returns:
        Dict con detecciones recientes (últimos 5-10 segundos)
    """
    with _shared_detections_lock:
        if device_id not in _shared_detections:
            return {'license_plate': None, 'confidence': 0.0, 'vehicle_type': None}

        data = _shared_detections[device_id]
        now = datetime.now()
        result = {
            'license_plate': None,
            'confidence': 0.0,
            'vehicle_type': None
        }

        # Patente válida si fue detectada en los últimos 5 segundos
        if data['license_plate_time'] and (now - data['license_plate_time']).total_seconds() < 5:
            result['license_plate'] = data['license_plate']
            result['confidence'] = data['license_plate_confidence']

        # Tipo de vehículo válido si fue detectado en los últimos 60 segundos
        if data['vehicle_type_time'] and (now - data['vehicle_type_time']).total_seconds() < 60:
            result['vehicle_type'] = data['vehicle_type']

        return result

def clear_shared_detection(device_id):
    """
    Limpia las detecciones compartidas para un dispositivo (usado después de crear ticket).

    Args:
        device_id: ID del dispositivo (ej: 'OCR')
    """
    with _shared_detections_lock:
        if device_id in _shared_detections:
            _shared_detections[device_id] = {
                'license_plate': None,
                'license_plate_confidence': 0.0,
                'license_plate_time': None,
                'vehicle_type': None,
                'vehicle_type_time': None
            }

# --- Pool de modelos EasyOCR compartido entre cámaras de patente ---
# En vez de un Reader por cámara (N× memoria), un POOL de K modelos que las cámaras
# de patente toman prestados por cada readtext. Permite hasta K OCR en paralelo con
# solo K modelos en memoria. Una cámara saca un reader del pool, lo usa en exclusiva
# (el checkout garantiza que ningún otro hilo lo use a la vez) y lo devuelve.
# --- Hilo Lector de Video Dedicado ---
class VideoStreamReader:
    """
    Clase que lee frames de un stream de video en un hilo dedicado para
    evitar el lag del buffer de OpenCV.
    """
    def __init__(self, src=0, device_id='OCR', camera_name='', detection_group=None):
        lpr_sombra.verificar_camara(src)  # modo sombra: solo cámaras permitidas
        self._src = src
        self.reaperturas = 0
        self.stream = self._abrir_sombra() if lpr_sombra.ACTIVO else cv2.VideoCapture(src)
        # Timeout RTSP: evita bloqueos indefinidos en stream.read()
        self.stream.set(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000)
        self.stream.set(cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000)
        if not self.stream.isOpened():
            raise ValueError(f"No se pudo abrir la fuente de video: {src}")

        # Frame inicial vacío; el hilo llenará self.frame en el primer ciclo
        self.grabbed = False
        self.frame = None
        self.timestamp = datetime.now()
        self.stopped = False
        self.lock = Lock()
        self.device_id = device_id  # ID del dispositivo para detecciones compartidas
        self.camera_name = camera_name  # Nombre de la cámara para logs
        # Scope de detecciones compartidas: grupo/carril si se definió, sino el
        # device_id (comportamiento histórico). Cámaras del mismo scope comparten.
        self.detection_scope = detection_group or device_id

        # Última detección de patente (para FrameServer) - DEPRECATED, usar shared
        self.last_license_plate = None
        self.last_confidence = 0.0
        self.last_detection_time = None

        # Última detección de tipo de vehículo (para FrameServer) - DEPRECATED, usar shared
        self.last_vehicle_type = None
        self.last_vehicle_detection_time = None

        self.thread = Thread(target=self.update, args=())
        self.thread.daemon = True

    def start(self):
        self.thread.start()
        return self

    def _abrir_sombra(self):
        """Solo MODO SOMBRA: abre el video con tiempos de espera de 5 s desde el inicio
        (por el reenvío TCP un corte puede dejar la lectura colgada 30 s)."""
        try:
            return cv2.VideoCapture(self._src, cv2.CAP_FFMPEG, [
                cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 5000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 5000])
        except Exception:
            return cv2.VideoCapture(self._src)

    def update(self):
        consecutive_failures = 0
        MAX_CONSECUTIVE_FAILURES = 150  # ~5 s si el bucle va a 30 FPS

        while not self.stopped:
            grabbed, frame = self.stream.read()

            if not grabbed:
                consecutive_failures += 1
                logger.warning(
                    f"[{self.camera_name}] Frame no recibido "
                    f"(fallo {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})"
                )
                if lpr_sombra.ACTIVO and not self.stopped:
                    # MODO SOMBRA: el video llega por un reenvío TCP y puede cortarse.
                    # Se reabre enseguida en vez de esperar los 150 fallos.
                    import time as _t
                    try:
                        self.stream.release()
                    except Exception:
                        pass
                    _t.sleep(min(2 * consecutive_failures, 20))
                    self.stream = self._abrir_sombra()
                    self.reaperturas += 1
                    if self.stream.isOpened():
                        logger.warning(f"[{self.camera_name}] MODO SOMBRA: video reabierto (reapertura n° {self.reaperturas})")
                        consecutive_failures = 0
                    continue
                if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                    logger.error(
                        f"[{self.camera_name}] Stream detenido tras "
                        f"{MAX_CONSECUTIVE_FAILURES} fallos consecutivos."
                    )
                    self.stop()
                    return
                continue

            consecutive_failures = 0
            with self.lock:
                self.grabbed = grabbed
                # Guardar referencia directa, la copia se hace en CameraWorker solo cuando se necesita
                self.frame = frame
                self.timestamp = datetime.now()
            import time as _time; _time.sleep(0.03)  # ~30fps max, evita busy-loop al 100% CPU

    def read(self):
        with self.lock:
            if self.frame is None:
                return None, None
            # Devolver referencia directa - la copia se hace solo cuando sea necesario
            return self.frame, self.timestamp

    def is_running(self):
        return not self.stopped


    def get_latest_frame(self):
        """Obtiene el frame mas reciente capturado para FrameServer"""
        with self.lock:
            # Copia necesaria aquí porque FrameServer lo codifica en otro thread
            return self.frame.copy() if self.frame is not None else None

    def update_detection(self, license_plate, confidence=0.0):
        """Actualiza la última patente detectada (llamado por CameraWorker)"""
        # Actualizar registro local (legacy)
        with self.lock:
            self.last_license_plate = license_plate
            self.last_confidence = confidence
            self.last_detection_time = datetime.now()

        # Actualizar registro compartido global
        update_shared_detection(self.detection_scope, 'license_plate', license_plate, confidence)

        logger.info(
            f"[SHARED] Patente guardada: '{license_plate}' | Camera: {self.camera_name} | Device: {self.device_id}"
        )

    def update_vehicle_type(self, vehicle_type):
        """Actualiza el último tipo de vehículo detectado (llamado por CameraWorker)"""
        # Actualizar registro local (legacy)
        with self.lock:
            self.last_vehicle_type = vehicle_type
            self.last_vehicle_detection_time = datetime.now()

        # Actualizar registro compartido global
        update_shared_detection(self.detection_scope, 'vehicle_type', vehicle_type)

        logger.info(
            f"[SHARED] Tipo vehículo guardado: '{vehicle_type}' | Camera: {self.camera_name} | Device: {self.device_id}"
        )

    def clear_detection(self):
        """Limpia la última detección (usado después de crear ticket para evitar duplicados)"""
        with self.lock:
            self.last_license_plate = None
            self.last_confidence = 0.0
            self.last_detection_time = None
            self.last_vehicle_type = None
            self.last_vehicle_detection_time = None

        # Limpiar también el registro compartido
        clear_shared_detection(self.detection_scope)

        logger.info(f"[CLEAR] Detección limpiada | Camera: {self.camera_name} | Device: {self.device_id}")

    def get_latest_local_detection(self):
        """
        Obtiene la detección LOCAL de esta cámara (sin mezclar con otras).
        """
        now = datetime.now()
        result = {
            'license_plate': None,
            'confidence': 0.0,
            'vehicle_type': None
        }
        with self.lock:
            # Patente local válida por 60 segundos (permite tiempo al usuario para presionar botón)
            if self.last_detection_time and (now - self.last_detection_time).total_seconds() < 60:
                result['license_plate'] = self.last_license_plate
                result['confidence'] = self.last_confidence

            # Tipo de vehículo local válido por 60 segundos
            if self.last_vehicle_detection_time and (now - self.last_vehicle_detection_time).total_seconds() < 60:
                result['vehicle_type'] = self.last_vehicle_type

        return result

    def get_latest_detection(self, strict_camera=False):
        """
        Obtiene última detección para FrameServer.

        Args:
            strict_camera: Si es True, la patente sale SOLO de esta cámara.
        """
        if strict_camera:
            local_result = self.get_latest_local_detection()

            # Mantener compatibilidad: si esta cámara no clasifica vehículo,
            # usar el tipo de vehículo compartido del mismo scope (carril/grupo).
            if not local_result.get('vehicle_type'):
                shared_result = get_shared_detection(self.detection_scope)
                local_result['vehicle_type'] = shared_result.get('vehicle_type')

            if should_log_camera(self.camera_name):
                logger.debug(f"[VIDEO STREAM] Detección estricta cámara '{self.camera_name}': {local_result}")
            return local_result

        # Modo legacy: detección compartida entre cámaras del mismo scope.
        result = get_shared_detection(self.detection_scope)
        if should_log_camera(self.camera_name):
            logger.debug(f"[VIDEO STREAM] Detecciones compartidas para scope '{self.detection_scope}': {result}")
        return result

    def stop(self):
        self.stopped = True
        import threading as _threading
        # Un hilo no puede hacerse join a sí mismo (RuntimeError)
        if self.thread.is_alive() and _threading.current_thread() != self.thread:
            self.thread.join(timeout=1.0)
        
        if self.stream.isOpened():
            self.stream.release()

# --- FlowLayout personalizado para comportamiento responsive ---
class FlowLayout(QLayout):
    def __init__(self, parent=None, margin=0, spacing=5):
        super(FlowLayout, self).__init__(parent)
        self.setContentsMargins(margin, margin, margin, margin)
        self.setSpacing(spacing)
        self.itemList = []

    def addItem(self, item):
        self.itemList.append(item)

    def count(self):
        return len(self.itemList)

    def itemAt(self, index):
        if 0 <= index < len(self.itemList):
            return self.itemList[index]
        return None

    def takeAt(self, index):
        if 0 <= index < len(self.itemList):
            return self.itemList.pop(index)
        return None

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.doLayout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super(FlowLayout, self).setGeometry(rect)
        self.doLayout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self.itemList:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def doLayout(self, rect, testOnly):
        x = rect.x()
        y = rect.y()
        lineHeight = 0
        for item in self.itemList:
            widget = item.widget()
            spaceX = self.spacing()
            spaceY = self.spacing()
            nextX = x + item.sizeHint().width() + spaceX
            if nextX - spaceX > rect.right() and lineHeight > 0:
                x = rect.x()
                y += lineHeight + spaceY
                nextX = x + item.sizeHint().width() + spaceX
                lineHeight = 0
            if not testOnly:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = nextX
            lineHeight = max(lineHeight, item.sizeHint().height())
        return y + lineHeight - rect.y()

# --- Clases de la aplicación ---

from pathlib import Path

from PIL import Image
from ultralytics import YOLO
from torchvision import transforms as _tv_transforms
from torchvision.models import mobilenet_v3_small as _mobilenet_v3_small

# Clasificador de categoría de vehículo (entrenado con vehicle_classifier/,
# ver ese README). Vive fuera de src/ para no mezclar código de entrenamiento
# con la app.
_CLASSIFIER_DIR = Path(__file__).resolve().parent.parent / "vehicle_classifier" / "model"
_CLASSIFIER_IMG_SIZE = 224
_CLASSIFIER_MEAN = [0.485, 0.456, 0.406]
_CLASSIFIER_STD = [0.229, 0.224, 0.225]


class VehicleDetector:
    def __init__(self, device='cpu', classification_config=None):
        # Cargar configuración de localización (externalizable vía JSON).
        self._load_classification_config(classification_config or DEFAULT_VEHICLE_CLASSIFICATION)
        self.classifier, self.classifier_classes = self._load_classifier()
        self._classifier_transform = _tv_transforms.Compose([
            _tv_transforms.Resize(int(_CLASSIFIER_IMG_SIZE * 1.14)),
            _tv_transforms.CenterCrop(_CLASSIFIER_IMG_SIZE),
            _tv_transforms.ToTensor(),
            _tv_transforms.Normalize(_CLASSIFIER_MEAN, _CLASSIFIER_STD),
        ])
        try:
            # Ruta absoluta (ver _PROJECT_ROOT / CONFIG_FILE): mismo motivo,
            # no depender del cwd del proceso para encontrar el archivo.
            self.model = YOLO(os.path.join(_PROJECT_ROOT, 'yolov5su.pt'))
            # PyTorch espera 'cuda' en lugar de 'gpu'
            target_device = 'cuda' if device == 'gpu' else device

            if target_device == 'cuda' and not torch.cuda.is_available():
                logger.warning("Se solicitó CUDA para YOLO pero no está disponible. Usando CPU.")
                final_device = 'cpu'
            elif target_device == 'cuda':
                # Verificar que torchvision NMS funcione en CUDA antes de confirmar el dispositivo
                try:
                    import torchvision as _tv
                    _dummy_boxes = torch.zeros(1, 4, device='cuda')
                    _dummy_scores = torch.zeros(1, device='cuda')
                    _tv.ops.nms(_dummy_boxes, _dummy_scores, 0.5)
                    final_device = 'cuda'
                except (NotImplementedError, RuntimeError) as _e:
                    logger.warning(f"torchvision NMS no soportado en CUDA ({_e}). Usando CPU para YOLO.")
                    final_device = 'cpu'
            else:
                final_device = target_device
            self.model.to(final_device)
            logger.info(f"YOLOv5s model loaded successfully on device: {final_device}.", extra={'is_startup': True})
        except Exception as e:
            logger.error(f"Error loading YOLOv5s model: {e}", exc_info=True)
            self.model = None

    def _load_classification_config(self, cfg):
        """
        Normaliza la configuración de localización a estructuras internas.
        Construye:
          - self.confidence_threshold: umbral global mínimo (YOLO).
          - self.classifier_confidence_threshold: umbral mínimo del clasificador.
          - self.target_classes: {yolo_class} candidatas a "vehículo".
          - self.class_thresholds: {yolo_class: umbral de confianza}.
          - self.categorization_mode: cómo se categoriza 'truck' (ver detect()).
          - self.category_overrides: {categoría del clasificador: categoría a publicar}.
        """
        try:
            self.confidence_threshold = float(cfg.get('global_confidence_threshold', 0.2))
        except (TypeError, ValueError):
            self.confidence_threshold = 0.2
        try:
            self.classifier_confidence_threshold = float(cfg.get('classifier_confidence_threshold', 0.5))
        except (TypeError, ValueError):
            self.classifier_confidence_threshold = 0.5

        self.categorization_mode = cfg.get('categorization_mode', 'classifier')
        if self.categorization_mode not in CATEGORIZATION_MODES:
            self.categorization_mode = 'classifier'

        # Reasignación opcional de categorías (ej. publicar SUV como Camioneta).
        # Por defecto cada categoría se mapea a sí misma (sin cambios).
        raw_overrides = cfg.get('category_overrides', {}) or {}
        self.category_overrides = {}
        for category in VEHICLE_TAXONOMY:
            target = raw_overrides.get(category, category)
            self.category_overrides[category] = target if target in VEHICLE_TAXONOMY else category

        self.target_classes = set()
        self.class_thresholds = {}

        for entry in cfg.get('classes', []) or []:
            yolo_class = entry.get('yolo_class')
            if not yolo_class:
                continue
            self.target_classes.add(yolo_class)
            try:
                self.class_thresholds[yolo_class] = float(entry.get('confidence_threshold', self.confidence_threshold))
            except (TypeError, ValueError):
                self.class_thresholds[yolo_class] = self.confidence_threshold

        # Salvaguarda: si la config quedó vacía, volver a los defaults.
        if not self.target_classes:
            self._load_classification_config(DEFAULT_VEHICLE_CLASSIFICATION)

    def _load_classifier(self):
        """
        Carga el clasificador de categoría entrenado (vehicle_classifier/).
        Si no está disponible (todavía no se entrenó), degrada con un aviso:
        las detecciones se van a publicar como "Vehiculo" genérico.
        """
        classes_path = _CLASSIFIER_DIR / "classes.json"
        weights_path = _CLASSIFIER_DIR / "best_classifier.pt"
        if not classes_path.exists() or not weights_path.exists():
            logger.warning(
                f"No se encontró el clasificador de vehículos entrenado en {_CLASSIFIER_DIR} "
                "(faltan classes.json o best_classifier.pt). Las detecciones se van a "
                "publicar como 'Vehiculo' genérico hasta que se entrene "
                "(ver vehicle_classifier/train.py).",
                extra={'is_startup': True},
            )
            return None, []
        try:
            classes = json.loads(classes_path.read_text(encoding='utf-8'))
            model = _mobilenet_v3_small(weights=None)
            in_features = model.classifier[3].in_features
            model.classifier[3] = torch.nn.Linear(in_features, len(classes))
            model.load_state_dict(torch.load(weights_path, map_location='cpu'))
            model.eval()
            logger.info(f"Clasificador de vehículos cargado ({len(classes)} categorías): {classes}",
                        extra={'is_startup': True})
            return model, classes
        except Exception as e:
            logger.error(f"Error cargando el clasificador de vehículos: {e}", exc_info=True)
            return None, []

    def _classify_crop(self, frame, coords):
        """
        Corre el clasificador entrenado sobre el recorte de la detección.
        Devuelve (label, confianza). Si el clasificador no está disponible o
        su confianza no llega al umbral configurado, devuelve "Vehiculo"
        genérico en vez de arriesgar una categoría específica equivocada.
        """
        self._ultima_apuesta = None
        if self.classifier is None:
            return "Vehiculo", 0.0

        x1, y1, x2, y2 = coords
        h, w = frame.shape[:2]
        x1, y1 = max(x1, 0), max(y1, 0)
        x2, y2 = min(x2, w), min(y2, h)
        if x2 <= x1 or y2 <= y1:
            return "Vehiculo", 0.0

        crop_rgb = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2RGB)
        tensor = self._classifier_transform(Image.fromarray(crop_rgb)).unsqueeze(0)
        with torch.no_grad():
            probs = torch.softmax(self.classifier(tensor), dim=1)[0]
            best_idx = int(probs.argmax())
            best_conf = float(probs[best_idx])

        # Apuesta cruda (aunque no llegue al umbral): la usa el modo sombra.
        self._ultima_apuesta = (self.classifier_classes[best_idx], best_conf)

        if best_conf < self.classifier_confidence_threshold:
            return "Vehiculo", best_conf
        return self.classifier_classes[best_idx], best_conf

    def _categorize(self, class_name, frame, coords):
        """
        Decide la categoría final de una detección YOLO según categorization_mode.
        Para toda clase que no sea 'truck', o en el modo "classifier" (default),
        el clasificador entrenado decide directo entre las 6 categorías. Los
        modos alternativos solo cambian cómo se trata específicamente 'truck':

          - "legacy_truck": 'truck' siempre es "Pickup" (como en LPR-2.0.0),
            sin pasar por el clasificador.
          - "mixed_truck": 'truck' sí pasa por el clasificador; Auto queda
            Auto, SUV/Camioneta/Pickup se colapsan a Pickup. Un resultado
            Moto/Bicicleta (inconsistente para una caja que YOLO ya tipificó
            como 'truck') cae a "Vehiculo" genérico en vez de forzar una
            de las dos categorías.
        """
        if class_name == 'truck' and self.categorization_mode == 'legacy_truck':
            return "Pickup", 0.0

        if class_name == 'truck' and self.categorization_mode == 'mixed_truck':
            raw_type, confidence = self._classify_crop(frame, coords)
            if raw_type == "Auto":
                return "Auto", confidence
            if raw_type in ("SUV", "Camioneta", "Pickup"):
                return "Pickup", confidence
            return "Vehiculo", confidence

        return self._classify_crop(frame, coords)

    def detect(self, frame, frame_timestamp):
        if self.model is None:
            return [], []
        results = self.model(frame, conf=self.confidence_threshold, verbose=False)
        result = results[0]
        detections_data = []
        detection_messages = []
        apuestas = []                      # apuesta cruda de cada detección (modo sombra)
        self.ultima_clasificacion = None
        ts = frame_timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        for box in result.boxes:
            class_id = int(box.cls[0])
            class_name = self.model.names[class_id]
            confidence = float(box.conf[0])

            if class_name in self.target_classes:
                # Aplicar umbral específico por clase
                class_threshold = self.class_thresholds.get(class_name, self.confidence_threshold)

                if confidence >= class_threshold:
                    coords = tuple(map(int, box.xyxy[0]))
                    x1, y1, x2, y2 = coords
                    area = (x2 - x1) * (y2 - y1)
                    if area <= 0:
                        continue

                    # --- Categoría final: según categorization_mode (ver _categorize) ---
                    self._ultima_apuesta = None
                    vehicle_type, classifier_conf = self._categorize(class_name, frame, coords)
                    apuestas.append((getattr(self, '_ultima_apuesta', None), class_name, confidence))
                    # Reasignación opcional configurada por el usuario (ver category_overrides).
                    final_type = self.category_overrides.get(vehicle_type, vehicle_type)
                    logger.info(
                        f"[VEHICLE_CLASSIFY] yolo_class={class_name} area={area} "
                        f"clasificador='{vehicle_type}' (confianza={classifier_conf:.3f}) -> publicado='{final_type}'"
                    )
                    vehicle_type = final_type

                    detections_data.append((coords, vehicle_type, area))
                    detection_messages.append((ts, vehicle_type))

        # Un solo vehículo por frame: el de mayor área (el más cercano/prominente)
        if detections_data:
            best_idx = max(range(len(detections_data)), key=lambda i: detections_data[i][2])
            apuesta, yolo_clase, yolo_conf = apuestas[best_idx]
            alto_frame, ancho_frame = frame.shape[:2]
            self.ultima_clasificacion = {
                'publicado': detections_data[best_idx][1],
                'apuesta': self.category_overrides.get(apuesta[0], apuesta[0]) if apuesta else None,
                'seguridad': round(apuesta[1], 4) if apuesta else None,
                'umbral': self.classifier_confidence_threshold,
                'yolo_clase': yolo_clase, 'yolo_conf': round(yolo_conf, 3),
                'area_pct': round(100.0 * detections_data[best_idx][2] / max(1, alto_frame * ancho_frame), 1),
            }
            detections_data = [(detections_data[best_idx][0], detections_data[best_idx][1])]
            detection_messages = [detection_messages[best_idx]]

        return detections_data, detection_messages

class CameraWorker(QObject):
    frame_ready = pyqtSignal(int, np.ndarray, list)
    connection_error = pyqtSignal(int, str)
    average_detection_ready = pyqtSignal(int, str, str)
    finished = pyqtSignal()
    log_debug = pyqtSignal(str)
 
     # --- CONSTANTES PARA CORRECCIÓN DE PATENTES ---
    PLATE_PATTERN_NEW = ['L', 'L', 'N', 'N', 'N', 'L', 'L']
    PLATE_PATTERN_OLD = ['L', 'L', 'L', 'N', 'N', 'N']

    LETTER_CONFUSIONS = {
        '0': 'O',
        '1': 'I',
        '5': 'S',
        '8': 'B',
        '2': 'Z',
        '7': 'B',
        '6': 'D',
        '4': 'A',
        '3': 'B'
    }

    NUMBER_CONFUSIONS = {
        'O': '0',
        'I': '1',
        'S': '5',
        'B': '8',
        'Z': '2',
        'T': '1',
        'A': '4'
    }

    def apply_position_aware_correction(self, text):
        candidates = []

        for pattern in (self.PLATE_PATTERN_NEW, self.PLATE_PATTERN_OLD):
            if len(text) != len(pattern):
                continue

            corrected = list(text)

            for i, ch in enumerate(text):
                expected = pattern[i]

                if expected == 'L':
                    if ch.isdigit() and ch in self.LETTER_CONFUSIONS:
                        corrected[i] = self.LETTER_CONFUSIONS[ch]

                elif expected == 'N':
                    if ch.isalpha() and ch in self.NUMBER_CONFUSIONS:
                        corrected[i] = self.NUMBER_CONFUSIONS[ch]

            candidates.append("".join(corrected))

        # Si no se generó ningún candidato exacto (largo incorrecto por un char),
        # intentar corregir contra ambos patrones truncando o extendiendo.
        # Cubre casos donde EasyOCR lee 5 u 8 chars en lugar de 6 o 7.
        if not candidates and 5 <= len(text) <= 8:
            for pattern in (self.PLATE_PATTERN_NEW, self.PLATE_PATTERN_OLD):
                pat_len = len(pattern)
                working = list(text)

                # Agregar un char si falta uno
                if len(working) == pat_len - 1:
                    # El char faltante suele ser el último; lo inferimos del patrón
                    last_expected = pattern[-1]
                    if last_expected == 'L':
                        working.append('X')  # placeholder de letra
                    else:
                        working.append('0')  # placeholder de número

                # Quitar un char si sobra uno (tomar los primeros pat_len)
                elif len(working) == pat_len + 1:
                    working = working[:pat_len]

                if len(working) != pat_len:
                    continue

                corrected = list(working)
                for i, ch in enumerate(working):
                    expected = pattern[i]
                    if expected == 'L':
                        if ch.isdigit() and ch in self.LETTER_CONFUSIONS:
                            corrected[i] = self.LETTER_CONFUSIONS[ch]
                    elif expected == 'N':
                        if ch.isalpha() and ch in self.NUMBER_CONFUSIONS:
                            corrected[i] = self.NUMBER_CONFUSIONS[ch]

                candidate = "".join(corrected)
                if candidate not in candidates:
                    candidates.append(candidate)

        return candidates

    def __init__(self, camera_index, config, device, api_url, redis_publisher=None, frame_server=None, averaging_enabled=True, vehicle_classification=None, plate_recognition=None, performance=None):
        super().__init__()
        self.camera_index = camera_index
        self.config = config
        self.url = config['url']
        self.processing_type = config['processing_type']
        self.device = device
        # Motor de lectura de patente: "fast_alpr" (default, nuevo) o "legacy_cv"
        # (Canny+contornos+EasyOCR, el de LPR-2.0.0). Solo aplica si processing_type=='plate'.
        self.plate_engine = config.get('plate_engine', 'fast_alpr')
        # Config de categorización de vehículos (externalizable vía JSON)
        self.vehicle_classification = vehicle_classification
        # Config de reconocimiento de patente (fast-alpr: detector + OCR)
        self.plate_recognition = plate_recognition or DEFAULT_PLATE_RECOGNITION
        # Config de rendimiento (tope de hilos, pool EasyOCR del motor legacy_cv, etc.)
        self.performance = performance or DEFAULT_PERFORMANCE
        try:
            self.max_plate_candidates = max(1, int(self.performance.get('max_plate_candidates', 8)))
        except (TypeError, ValueError):
            self.max_plate_candidates = 8
        try:
            self.plate_reader_pool_size = int(self.performance.get('plate_reader_pool_size', 2))
        except (TypeError, ValueError):
            self.plate_reader_pool_size = 2
        self._reader_pool = None  # Queue de readers EasyOCR si se usa pool; None si reader propio
        self.plate_reader = None  # Reader EasyOCR propio (solo motor legacy_cv sin pool)
        self.averaging_enabled = averaging_enabled
        self._is_running = True
        # --- Contrapresión de frames hacia la GUI ---
        # Evita que la cola de eventos Qt acumule frames (fuga de memoria/OOM) cuando
        # el hilo de la GUI no consume tan rápido como el worker emite.
        self._pending_lock = Lock()
        self._pending_frames = 0
        self.MAX_PENDING_FRAMES = 2  # frames en vuelo máximos por cámara
        # Ancho máximo del frame que se manda a la GUI (esta lo reescala a <=640 igual)
        self.DISPLAY_MAX_WIDTH = 640
        # --- Fin contrapresión ---
        self.vehicle_detector = None
        self.alpr = None  # instancia de fast_alpr.ALPR, se crea en run() (motor fast_alpr)
        try:
            self.min_plate_confidence = float(self.plate_recognition.get('min_confidence', 0.35))
        except (TypeError, ValueError):
            self.min_plate_confidence = 0.35
        # Reglas de filtro (por cámara, ver FILTER_CONDITION_TYPES). Las configs
        # viejas (plate_size_filter / direction_filter) se convierten solas.
        self.config = migrate_camera_filters(self.config)
        self.filter_rules = PlateRuleFilter(self.config.get('filter_rules'))
        self._rule_debug = {}       # {texto: info} para dibujar en modo prueba
        self._det_confidence = {}   # {texto: confianza OCR} de las detecciones recientes
        self.frame_skip = self._parse_frame_skip(config)
        # --- Búfer para promediar detecciones (vence por silencio) ---
        self.averager = DetectionAverager.from_performance(self.performance)
        # --- Fin del búfer ---
        self.api_url = api_url
        # Flag para desactivar el POST al backend mientras se depura
        self.enable_api_post = False
        self._logged_api_disabled = False
        self.redis_publisher = redis_publisher
        self.frame_server = frame_server
        self.vs = None  # VideoStreamReader para FrameServer
        self.send_cooldown_seconds = 5  # Evita postear en bucle la misma patente
        self.last_sent_plate = None
        self.last_sent_at = datetime.min
        self.log_debug.emit(f"Cámara {self.camera_index+1}: Promediado de detecciones {'Habilitado' if self.averaging_enabled else 'Deshabilitado'}.")

    def _parse_frame_skip(self, config):
        default_skip = 10 if self.processing_type == 'plate' else 20
        try:
            frame_skip = int(config.get('frame_skip', default_skip))
        except (ValueError, TypeError):
            frame_skip = default_skip
        # Al menos 1 para evitar división por cero.
        return max(1, frame_skip)

    # Campos de la config de cámara que se aplican SIN reiniciar la cámara.
    # Cualquier otro cambio (url, tipo, motor, dispositivo, nombre, grupo)
    # requiere reiniciar solo esta cámara (ver PlateDetectorApp._apply_settings_live).
    HOT_FIELDS = ('frame_skip', 'averaging_enabled', 'filter_rules', 'roi_points', 'role')

    def apply_hot_config(self, new_config, api_url=None):
        """
        Aplica en caliente los ajustes que no necesitan recargar el modelo ni
        reconectar el video. Se llama desde el hilo de la GUI; cada asignación
        reemplaza el objeto entero (atómico bajo el GIL), así el hilo de la
        cámara siempre ve una config completa, vieja o nueva.
        """
        new_config = migrate_camera_filters(new_config)
        merged = dict(self.config)
        for key in self.HOT_FIELDS:
            if key in new_config:
                merged[key] = new_config[key]
            else:
                merged.pop(key, None)
        self.config = merged

        self.frame_skip = self._parse_frame_skip(merged)

        averaging = bool(merged.get('averaging_enabled', True))
        if averaging != self.averaging_enabled:
            self.averager.clear()
            self.averaging_enabled = averaging

        self.filter_rules.update_config(merged.get('filter_rules'))

        if api_url is not None:
            self.api_url = api_url

        if self.redis_publisher:
            camera_name = merged.get('name', f'Cámara {self.camera_index + 1}')
            self.redis_publisher.update_camera_status(camera_name, connected=True, role=merged.get('role', ''))

    def _dispatch_detection(self, detection_text, frame):
        """Manda una lectura al promediado o directo, según la config actual."""
        if self.averaging_enabled:
            self._add_to_detection_buffer(detection_text, frame)
        else:
            self._send_detection_immediately(detection_text, frame)

    def _filter_by_rules(self, detections_data, frame):
        """
        Pasa cada patente detectada por las reglas de filtro de la cámara.
        Devuelve los textos a publicar ahora (incluye lecturas retenidas que se
        liberan al decidirse el sentido del vehículo).
        """
        frame_height, frame_width = frame.shape[:2]
        now = datetime.now().timestamp()
        debug = self.filter_rules.config.get('debug_enabled', False)
        camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
        to_publish = []
        for bbox, text in detections_data:
            publish, info = self.filter_rules.observe(
                bbox, text, frame_height, frame_width, now, self._det_confidence.get(text))
            to_publish.extend(publish)
            if debug:
                self._rule_debug[text] = info
                change = info.get('change')
                extra = []
                if info.get('direction'):
                    extra.append(f"sentido={info['direction']}"
                                 + (f" ({change:+.0%})" if isinstance(change, float) else ''))
                conf = self._det_confidence.get(text)
                if conf is not None:
                    extra.append(f"confianza={conf:.2f}")
                liberadas = len(publish) - (1 if info['result'] == 'publicada' else 0)
                self.log_debug.emit(
                    f"[{camera_name}] [FILTRO] '{text}' tamaño={info['size']:.1%} "
                    + ' '.join(extra) + f" -> {info['result'].upper()} ({info.get('detalle', '')})"
                    + (f" (+{liberadas} retenidas liberadas)" if liberadas > 0 else '')
                )
        if len(self._det_confidence) > 200:
            self._det_confidence = {}
        return to_publish

    def _expire_rule_tracks(self, frame):
        """Cierra vehículos que dejaron de verse y suelta lo retenido si corresponde."""
        publish, closed = self.filter_rules.expire(datetime.now().timestamp())
        if closed and self.filter_rules.config.get('debug_enabled', False):
            camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
            for track in closed:
                change = track.get('change')
                change_txt = f"{change:+.0%}" if isinstance(change, float) else '-'
                self.log_debug.emit(
                    f"[{camera_name}] [FILTRO] vehículo #{track['id']} terminado: "
                    f"sentido={track['direction']} cambio de tamaño={change_txt} "
                    f"lecturas={len(track['heights'])} patentes={sorted(track['texts'])}"
                )
                for text in track['texts']:
                    self._rule_debug.pop(text, None)
        for text in publish:
            self._dispatch_detection(text, frame)

    def notify_frame_consumed(self):
        """La GUI llama esto tras dibujar el frame, liberando un hueco en la cola."""
        with self._pending_lock:
            if self._pending_frames > 0:
                self._pending_frames -= 1

    def run(self):
        try:
            logger.info(f"Cámara {self.camera_index+1}: Cargando modelo para '{self.processing_type}' en dispositivo '{self.device}'...", extra={'is_startup': True})
            if self.redis_publisher:
                camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
                self.redis_publisher.update_camera_status(camera_name, connected=True, role=self.config.get('role', ''))
            if self.processing_type == 'plate' and self.plate_engine == 'legacy_cv':
                use_gpu = (self.device == 'gpu' and torch.cuda.is_available())
                if self.device == 'gpu' and not torch.cuda.is_available():
                    logger.warning(f"Cámara {self.camera_index+1}: Se solicitó GPU pero no está disponible. Usando CPU.")
                if self.plate_reader_pool_size > 0:
                    # Pool compartido de K modelos: hasta K cámaras leen patente en paralelo.
                    self._reader_pool = get_plate_reader_pool(use_gpu, self.plate_reader_pool_size)
                    self.plate_reader = None
                    logger.info(f"Cámara {self.camera_index+1}: usando pool EasyOCR (size={self.plate_reader_pool_size}, gpu={use_gpu}).", extra={'is_startup': True})
                else:
                    # Sin pool: modelo propio por cámara (máximo paralelismo, máxima memoria).
                    import easyocr
                    self.plate_reader = easyocr.Reader(['es'], gpu=use_gpu)
                    logger.info(f"Cámara {self.camera_index+1}: Realizando 'warm-up' del modelo EasyOCR...", extra={'is_startup': True})
                    _ = self.plate_reader.readtext(np.zeros((100, 100, 3), dtype=np.uint8))
                    logger.info(f"Cámara {self.camera_index+1}: 'Warm-up' de EasyOCR completado.", extra={'is_startup': True})
                logger.info(f"Cámara {self.camera_index+1}: motor de patente = 'legacy_cv' (Canny+contornos+EasyOCR).", extra={'is_startup': True})
            elif self.processing_type == 'plate':
                use_gpu = (self.device == 'gpu' and torch.cuda.is_available())
                if self.device == 'gpu' and not torch.cuda.is_available():
                    logger.warning(f"Cámara {self.camera_index+1}: Se solicitó GPU pero no está disponible. Usando CPU.")
                from fast_alpr import ALPR
                detector_model = self.plate_recognition.get('detector_model', 'yolo-v9-t-384-license-plate-end2end')
                ocr_model = self.plate_recognition.get('ocr_model', 'argentinian-plates-cnn-synth-model')
                try:
                    detector_conf_thresh = float(self.plate_recognition.get('detector_conf_thresh', 0.4))
                except (TypeError, ValueError):
                    detector_conf_thresh = 0.4
                self.alpr = ALPR(
                    detector_model=detector_model,
                    detector_conf_thresh=detector_conf_thresh,
                    ocr_model=ocr_model,
                    ocr_device=('cuda' if use_gpu else 'cpu'),
                )
                logger.info(
                    f"Cámara {self.camera_index+1}: fast-alpr cargado (detector='{detector_model}', "
                    f"ocr='{ocr_model}', gpu={use_gpu}).", extra={'is_startup': True}
                )
                logger.info(f"Cámara {self.camera_index+1}: Realizando 'warm-up' de fast-alpr...", extra={'is_startup': True})
                _ = self.alpr.predict(np.zeros((200, 400, 3), dtype=np.uint8))
                logger.info(f"Cámara {self.camera_index+1}: 'Warm-up' de fast-alpr completado.", extra={'is_startup': True})
            elif self.processing_type == 'vehicle':
                self.vehicle_detector = VehicleDetector(device=self.device, classification_config=self.vehicle_classification)
                if self.vehicle_detector.model:
                    logger.info(f"Cámara {self.camera_index+1}: Realizando 'warm-up' del modelo YOLO...", extra={'is_startup': True})
                    _ = self.vehicle_detector.model(np.zeros((640, 480, 3), dtype=np.uint8), verbose=False)
                    logger.info(f"Cámara {self.camera_index+1}: 'Warm-up' de YOLO completado.", extra={'is_startup': True})
            plate_engine_ready = (self.alpr is not None) or (self.plate_reader is not None) or (self._reader_pool is not None)
            if (self.processing_type == 'plate' and not plate_engine_ready) or \
               (self.processing_type == 'vehicle' and (not self.vehicle_detector or not self.vehicle_detector.model)):
                raise RuntimeError("El objeto del modelo no se pudo inicializar.")
            logger.info(f"Cámara {self.camera_index+1}: Modelo cargado correctamente.", extra={'is_startup': True})
        except Exception as e:
            self.connection_error.emit(self.camera_index, f"Error al cargar o calentar modelo: {e}")
            self.finished.emit()
            return

        while self._is_running:
            vs = None
            try:
                logger.info(f"Cámara {self.camera_index+1}: Conectando a {self.url}...", extra={'is_startup': True})
                # Obtener device_id del redis_publisher si está disponible
                device_id = getattr(self.redis_publisher, 'device_id', 'OCR') if self.redis_publisher else 'OCR'
                camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
                # Grupo/carril opcional para scoping de detecciones compartidas.
                detection_group = self.config.get('detection_group') or None
                vs = VideoStreamReader(src=self.url, device_id=device_id, camera_name=camera_name, detection_group=detection_group).start()
                self.vs = vs  # Guardar referencia para FrameServer

                # Registrar VideoStreamReader en FrameServer
                if self.frame_server:
                    camera_name = self.config.get('name', f'Camara {self.camera_index + 1}')
                    self.frame_server.register_camera(camera_name, vs)
                QThread.msleep(2000) # Esperar 2 segundos para que el stream se estabilice y lea el primer frame
                if not vs.is_running() or vs.read()[0] is None:
                    raise ConnectionError("Fallo al iniciar VideoStreamReader o leer el primer frame.")
                self.connection_error.emit(self.camera_index, f"Cámara {self.camera_index+1} conectada.")
            except (ValueError, ConnectionError) as e:
                self.connection_error.emit(self.camera_index, f"No se pudo conectar a la cámara {self.camera_index+1}. Reintentando en 5s... ({e})")
                
                if self.redis_publisher:
                    camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
                    self.redis_publisher.update_camera_status(camera_name, connected=False, error=str(e), role=self.config.get('role', ''))
                if vs:

                    # Desregistrar de FrameServer
                    if self.frame_server:
                        camera_name = self.config.get('name', f'Camara {self.camera_index + 1}')
                        self.frame_server.unregister_camera(camera_name)
                    vs.stop()
                QThread.sleep(5)
                continue

            last_detections_data = []
            detection_ttl_seconds = 1.5  # Aumentado para mayor persistencia visual
            last_detection_time = 0
            
            frame_counter = 0
            gc_counter = 0  # Contador para garbage collection periódico

            # Variables para limitar los FPS de la interfaz gráfica (UI) y evitar saturación de memoria
            last_display_time = 0
            display_interval = 1.0 / 15.0  # Máximo 15 FPS para visualización
            
            while self._is_running:
                if not vs.is_running():
                    self.connection_error.emit(self.camera_index, f"Se perdió la conexión con la cámara {self.camera_index+1}. Intentando reconectar...")
                    break

                frame, frame_timestamp = vs.read()
                if frame is None:
                    QThread.msleep(10)
                    continue

                frame_counter += 1
                detection_messages_for_log = []

                current_time = datetime.now().timestamp()
                # self.frame_skip se lee en cada vuelta: un cambio en Ajustes aplica en caliente.
                is_detection_frame = (frame_counter % self.frame_skip == 0)
                is_display_frame = (current_time - last_display_time) >= display_interval

                # Solo copiar el frame cuando se va a procesar o mostrar (reduce carga CPU)
                if not is_detection_frame and not is_display_frame:
                    QThread.msleep(66)
                    continue

                processed_frame = frame.copy()

                # --- Lógica de Detección (solo en frames seleccionados) ---
                if is_detection_frame:
                    try:
                        if self.processing_type == 'plate':
                            detections_data, detection_messages_for_log = self.get_plate_detections(processed_frame, frame_timestamp)
                        elif self.processing_type == 'vehicle':
                            masked_vehicle_frame = self.apply_polygon_mask(processed_frame)
                            detections_data, detection_messages_for_log = self.vehicle_detector.detect(masked_vehicle_frame, frame_timestamp)
                            if lpr_sombra.ACTIVO and self.redis_publisher:
                                lpr_sombra.publicar_clasificacion(
                                    self.redis_publisher.redis_client,
                                    self.config.get('name', f'Cámara {self.camera_index + 1}'),
                                    getattr(self.vehicle_detector, 'ultima_clasificacion', None))

                        if detections_data:
                            # Si encontramos algo, actualizamos las detecciones y el tiempo
                            last_detections_data = detections_data
                            last_detection_time = datetime.now().timestamp()
                            if self.processing_type == 'plate' and self.filter_rules.active:
                                # Reglas de filtro: cada lectura se publica, se retiene o se descarta.
                                texts_to_send = self._filter_by_rules(detections_data, processed_frame)
                            else:
                                texts_to_send = [text for _, text in detection_messages_for_log]
                            # --- Promediado o envío directo (según config actual) ---
                            for detection_text in texts_to_send:
                                self._dispatch_detection(detection_text, processed_frame)
                        if self.processing_type == 'plate':
                            # Vehículos que dejaron de verse: soltar o descartar lo retenido.
                            self._expire_rule_tracks(processed_frame)
                    except Exception as e:
                        logger.warning(f"Error procesando frame para cámara {self.camera_index+1}: {e}", exc_info=True)
                        # No se limpian las detecciones para evitar parpadeos por errores puntuales

                # --- Lógica de Expiración de Detecciones ---
                if (datetime.now().timestamp() - last_detection_time) > detection_ttl_seconds:
                    last_detections_data.clear()

                # --- Lógica de Dibujo (en cada frame) ---
                # Dibujar directamente sobre processed_frame (que ya es una copia)
                if last_detections_data:
                    if self.processing_type == 'plate':
                        self.draw_plate_detections(processed_frame, last_detections_data)
                    elif self.processing_type == 'vehicle':
                        self.draw_vehicle_detections(processed_frame, last_detections_data)

                # Solo emitir frame a la UI si ha pasado el tiempo suficiente (evita MemoryError por cola llena)
                if self._is_running and is_display_frame:
                    # Contrapresión: si la GUI aún no consumió los frames anteriores,
                    # NO encolar más (así la cola de eventos Qt no crece hasta OOM).
                    with self._pending_lock:
                        can_emit = self._pending_frames < self.MAX_PENDING_FRAMES
                        if can_emit:
                            self._pending_frames += 1
                    if can_emit:
                        # Reducir el frame antes de emitir: la GUI lo muestra a <=640px
                        # de todos modos, así evitamos mandar 1080p (6 MB) por la cola.
                        display_frame = processed_frame
                        fh, fw = processed_frame.shape[:2]
                        if fw > self.DISPLAY_MAX_WIDTH:
                            scale = self.DISPLAY_MAX_WIDTH / fw
                            display_frame = cv2.resize(
                                processed_frame,
                                (self.DISPLAY_MAX_WIDTH, int(fh * scale)),
                                interpolation=cv2.INTER_AREA,
                            )
                        else:
                            # Copia para desacoplar de processed_frame (que se borra abajo)
                            display_frame = processed_frame.copy()
                        self.frame_ready.emit(self.camera_index, display_frame, detection_messages_for_log)
                        last_display_time = current_time
                    # Si can_emit es False, se descarta este frame de display (la GUI
                    # va saturada). Las detecciones ya se publicaron a Redis/promedio
                    # arriba, así que no se pierde ninguna patente.

                # Liberar memoria del frame procesado inmediatamente
                del processed_frame

                # Limpieza de memoria agresiva cada 50 frames
                if frame_counter % 50 == 0:
                    gc.collect()
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()

                # OPTIMIZACIÓN: Aumentar sleep para reducir carga de CPU
                # Con GPU no necesitamos procesar a 67 FPS (15ms)
                # 33ms = ~30 FPS es más que suficiente para visualización
                QThread.msleep(33)
            
            if vs:
                vs.stop()

        self.finished.emit()

    def stop(self):
        self._is_running = False

    def _send_detection_immediately(self, detection_text, frame):
        """Envía una detección individual inmediatamente sin promediar."""
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')

        # Actualizar última detección en VideoStreamReader (para FrameServer)
        if self.vs:
            if self.processing_type == 'plate':
                self.vs.update_detection(detection_text, confidence=0.8)
            elif self.processing_type == 'vehicle':
                # Mapear tipo de vehículo YOLO a códigos Django
                self.vs.update_vehicle_type(detection_text)

        # Emitir señal para logging en UI
        self.average_detection_ready.emit(self.camera_index, ts, detection_text)

        # Publicar a Redis si está disponible
        if self.redis_publisher:
            try:
                detection_data = {
                    'camera_name': camera_name,
                    'tipo_deteccion': self.processing_type,
                    'deteccion': detection_text,
                    'timestamp': ts,
                    'is_average': False
                }
                if should_log_camera(camera_name):
                    logger.info(f"[REDIS PUBLISH] Camera: {camera_name}, Detección: '{detection_text}'")
                self.redis_publisher.redis_client.publish(
                    lpr_sombra.canal('ocr:detections'),
                    json.dumps(detection_data)
                )
            except Exception as e:
                pass

        # Enviar a API si está habilitado (en un hilo separado)
        if self.enable_api_post and self.api_url:
            detection_data = {
                'text': detection_text,
                'frame': frame,
                'camera_name': camera_name
            }
            api_thread = Thread(target=self._send_to_api, args=(detection_data,))
            api_thread.daemon = True
            api_thread.start()

    def _add_to_detection_buffer(self, detection_text, frame):
        """Añade una detección al búfer y lo procesa si está lleno."""
        # (No se guarda el frame completo, para evitar fugas de memoria.)
        # IMPORTANTE: Actualizar registro compartido en CADA detección para que
        # Django siempre tenga la patente más reciente cuando solicite el frame.
        # Antes solo se actualizaba cuando el buffer estaba lleno, causando que
        # la patente llegara como None si Django solicitaba entre detecciones.
        if self.vs and self.processing_type == 'plate':
            self.vs.update_detection(detection_text, confidence=0.7)  # Confianza parcial
        elif self.vs and self.processing_type == 'vehicle':
            self.vs.update_vehicle_type(detection_text)

        # El búfer vence por silencio: si la última lectura fue hace más de
        # averaging_max_gap_seconds, lo guardado era de otro auto y se descarta
        # (ver detection_averager.py). Devuelve la ganadora solo cuando se llena.
        descartadas = self.averager.discarded_stale
        winner = self.averager.add(detection_text)
        if self.averager.discarded_stale != descartadas:
            camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
            if should_log_camera(camera_name):
                logger.info(f"[BUFER] Camera: {camera_name}: se descartaron "
                            f"{self.averager.discarded_stale - descartadas} lecturas viejas (auto anterior)")
        if winner is not None:
            self._process_detection_buffer(winner)

    def _process_detection_buffer(self, most_common_text):
        """Emite y publica la lectura ganadora del búfer (la más repetida)."""
        avg_detection_data = {'camera_name': self.config.get('name', f'Cámara {self.camera_index + 1}')}

        # Actualizar última detección en VideoStreamReader (para FrameServer)
        if self.vs:
            if self.processing_type == 'plate':
                self.vs.update_detection(most_common_text, confidence=0.85)
            elif self.processing_type == 'vehicle':
                # Mapear tipo de vehículo YOLO a códigos Django
                self.vs.update_vehicle_type(most_common_text)

        # Emitir el resultado promediado
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
        self.average_detection_ready.emit(self.camera_index, ts, most_common_text)

        now = datetime.now()
        if (
            self.last_sent_plate == most_common_text and
            (now - self.last_sent_at).total_seconds() < self.send_cooldown_seconds
        ):
            return

        self.last_sent_plate = most_common_text
        self.last_sent_at = now

        if self.redis_publisher and avg_detection_data:
            try:
                detection_data = {
                    'camera_name': avg_detection_data['camera_name'],
                    'tipo_deteccion': self.processing_type,
                    'deteccion': most_common_text,
                    'timestamp': ts,
                    'is_average': True
                }
                if should_log_camera(avg_detection_data['camera_name']):
                    logger.info(f"[REDIS PUBLISH PROMEDIO] Camera: {avg_detection_data['camera_name']}, Detección: '{most_common_text}'")
                self.redis_publisher.redis_client.publish(
                    lpr_sombra.canal('ocr:detections'),
                    json.dumps(detection_data)
                )
            except Exception as e:
                pass

        # Enviar a la API si hay una URL configurada
        # NOTA: API POST requiere frame, que ya no se guarda en buffer para ahorrar memoria
        # Si se necesita habilitar, considerar capturar frame solo cuando sea necesario
        if self.enable_api_post and self.api_url and avg_detection_data:
            self.enable_api_post = False
        elif not self.enable_api_post and not self._logged_api_disabled:
            self._logged_api_disabled = True

    def _send_to_api(self, detection_data):
        """Construye los datos del formulario (multipart/form-data) y los envía al endpoint de la API."""
        if lpr_sombra.api_bloqueada():
            return  # modo sombra: nunca se manda nada por HTTP
        try:
            import requests

            frame = detection_data.get('frame')
            if frame is None:
                return

            success, buffer = cv2.imencode('.jpg', frame)
            if not success:
                return

            # Adaptar al contrato del endpoint Django: license_plate + image + confidence (float)
            confidence_raw = detection_data.get('confidence', 0.0)
            try:
                confidence_val = float(confidence_raw)
            except (TypeError, ValueError):
                confidence_val = 0.0

            license_plate = (detection_data.get('text') or "").strip().upper()
            if not license_plate:
                return

            form_data = {
                "license_plate": license_plate,
                "camera_name": detection_data.get('camera_name', ''),
                "confidence": confidence_val,
            }

            files = {
                'image': ('detection.jpg', buffer.tobytes(), 'image/jpeg')
            }

            response = requests.post(self.api_url, data=form_data, files=files, timeout=10)
            response.raise_for_status()  # Lanza una excepción si el código de estado es 4xx o 5xx
        except Exception as e:
            pass


    def matches_plate_pattern(self, text):
        old_pattern = re.compile(r'^[A-Z]{3}\d{3}$')
        new_pattern = re.compile(r'^[A-Z]{2}\d{3}[A-Z]{2}$')
        return old_pattern.match(text) or new_pattern.match(text)

    def draw_vehicle_detections(self, frame, detections_data):
        for (x1, y1, x2, y2), vehicle_type in detections_data:
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.putText(frame, vehicle_type, (x1, y1 - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)

    def get_plate_detections(self, frame, frame_timestamp):
        """
        Despacha al motor de patente configurado para esta cámara
        (camera_config.json -> cameras[].plate_engine). Ambos motores devuelven
        el mismo formato (detections_data / detection_messages), así que el
        resto del pipeline (buffer de promediado, publicación a Redis, dibujo)
        no necesita saber cuál está activo.
        """
        if self.plate_engine == 'legacy_cv':
            return self.get_plate_detections_legacy_cv(frame, frame_timestamp)
        return self.get_plate_detections_fast_alpr(frame, frame_timestamp)

    def get_plate_detections_fast_alpr(self, frame, frame_timestamp):
        """
        Detección + lectura de patente vía fast-alpr (detector YOLO 'yolo-v9-t-384-
        license-plate-end2end' + OCR especializado 'argentinian-plates-cnn-synth-model').

        Motor por defecto ("fast_alpr"). El detector encuentra la patente
        directamente sobre el frame completo (ya enmascarado por ROI), sin
        necesidad de heurísticas de área/aspect-ratio/textura hechas a mano.
        """
        masked_frame = self.apply_polygon_mask(frame)
        camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')
        detections_data = []
        detection_messages = []
        found_plates = set()

        try:
            results = self.alpr.predict(masked_frame)
        except Exception as e:
            logger.warning(f"[{camera_name}] Error corriendo fast-alpr: {e}")
            return detections_data, detection_messages

        for result in results:
            ocr_result = result.ocr
            if ocr_result is None or not ocr_result.text:
                continue

            raw_clean = ''.join(filter(str.isalnum, ocr_result.text)).upper()
            if not raw_clean:
                continue

            confidence = 0.0
            if ocr_result.confidence is not None:
                try:
                    confidence = (
                        float(np.mean(ocr_result.confidence))
                        if isinstance(ocr_result.confidence, (list, tuple))
                        else float(ocr_result.confidence)
                    )
                except (TypeError, ValueError):
                    confidence = 0.0

            if confidence < self.min_plate_confidence:
                logger.debug(f"[{camera_name}] Descartada por baja confianza: '{raw_clean}' ({confidence:.2f})")
                continue

            bbox = result.detection.bounding_box
            x, y = max(bbox.x1, 0), max(bbox.y1, 0)
            w, h = max(bbox.x2 - bbox.x1, 0), max(bbox.y2 - bbox.y1, 0)

            # El tamaño (y el resto de las condiciones) lo evalúan las reglas de
            # filtro de la cámara, después de la detección (ver PlateRuleFilter).

            # Corrección liviana de confusiones letra/número por posición (heredada de
            # la versión anterior). Con un modelo especializado en patentes esto ya
            # debería hacer falta mucho menos, pero se deja como red de seguridad barata.
            corrected_candidates = self.apply_position_aware_correction(raw_clean)

            logger.debug(f"[{camera_name}] Raw ALPR: {raw_clean} | Corregidos: {corrected_candidates} | Conf: {confidence:.2f}")

            published_exact = False
            for text in corrected_candidates:
                if text and self.matches_plate_pattern(text) and text not in found_plates:
                    found_plates.add(text)
                    published_exact = True
                    ts = frame_timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                    detections_data.append(((x, y, w, h), text))
                    detection_messages.append((ts, text))
                    self._det_confidence[text] = confidence
                    logger.info(f"[{camera_name}] PATENTE DETECTADA (fast-alpr): {text} (confidence: {confidence:.2f})")

            # Fallback: si ningún candidato corregido calzó exacto contra el patrón,
            # publicar igual el texto limpio si el largo es plausible (6-7 chars),
            # para que el fuzzy matching del pedestal lo pueda evaluar.
            if not published_exact and 5 <= len(raw_clean) <= 8 and raw_clean not in found_plates:
                found_plates.add(raw_clean)
                ts = frame_timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                detections_data.append(((x, y, w, h), raw_clean))
                detection_messages.append((ts, raw_clean))
                self._det_confidence[raw_clean] = confidence
                logger.info(f"[{camera_name}] CANDIDATO PARCIAL (fast-alpr): {raw_clean} (confidence: {confidence:.2f})")

        return detections_data, detection_messages

    def is_plate_like_texture(self, roi):
        """Verifica si la ROI tiene características de textura de patente (motor legacy_cv)."""
        if roi.size == 0 or roi.shape[0] < 10 or roi.shape[1] < 20:
            return False
        variance = np.var(roi)
        if variance < 50:  # Muy poco contraste
            return False
        if variance > 35000:  # Demasiado ruido
            return False
        return True

    def _acquire_reader(self):
        """Toma un reader EasyOCR: del pool (bloquea hasta que haya libre) o el propio."""
        if self._reader_pool is not None:
            return self._reader_pool.get()
        return self.plate_reader

    def _release_reader(self, reader):
        """Devuelve el reader al pool (no-op si es el reader propio de la cámara)."""
        if self._reader_pool is not None and reader is not None:
            self._reader_pool.put(reader)

    def get_plate_detections_legacy_cv(self, frame, frame_timestamp):
        """
        Motor "legacy_cv": detección de patente por visión clásica (Canny +
        contornos, filtrados por área/aspect-ratio/rectangularidad/textura) +
        lectura con EasyOCR. Es el pipeline original de LPR-2.0.0, portado acá
        tal cual para poder elegirlo por cámara como alternativa a fast-alpr.
        """
        frame = self.apply_polygon_mask(frame)
        original_h, original_w = frame.shape[:2]
        detections_data = []
        detection_messages = []
        camera_name = self.config.get('name', f'Cámara {self.camera_index + 1}')

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # Mantener resolución media (1280px) para balance rendimiento/calidad
        scale_factor = 1.0
        if original_w > 1280:
            scale_factor = 1280 / original_w
            new_w = 1280
            new_h = int(original_h * scale_factor)
            gray = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_AREA)

        clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
        enhanced = clahe.apply(gray)

        blurred = cv2.GaussianBlur(enhanced, (5, 5), 0)
        edges = cv2.Canny(blurred, 40, 110)

        contours, _ = cv2.findContours(edges, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)

        plate_candidates = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < 1200 or area > (gray.shape[0] * gray.shape[1] * 0.2):
                continue

            epsilon = 0.05 * cv2.arcLength(contour, True)
            approx = cv2.approxPolyDP(contour, epsilon, True)
            if len(approx) != 4:
                continue

            x, y, w, h = cv2.boundingRect(contour)
            aspect_ratio = w / float(h)
            if not (1.0 < aspect_ratio < 8.5):
                continue

            height_ratio = h / float(gray.shape[0])
            if height_ratio > 0.15:
                continue

            if w < 55 or h < 16:
                continue

            plate_candidates.append((area, x, y, w, h))

        plate_candidates.sort(reverse=True, key=lambda c: c[0])
        plate_candidates = plate_candidates[:self.max_plate_candidates]

        found_plates = set()

        for area, x, y, w, h in plate_candidates:
            # Ahorro de CPU: si ningún caso de las reglas puede cumplirse con este
            # tamaño, no vale la pena leerlo con EasyOCR. El ratio (alto de la caja /
            # alto del frame en que se midió) es el mismo sobre 'gray' reescalado.
            if not self.filter_rules.size_could_pass(h / float(gray.shape[0])):
                continue

            margin = 5
            roi = gray[max(0, y - margin):y + h + margin, max(0, x - margin):x + w + margin]
            if roi.size == 0:
                continue
            if not self.is_plate_like_texture(roi):
                continue

            try:
                reader = self._acquire_reader()
                try:
                    results = reader.readtext(
                        roi,
                        allowlist='0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ',
                        paragraph=False,
                        min_size=3
                    )
                finally:
                    self._release_reader(reader)

                for result in results:
                    _, raw_text, confidence = result
                    raw_clean = ''.join(filter(str.isalnum, raw_text)).upper()
                    corrected_candidates = self.apply_position_aware_correction(raw_clean)

                    if 5 <= len(raw_clean) <= 8:
                        logger.debug(f"[{camera_name}] Raw: {raw_text} | Clean: {raw_clean} | Corrected: {corrected_candidates} | Conf: {confidence:.2f}")

                    published_exact = False
                    for text in corrected_candidates:
                        if text and self.matches_plate_pattern(text) and confidence > 0.35:
                            if text not in found_plates:
                                found_plates.add(text)
                                published_exact = True
                                ts = frame_timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                                px, py, pw, ph = x, y, w, h
                                if scale_factor != 1.0:
                                    px = int(x / scale_factor)
                                    py = int(y / scale_factor)
                                    pw = int(w / scale_factor)
                                    ph = int(h / scale_factor)
                                detections_data.append(((px, py, pw, ph), text))
                                detection_messages.append((ts, text))
                                self._det_confidence[text] = float(confidence)
                                logger.info(f"[{camera_name}] PATENTE DETECTADA (legacy_cv): {text} (confidence: {confidence:.2f})")

                    # Fallback: si ningún candidato corregido pasó el patrón exacto pero
                    # el texto limpio tiene largo plausible, publicarlo igual con
                    # confianza reducida para que el fuzzy matching del pedestal lo evalúe.
                    if not published_exact and 5 <= len(raw_clean) <= 8 and confidence > 0.35:
                        fallback = raw_clean
                        if fallback not in found_plates:
                            partial = list(fallback)
                            for i, ch in enumerate(fallback):
                                if ch.isdigit() and ch in self.LETTER_CONFUSIONS and i < 3:
                                    partial[i] = self.LETTER_CONFUSIONS[ch]
                                elif ch.isalpha() and ch in self.NUMBER_CONFUSIONS and i >= 2:
                                    partial[i] = self.NUMBER_CONFUSIONS[ch]
                            fallback = "".join(partial)

                            found_plates.add(fallback)
                            ts = frame_timestamp.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
                            px, py, pw, ph = x, y, w, h
                            if scale_factor != 1.0:
                                px = int(x / scale_factor)
                                py = int(y / scale_factor)
                                pw = int(w / scale_factor)
                                ph = int(h / scale_factor)
                            detections_data.append(((px, py, pw, ph), fallback))
                            detection_messages.append((ts, fallback))
                            self._det_confidence[fallback] = float(confidence)
                            logger.info(f"[{camera_name}] CANDIDATO PARCIAL (legacy_cv): {fallback} (raw={raw_clean}, confidence: {confidence:.2f})")

            except Exception:
                continue

        return detections_data, detection_messages

    def get_polygon_points(self, frame_shape):
        raw_points = self.config.get('roi_points') or []
        if not isinstance(raw_points, list):
            return []

        frame_height, frame_width = frame_shape[:2]
        max_x = max(frame_width - 1, 0)
        max_y = max(frame_height - 1, 0)
        points = []

        for item in raw_points:
            if isinstance(item, dict):
                raw_x = item.get('x')
                raw_y = item.get('y')
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                raw_x, raw_y = item[0], item[1]
            else:
                continue

            try:
                point_x = float(raw_x)
                point_y = float(raw_y)
            except (TypeError, ValueError):
                continue

            point_x = min(max(point_x, 0.0), 1.0)
            point_y = min(max(point_y, 0.0), 1.0)
            points.append(
                (
                    min(max(int(point_x * frame_width), 0), max_x),
                    min(max(int(point_y * frame_height), 0), max_y),
                )
            )

        return points if len(points) >= 3 else []

    def apply_polygon_mask(self, frame):
        points = self.get_polygon_points(frame.shape)
        if len(points) < 3:
            return frame

        mask = np.zeros(frame.shape[:2], dtype=np.uint8)
        polygon = np.array(points, dtype=np.int32)
        cv2.fillPoly(mask, [polygon], 255)
        return cv2.bitwise_and(frame, frame, mask=mask)

    # Modo prueba de las reglas de filtro: textos de sentido y colores (BGR) por resultado.
    DIRECTION_SHORT = {'approaching': 'VIENE', 'leaving': 'SE VA',
                       'undetermined': 'QUIETO', 'pending': '...'}
    RESULT_COLORS = {'publicada': (0, 255, 0), 'retenida': (0, 255, 255),
                     'descartada': (0, 0, 255)}

    def draw_plate_detections(self, frame, detections_data):
        debug = self.filter_rules.active and self.filter_rules.config.get('debug_enabled', False)
        for (x, y, w, h), text in detections_data:
            label = text
            color = (0, 255, 0)
            if debug:
                info = self._rule_debug.get(text)
                if info:
                    label = f"{text}  {info['size']:.1%}"
                    direction = info.get('direction')
                    if direction:
                        label += f" {self.DIRECTION_SHORT.get(direction, direction)}"
                        if isinstance(info.get('change'), float):
                            label += f" {info['change']:+.0%}"
                    color = self.RESULT_COLORS.get(info.get('result'), color)
            cv2.rectangle(frame, (x-2, y-2), (x+w+2, y+h+2), color, 2)
            cv2.rectangle(frame, (x-2, y-25), (x+w+2, y), color, -1)
            cv2.putText(frame, label, (x, y-6),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 2)

class DarkPalette(QPalette):
    def __init__(self):
        super().__init__()
        self.setColor(QPalette.Window, QColor(53, 53, 53))
        self.setColor(QPalette.WindowText, Qt.white)
        self.setColor(QPalette.Base, QColor(25, 25, 25))
        self.setColor(QPalette.AlternateBase, QColor(53, 53, 53))
        self.setColor(QPalette.ToolTipBase, Qt.white)
        self.setColor(QPalette.ToolTipText, Qt.white)
        self.setColor(QPalette.Text, Qt.white)
        self.setColor(QPalette.Button, QColor(53, 53, 53))
        self.setColor(QPalette.ButtonText, Qt.white)
        self.setColor(QPalette.BrightText, Qt.red)
        self.setColor(QPalette.Link, QColor(42, 130, 218))
        self.setColor(QPalette.Highlight, QColor(42, 130, 218))
        self.setColor(QPalette.HighlightedText, Qt.black)

class CustomFrame(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameStyle(QFrame.StyledPanel | QFrame.Raised)
        self.setLineWidth(2)
        self.setMidLineWidth(1)
        self.setStyleSheet("""
            QFrame {
                background-color: #2b2b2b;
                border-radius: 10px;
                border: 1px solid #3a3a3a;
            }
        """)


class PolygonVideoLabel(QLabel):
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.roi_points = []
        self.draft_points = []
        self.is_polygon_editing = False

    def set_roi_points(self, points):
        self.roi_points = self._normalized_points(points)
        if not self.is_polygon_editing:
            self.draft_points = []
        self.update()

    def start_polygon_editing(self):
        self.is_polygon_editing = True
        self.draft_points = list(self.roi_points)
        self.update()

    def save_polygon(self):
        if len(self.draft_points) < 3:
            return False
        self.roi_points = list(self.draft_points)
        self.is_polygon_editing = False
        self.update()
        return True

    def cancel_polygon_editing(self):
        self.is_polygon_editing = False
        self.draft_points = []
        self.update()

    def clear_polygon(self):
        self.roi_points = []
        self.draft_points = []
        self.is_polygon_editing = False
        self.update()

    def pop_polygon_point(self):
        if not self.is_polygon_editing or not self.draft_points:
            return
        self.draft_points.pop()
        self.update()

    def current_points(self):
        return list(self.draft_points if self.is_polygon_editing else self.roi_points)

    def mousePressEvent(self, event):
        if not self.is_polygon_editing:
            return super().mousePressEvent(event)

        if event.button() == Qt.LeftButton:
            normalized_point = self._label_point_to_normalized(event.pos())
            if normalized_point is not None:
                self.draft_points.append(normalized_point)
                self.update()
            event.accept()
            return

        if event.button() == Qt.RightButton:
            self.pop_polygon_point()
            event.accept()
            return

        super().mousePressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        points = self.current_points()
        if not points:
            return

        image_rect = self._image_rect()
        if image_rect.isNull():
            return

        pixel_points = []
        for point_x, point_y in points:
            pixel_points.append(
                QPoint(
                    image_rect.x() + int(point_x * image_rect.width()),
                    image_rect.y() + int(point_y * image_rect.height()),
                )
            )

        painter = QPainter(self)
        pen_color = QColor(255, 184, 77) if self.is_polygon_editing else QColor(34, 197, 94)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(pen_color, 2))

        for point in pixel_points:
            painter.drawEllipse(point, 4, 4)

        if len(pixel_points) >= 2:
            for start, end in zip(pixel_points, pixel_points[1:]):
                painter.drawLine(start, end)
            if len(pixel_points) >= 3:
                painter.drawLine(pixel_points[-1], pixel_points[0])

        painter.end()

    def _label_point_to_normalized(self, point):
        image_rect = self._image_rect()
        if image_rect.isNull() or not image_rect.contains(point):
            return None

        relative_x = (point.x() - image_rect.x()) / max(image_rect.width(), 1)
        relative_y = (point.y() - image_rect.y()) / max(image_rect.height(), 1)
        return (
            min(max(relative_x, 0.0), 1.0),
            min(max(relative_y, 0.0), 1.0),
        )

    def _image_rect(self):
        pixmap = self.pixmap()
        if pixmap is None or pixmap.isNull():
            return QRect()

        x = int((self.width() - pixmap.width()) / 2)
        y = int((self.height() - pixmap.height()) / 2)
        return QRect(x, y, pixmap.width(), pixmap.height())

    @staticmethod
    def _normalized_points(points):
        normalized = []
        if not isinstance(points, list):
            return normalized

        for item in points:
            if isinstance(item, dict):
                raw_x = item.get('x')
                raw_y = item.get('y')
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                raw_x, raw_y = item[0], item[1]
            else:
                continue

            try:
                point_x = float(raw_x)
                point_y = float(raw_y)
            except (TypeError, ValueError):
                continue

            normalized.append(
                (
                    min(max(point_x, 0.0), 1.0),
                    min(max(point_y, 0.0), 1.0),
                )
            )

        return normalized

class VehicleClassificationDialog(QDialog):
    """
    Editor de la localización de vehículos. La categoría final (Auto,
    Camioneta, SUV, Pickup, Moto, Bicicleta) la decide el clasificador
    entrenado (vehicle_classifier/model/) — lo que se configura acá es qué
    clases YOLO se consideran "candidatas a vehículo" (para recortar y
    mandarle el recorte al clasificador), con qué confianza, y opcionalmente
    una reasignación de la categoría que decide el clasificador antes de
    publicarla (ver category_overrides).
    """
    def __init__(self, parent, current_classification):
        super().__init__(parent)
        self.setWindowTitle("Localización de Vehículos (YOLO)")
        # Copia profunda para poder cancelar sin afectar el original.
        src = current_classification or DEFAULT_VEHICLE_CLASSIFICATION
        self.classification = json.loads(json.dumps(src))
        self.class_widgets = []
        self.setup_ui()

    def setup_ui(self):
        self.setStyleSheet("color: white; background-color: #2b2b2b;")
        self.setMinimumWidth(640)
        main_layout = QVBoxLayout(self)

        # --- Parámetros globales ---
        global_group = QFrame()
        global_layout = QFormLayout(global_group)
        self.global_conf_edit = QLineEdit(str(self.classification.get('global_confidence_threshold', 0.2)))
        self.global_conf_edit.setToolTip("Confianza mínima global para que YOLO considere una detección.")
        self.classifier_conf_edit = QLineEdit(str(self.classification.get('classifier_confidence_threshold', 0.5)))
        self.classifier_conf_edit.setToolTip(
            "Confianza mínima del clasificador de categoría. Si el clasificador "
            "no llega a esta confianza, se publica 'Vehiculo' (genérico) en vez "
            "de arriesgar una categoría específica equivocada."
        )
        self.mode_combo = QComboBox()
        self.mode_combo.addItems([
            "Clasificador (recomendado)",
            "Pickup clásico (como LPR-2.0.0)",
            "Mixto (clasificador + colapso a Pickup)",
        ])
        current_mode = self.classification.get('categorization_mode', 'classifier')
        self.mode_combo.setCurrentIndex({
            'classifier': 0, 'legacy_truck': 1, 'mixed_truck': 2,
        }.get(current_mode, 0))
        self.mode_combo.setToolTip(
            "Cómo se categoriza específicamente la clase YOLO 'truck' (el resto de "
            "las clases -car/bus/motorcycle/bicycle- siempre usa el clasificador):\n\n"
            "- Clasificador: 'truck' pasa por el clasificador entrenado igual que las\n"
            "  demás clases, entre las 6 categorías.\n"
            "- Pickup clásico: 'truck' es siempre \"Pickup\" directo, sin clasificador\n"
            "  (comportamiento original de LPR-2.0.0).\n"
            "- Mixto: 'truck' pasa por el clasificador; si da Auto queda Auto, si da\n"
            "  SUV/Camioneta/Pickup se colapsa a Pickup."
        )
        global_layout.addRow("Confianza mínima YOLO:", self.global_conf_edit)
        global_layout.addRow("Confianza mínima clasificador:", self.classifier_conf_edit)
        global_layout.addRow("Modo de categorización:", self.mode_combo)
        main_layout.addWidget(global_group)

        # --- Reasignación de categorías (opcional) ---
        overrides_label = QLabel("Reasignar categorías al publicar (opcional)")
        overrides_label.setStyleSheet("font-weight: bold; margin-top: 6px;")
        main_layout.addWidget(overrides_label)

        overrides_help = QLabel(
            "Por si un parking no tiene tarifa diferenciada para alguna categoría: "
            "lo que el clasificador detecte a la izquierda se publica como la "
            "categoría elegida a la derecha. Ej.: SUV → Camioneta. Dejar cada una "
            "apuntando a sí misma para no reasignar nada."
        )
        overrides_help.setWordWrap(True)
        overrides_help.setStyleSheet("color: #b0b0b0; font-size: 11px;")
        main_layout.addWidget(overrides_help)

        overrides_group = QFrame()
        overrides_layout = QFormLayout(overrides_group)
        current_overrides = self.classification.get('category_overrides', {}) or {}
        self.override_combos = {}
        for category in VEHICLE_TAXONOMY:
            combo = QComboBox()
            combo.addItems(VEHICLE_TAXONOMY)
            target = current_overrides.get(category, category)
            if target not in VEHICLE_TAXONOMY:
                target = category
            combo.setCurrentText(target)
            overrides_layout.addRow(f"{category}  →", combo)
            self.override_combos[category] = combo
        main_layout.addWidget(overrides_group)

        help_label = QLabel(
            "Estas clases YOLO son las que se recortan y se mandan al clasificador "
            "de categoría entrenado. La categoría final (Auto/Camioneta/SUV/"
            "Pickup/Moto/Bicicleta) la decide ese modelo (salvo 'truck' en modo "
            "Pickup clásico o Mixto, ver arriba)."
        )
        help_label.setWordWrap(True)
        help_label.setStyleSheet("color: #b0b0b0; font-size: 11px;")
        main_layout.addWidget(help_label)

        # --- Lista de clases ---
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        self.classes_layout = QVBoxLayout(scroll_content)
        scroll.setWidget(scroll_content)
        main_layout.addWidget(scroll)

        self.rebuild_classes()

        add_class_button = QPushButton("➕ Añadir Clase")
        add_class_button.clicked.connect(self.add_class_row)
        main_layout.addWidget(add_class_button)

        buttons_layout = QHBoxLayout()
        save_button = QPushButton("Guardar")
        cancel_button = QPushButton("Cancelar")
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addStretch()
        buttons_layout.addWidget(save_button)
        buttons_layout.addWidget(cancel_button)
        main_layout.addLayout(buttons_layout)

    def rebuild_classes(self):
        for group in self.class_widgets:
            group['frame'].deleteLater()
        self.class_widgets.clear()
        for class_cfg in self.classification.get('classes', []):
            self.add_class_widgets(class_cfg)

    def add_class_widgets(self, class_cfg):
        frame = QFrame()
        frame.setStyleSheet("QFrame { background-color: #232323; border-radius: 6px; }")
        frame_layout = QVBoxLayout(frame)

        # Fila única: clase YOLO, umbral, quitar. La categoría final ya no se
        # define acá (la decide el clasificador entrenado).
        top_row = QHBoxLayout()
        yolo_combo = QComboBox()
        yolo_combo.setEditable(True)
        yolo_combo.addItems(KNOWN_YOLO_VEHICLE_CLASSES)
        yolo_combo.setCurrentText(class_cfg.get('yolo_class', ''))
        yolo_combo.setToolTip("Nombre de la clase que devuelve YOLO (car, truck, bus, motorcycle, bicycle).")
        conf_edit = QLineEdit(str(class_cfg.get('confidence_threshold', 0.4)))
        conf_edit.setFixedWidth(60)
        conf_edit.setToolTip("Umbral de confianza específico para esta clase.")
        remove_button = QPushButton("➖")
        remove_button.setFixedWidth(40)

        top_row.addWidget(QLabel("YOLO:"))
        top_row.addWidget(yolo_combo)
        top_row.addWidget(QLabel("Conf:"))
        top_row.addWidget(conf_edit)
        top_row.addStretch()
        top_row.addWidget(remove_button)
        frame_layout.addLayout(top_row)

        group = {'frame': frame, 'yolo': yolo_combo, 'conf': conf_edit}
        remove_button.clicked.connect(lambda: self.remove_class_row(group))

        self.classes_layout.addWidget(frame)
        self.class_widgets.append(group)

    def add_class_row(self):
        self.add_class_widgets({'yolo_class': '', 'confidence_threshold': 0.4})

    def remove_class_row(self, group):
        if group in self.class_widgets:
            self.class_widgets.remove(group)
            group['frame'].deleteLater()

    def _parse_float(self, text, default):
        try:
            return float(text)
        except (TypeError, ValueError):
            return default

    def accept(self):
        valid_classes = [g for g in self.class_widgets if g['yolo'].currentText().strip()]
        if not valid_classes:
            QMessageBox.warning(self, "Configuración inválida",
                                "Defina al menos una clase YOLO a localizar.")
            return
        super().accept()

    def get_classification(self):
        classes = []
        for g in self.class_widgets:
            yolo_class = g['yolo'].currentText().strip()
            if not yolo_class:
                continue
            classes.append({
                'yolo_class': yolo_class,
                'confidence_threshold': self._parse_float(g['conf'].text(), self.classification.get('global_confidence_threshold', 0.2)),
            })
        mode_by_index = {0: 'classifier', 1: 'legacy_truck', 2: 'mixed_truck'}
        category_overrides = {
            category: combo.currentText() for category, combo in self.override_combos.items()
        }
        return {
            'global_confidence_threshold': self._parse_float(self.global_conf_edit.text(), 0.2),
            'classifier_confidence_threshold': self._parse_float(self.classifier_conf_edit.text(), 0.5),
            'categorization_mode': mode_by_index.get(self.mode_combo.currentIndex(), 'classifier'),
            'classes': classes,
            'category_overrides': category_overrides,
        }


class FilterRulesDialog(QDialog):
    """
    Editor de las reglas de filtro de UNA cámara (ver FILTER_CONDITION_TYPES).
    Casos unidos por "O"; dentro de cada caso, condiciones unidas por "Y".
    """

    def __init__(self, parent, current_rules, camera_name=''):
        super().__init__(parent)
        title = "Filtros de patente"
        if camera_name:
            title += f" — {camera_name}"
        self.setWindowTitle(title)
        self.setMinimumWidth(640)
        self.setMinimumHeight(480)
        self.setStyleSheet("color: white; background-color: #2b2b2b;")

        # Normalizar con el mismo motor que usa la cámara.
        normalized = PlateRuleFilter(current_rules).config
        self.cases = json.loads(json.dumps(normalized['cases']))
        self.tracking = dict(normalized['direction'])
        self.case_widgets = []

        layout = QVBoxLayout(self)
        help_label = QLabel(
            "La patente se publica si cumple AL MENOS UNO de los casos (O). "
            "Un caso se cumple si se cumplen TODAS sus condiciones (Y). "
            "Sin casos, se publica todo (filtro desactivado).\n\n"
            "Tamaño = alto de la patente / alto del video: más grande = más cerca. "
            "Activá 'Modo prueba' para ver en el video y en la pestaña Debug el "
            "tamaño, el sentido y el resultado de cada lectura antes de decidir valores."
        )
        help_label.setWordWrap(True)
        help_label.setStyleSheet("color: #b0b0b0; font-size: 11px;")
        layout.addWidget(help_label)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        self.cases_layout = QVBoxLayout(content)
        self.cases_layout.setAlignment(Qt.AlignTop)
        scroll.setWidget(content)
        layout.addWidget(scroll)

        add_case_button = QPushButton("➕ Agregar caso (O)")
        add_case_button.clicked.connect(self.add_case)
        layout.addWidget(add_case_button)

        tracking_frame = QFrame()
        tracking_frame.setObjectName("trackingFrame")
        # Selector por nombre: con "QFrame {...}" el borde se aplicaría también a
        # los QLabel de adentro (QLabel hereda de QFrame).
        tracking_frame.setStyleSheet("#trackingFrame { border: 1px solid #555; }")
        tracking_layout = QFormLayout(tracking_frame)
        tracking_layout.addRow(QLabel("Seguimiento del sentido (solo se usa si algún caso tiene 'Sentido'):"))
        self.min_obs_edit = QLineEdit(str(self.tracking['min_observations']))
        self.min_obs_edit.setToolTip("Lecturas del mismo vehículo para decidir el sentido (mínimo 2).")
        tracking_layout.addRow("Lecturas para decidir:", self.min_obs_edit)
        self.min_change_edit = QLineEdit(str(self.tracking['min_change_ratio']))
        self.min_change_edit.setToolTip("Cambio de tamaño para considerar que se mueve (0.10 = 10%).")
        tracking_layout.addRow("Cambio mínimo de tamaño:", self.min_change_edit)
        self.timeout_edit = QLineEdit(str(self.tracking['track_timeout_seconds']))
        self.timeout_edit.setToolTip("Segundos sin ver al vehículo para darlo por terminado.")
        tracking_layout.addRow("Fin de seguimiento (s):", self.timeout_edit)
        layout.addWidget(tracking_frame)

        self.debug_check = QCheckBox("🧪 Modo prueba: mostrar tamaño, sentido y resultado de cada lectura (video + pestaña Debug)")
        self.debug_check.setChecked(bool(normalized.get('debug_enabled', False)))
        layout.addWidget(self.debug_check)

        buttons_layout = QHBoxLayout()
        save_button = QPushButton("Guardar")
        cancel_button = QPushButton("Cancelar")
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addStretch()
        buttons_layout.addWidget(save_button)
        buttons_layout.addWidget(cancel_button)
        layout.addLayout(buttons_layout)

        self.rebuild()

    # ---------- modelo <-> widgets ----------
    def _sync_from_widgets(self):
        for case, case_w in zip(self.cases, self.case_widgets):
            for cond, w in zip(case['conditions'], case_w):
                spec = FILTER_CONDITION_TYPES[cond['type']]
                if 'ops' in spec:
                    cond['op'] = w['op'].currentText()
                    cond['value'] = w['value'].text().strip().replace(',', '.')
                else:
                    cond['value'] = w['value'].currentData()

    def rebuild(self):
        while self.cases_layout.count():
            item = self.cases_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.case_widgets = []
        if not self.cases:
            empty = QLabel("Sin casos: la cámara publica todas las patentes (filtro desactivado).")
            empty.setStyleSheet("color: #b0b0b0;")
            self.cases_layout.addWidget(empty)
        for ci, case in enumerate(self.cases):
            if ci > 0:
                o_label = QLabel("— O —")
                o_label.setAlignment(Qt.AlignCenter)
                o_label.setStyleSheet("color: #ffcc66; font-weight: bold;")
                self.cases_layout.addWidget(o_label)
            frame = QFrame()
            frame.setObjectName("caseFrame")
            frame.setStyleSheet("#caseFrame { border: 1px solid #666; border-radius: 4px; }")
            frame_layout = QVBoxLayout(frame)
            header = QHBoxLayout()
            title = QLabel(f"Caso {ci + 1}")
            title.setStyleSheet("font-weight: bold;")
            remove_case = QPushButton("✖ Quitar caso")
            remove_case.clicked.connect(lambda _, ci=ci: self.remove_case(ci))
            header.addWidget(title)
            header.addStretch()
            header.addWidget(remove_case)
            frame_layout.addLayout(header)
            cond_widgets = []
            for di, cond in enumerate(case['conditions']):
                row = QHBoxLayout()
                joiner = QLabel("Y" if di > 0 else "Si")
                joiner.setFixedWidth(24)
                type_combo = QComboBox()
                type_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
                for key, spec in FILTER_CONDITION_TYPES.items():
                    type_combo.addItem(spec['label'], key)
                type_combo.setCurrentIndex(type_combo.findData(cond['type']))
                type_combo.currentIndexChanged.connect(
                    lambda _, ci=ci, di=di, combo=type_combo: self.change_type(ci, di, combo.currentData()))
                spec = FILTER_CONDITION_TYPES[cond['type']]
                w = {'type': type_combo}
                row.addWidget(joiner)
                row.addWidget(type_combo)
                if 'ops' in spec:
                    op_combo = QComboBox()
                    op_combo.addItems(spec['ops'])
                    op_combo.setCurrentText(cond.get('op', spec['ops'][0]))
                    value_edit = QLineEdit(str(cond.get('value', spec['default'])))
                    value_edit.setFixedWidth(80)
                    if spec.get('help'):
                        value_edit.setToolTip(spec['help'])
                    row.addWidget(op_combo)
                    row.addWidget(value_edit)
                    w.update(op=op_combo, value=value_edit)
                else:
                    eq = QLabel("=")
                    value_combo = QComboBox()
                    value_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
                    for key, label in spec['choices']:
                        value_combo.addItem(label, key)
                    value_combo.setCurrentIndex(max(0, value_combo.findData(cond.get('value', spec['default']))))
                    row.addWidget(eq)
                    row.addWidget(value_combo)
                    w.update(value=value_combo)
                row.addStretch()
                remove_cond = QPushButton("✖")
                remove_cond.setFixedWidth(32)
                remove_cond.setToolTip("Quitar condición")
                remove_cond.clicked.connect(lambda _, ci=ci, di=di: self.remove_condition(ci, di))
                row.addWidget(remove_cond)
                frame_layout.addLayout(row)
                cond_widgets.append(w)
            add_cond = QPushButton("➕ Agregar condición (Y)")
            add_cond.clicked.connect(lambda _, ci=ci: self.add_condition(ci))
            frame_layout.addWidget(add_cond)
            self.cases_layout.addWidget(frame)
            self.case_widgets.append(cond_widgets)

    @staticmethod
    def _new_condition(ctype='size'):
        spec = FILTER_CONDITION_TYPES[ctype]
        cond = {'type': ctype, 'value': spec['default']}
        if 'ops' in spec:
            cond['op'] = spec['ops'][0]
        return cond

    def add_case(self):
        self._sync_from_widgets()
        self.cases.append({'conditions': [self._new_condition()]})
        self.rebuild()

    def remove_case(self, ci):
        self._sync_from_widgets()
        del self.cases[ci]
        self.rebuild()

    def add_condition(self, ci):
        self._sync_from_widgets()
        self.cases[ci]['conditions'].append(self._new_condition())
        self.rebuild()

    def remove_condition(self, ci, di):
        self._sync_from_widgets()
        del self.cases[ci]['conditions'][di]
        if not self.cases[ci]['conditions']:
            del self.cases[ci]
        self.rebuild()

    def change_type(self, ci, di, ctype):
        self._sync_from_widgets()
        if self.cases[ci]['conditions'][di]['type'] != ctype:
            self.cases[ci]['conditions'][di] = self._new_condition(ctype)
            self.rebuild()

    # ---------- resultado ----------
    def accept(self):
        self._sync_from_widgets()
        for ci, case in enumerate(self.cases):
            for cond in case['conditions']:
                if 'ops' in FILTER_CONDITION_TYPES[cond['type']]:
                    try:
                        cond['value'] = float(cond['value'])
                    except (TypeError, ValueError):
                        QMessageBox.warning(self, "Valor inválido",
                                            f"Caso {ci + 1}: '{cond['value']}' no es un número válido "
                                            f"para '{FILTER_CONDITION_TYPES[cond['type']]['label']}'.")
                        return
        for edit, cast, name in ((self.min_obs_edit, int, 'Lecturas para decidir'),
                                 (self.min_change_edit, float, 'Cambio mínimo de tamaño'),
                                 (self.timeout_edit, float, 'Fin de seguimiento')):
            try:
                cast(edit.text().strip().replace(',', '.'))
            except ValueError:
                QMessageBox.warning(self, "Valor inválido", f"'{name}' debe ser un número.")
                return
        super().accept()

    def get_values(self):
        self._sync_from_widgets()
        return PlateRuleFilter({
            'cases': self.cases,
            'direction': {
                'min_observations': self.min_obs_edit.text().strip(),
                'min_change_ratio': self.min_change_edit.text().strip().replace(',', '.'),
                'track_timeout_seconds': self.timeout_edit.text().strip().replace(',', '.'),
            },
            'debug_enabled': self.debug_check.isChecked(),
        }).config


def filter_rules_button_text(rules):
    n = len((rules or {}).get('cases') or [])
    return f"🧩 Filtros ({n} caso{'s' if n != 1 else ''})" if n else "🧩 Filtros"


class SettingsDialog(QDialog):
    def __init__(self, parent, current_configs, gpu_available, current_api_url, current_log_clear_interval, current_vehicle_classification=None):
        super().__init__(parent)
        self.setWindowTitle("Configuración de Cámaras")
        self.configs = [dict(c) for c in current_configs]
        self.gpu_available = gpu_available
        self.current_api_url = current_api_url
        self.current_log_clear_interval = current_log_clear_interval
        # Categorización de vehículos (se edita en un sub-diálogo)
        src_vc = current_vehicle_classification or DEFAULT_VEHICLE_CLASSIFICATION
        self.vehicle_classification = json.loads(json.dumps(src_vc))
        self.setup_ui()

    def setup_ui(self):
        self.setStyleSheet("color: white; background-color: #2b2b2b;")
        self.setMinimumWidth(600)
        main_layout = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        self.form_layout = QVBoxLayout(scroll_content)
        scroll.setWidget(scroll_content)

        # --- Campo para la URL de la API ---
        api_group = QFrame()
        api_layout = QFormLayout(api_group)
        self.api_url_edit = QLineEdit(self.current_api_url)
        api_layout.addRow("URL del Endpoint de la API:", self.api_url_edit)
        self.log_clear_interval_edit = QLineEdit(str(self.current_log_clear_interval))
        self.log_clear_interval_edit.setToolTip("Intervalo en minutos para borrar los logs y liberar memoria.\nUsar 0 para deshabilitar.")
        api_layout.addRow("Limpiar logs cada (minutos):", self.log_clear_interval_edit)
        # Botón para editar la categorización de vehículos (nombres/tamaños/umbrales)
        self.vehicle_class_button = QPushButton("🚗 Categorización de vehículos…")
        self.vehicle_class_button.setToolTip("Configurar nombres de categorías, umbrales y tamaños (aspect ratio).")
        self.vehicle_class_button.clicked.connect(self.open_vehicle_classification)
        api_layout.addRow("Vehículos:", self.vehicle_class_button)
        main_layout.addWidget(api_group)
        main_layout.addWidget(scroll)
        self.camera_widgets = []
        self.rebuild_form()
        add_button = QPushButton("➕ Añadir Cámara")
        add_button.clicked.connect(self.add_camera_row)
        main_layout.addWidget(add_button)
        buttons_layout = QHBoxLayout()
        save_button = QPushButton("Guardar")
        cancel_button = QPushButton("Cancelar")
        save_button.clicked.connect(self.accept)
        cancel_button.clicked.connect(self.reject)
        buttons_layout.addStretch()
        buttons_layout.addWidget(save_button)
        buttons_layout.addWidget(cancel_button)
        main_layout.addLayout(buttons_layout)

    def rebuild_form(self):
        for widget_group in self.camera_widgets:
            widget_group['row_widget'].deleteLater()
        self.camera_widgets.clear()
        for i, config in enumerate(self.configs):
            self.add_camera_widgets(i, config)

    def add_camera_widgets(self, index, config):
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(0,0,0,0)
        name_edit = QLineEdit(config.get('name', f'Cámara {index + 1}'))
        url_edit = QLineEdit(config.get('url', ''))
        type_combo = QComboBox()
        type_combo.addItems(['Detección de Patente', 'Clasificación de Vehículo'])
        type_combo.setCurrentText('Detección de Patente' if config.get('processing_type') == 'plate' else 'Clasificación de Vehículo')
        # Combo de rol (editable: permite keys propias además de las de sistema).
        role_combo = QComboBox()
        role_combo.setEditable(True)
        role_combo.addItems([key for key, _ in OCR_CAMERA_ROLES])
        role_combo.setCurrentText(config.get('role', '') or '')
        role_combo.setToolTip(
            "Rol en el flujo del parking (key alineada con Django). Se publica en el\n"
            "heartbeat para autodescubrir rol→cámara. Opciones de sistema:\n"
            + "\n".join(f"  {key or '(vacío)'} — {label}" for key, label in OCR_CAMERA_ROLES)
        )
        enabled_check = QCheckBox("Activa")
        enabled_check.setChecked(config.get('enabled', True))
        enabled_check.setToolTip("Si está desmarcada, la cámara no se inicia (sin borrarla).")
        averaging_check = QCheckBox("Promediar")
        averaging_check.setChecked(config.get('averaging_enabled', True))
        averaging_check.setToolTip("Si está activado, se envían solo los promedios.\nSi no, se envía cada detección.")
        device_combo = QComboBox()
        device_combo.addItems(['CPU', 'GPU'])
        engine_combo = QComboBox()
        engine_combo.addItems(['Fast-ALPR (nuevo)', 'Clásico OpenCV+EasyOCR (viejo)'])
        engine_combo.setCurrentText(
            'Clásico OpenCV+EasyOCR (viejo)' if config.get('plate_engine') == 'legacy_cv' else 'Fast-ALPR (nuevo)'
        )
        engine_combo.setToolTip(
            "Motor de lectura de patente para esta cámara. Solo tiene efecto si el\n"
            "tipo es 'Detección de Patente'. 'Clásico' es el pipeline original de\n"
            "LPR-2.0.0 (Canny+contornos+EasyOCR); necesita el paquete 'easyocr' instalado."
        )
        frame_skip_edit = QLineEdit(str(config.get('frame_skip', 5)))
        frame_skip_edit.setFixedWidth(50)
        group_edit = QLineEdit(str(config.get('detection_group', '') or ''))
        group_edit.setFixedWidth(80)
        group_edit.setToolTip("Grupo/carril opcional. Cámaras con el mismo grupo comparten\ndetecciones (patente+vehículo). Vacío = comparten todo el dispositivo.")
        if not self.gpu_available:
            device_combo.model().item(1).setEnabled(False)
            device_combo.setToolTip("GPU no disponible o no se pudo inicializar.")
        device_combo.setCurrentText(config.get('device', 'gpu').upper())
        filter_rules_cfg = migrate_camera_filters(config).get('filter_rules') or json.loads(json.dumps(DEFAULT_FILTER_RULES))
        filters_button = QPushButton(filter_rules_button_text(filter_rules_cfg))
        filters_button.setToolTip(
            "Reglas de filtro de patentes de esta cámara: tamaño (distancia), sentido,\n"
            "confianza del OCR y patente completa, combinadas con Y / O.\n"
            "Solo tienen efecto en 'Detección de Patente'.")
        filters_button.clicked.connect(lambda _, i=index: self.open_filter_rules_editor(i))
        remove_button = QPushButton("➖")
        remove_button.setFixedWidth(40)
        remove_button.clicked.connect(lambda _, i=index: self.remove_camera_row(i))
        row_layout.addWidget(QLabel(f"{index+1}."))
        row_layout.addWidget(enabled_check)
        row_layout.addWidget(name_edit)
        row_layout.addWidget(url_edit)
        row_layout.addWidget(type_combo)
        row_layout.addWidget(QLabel("Motor:"))
        row_layout.addWidget(engine_combo)
        row_layout.addWidget(filters_button)
        row_layout.addWidget(QLabel("Rol:"))
        row_layout.addWidget(role_combo)
        row_layout.addWidget(device_combo)
        row_layout.addWidget(averaging_check)
        row_layout.addWidget(QLabel("Skip:"))
        row_layout.addWidget(frame_skip_edit)
        row_layout.addWidget(QLabel("Grupo:"))
        row_layout.addWidget(group_edit)
        row_layout.addWidget(remove_button)
        self.form_layout.addWidget(row_widget)
        self.camera_widgets.append({
            'row_widget': row_widget, 'frame_skip': frame_skip_edit,
            'name': name_edit, 'url': url_edit, 'type': type_combo, 'engine': engine_combo,
            'device': device_combo, 'averaging': averaging_check,
            'enabled': enabled_check, 'group': group_edit, 'role': role_combo,
            'roi_points': [dict(point) for point in config.get('roi_points', [])] if isinstance(config.get('roi_points'), list) else [],
            'filter_rules': filter_rules_cfg,
            'filters_button': filters_button,
        })

    def open_filter_rules_editor(self, index):
        widget_group = self.camera_widgets[index]
        camera_name = widget_group['name'].text() or f"Cámara {index + 1}"
        dialog = FilterRulesDialog(self, widget_group['filter_rules'], camera_name=camera_name)
        if dialog.exec_() == QDialog.Accepted:
            widget_group['filter_rules'] = dialog.get_values()
            widget_group['filters_button'].setText(filter_rules_button_text(widget_group['filter_rules']))

    def add_camera_row(self):
        self.configs.append({'name': f'Nueva Cámara {len(self.configs) + 1}', 'url': '', 'processing_type': 'plate', 'device': 'gpu', 'frame_skip': 5, 'averaging_enabled': True, 'enabled': True})
        self.rebuild_form()

    def remove_camera_row(self, index):
        if 0 <= index < len(self.configs):
            del self.configs[index]
            self.rebuild_form()

    def get_configs(self):
        new_configs = []
        for w in self.camera_widgets:
            config = {
                'name': w['name'].text(),
                'url': w['url'].text(),
                'processing_type': 'plate' if w['type'].currentText() == 'Detección de Patente' else 'vehicle',
                'plate_engine': 'legacy_cv' if w['engine'].currentText() == 'Clásico OpenCV+EasyOCR (viejo)' else 'fast_alpr',
                'device': w['device'].currentText().lower(),
                'frame_skip': w['frame_skip'].text(),
                'averaging_enabled': w['averaging'].isChecked(),
                'enabled': w['enabled'].isChecked()
            }
            group = w['group'].text().strip()
            if group:
                config['detection_group'] = group
            role = w['role'].currentText().strip()
            if role:
                config['role'] = role
            if w.get('roi_points'):
                config['roi_points'] = [dict(point) for point in w['roi_points']]
            if w.get('filter_rules'):
                config['filter_rules'] = json.loads(json.dumps(w['filter_rules']))
            new_configs.append(config)
        return new_configs

    def accept(self):
        """Sobrescribe el método accept para validar los datos antes de cerrar."""
        try:
            interval = int(self.log_clear_interval_edit.text())
            if interval < 0:
                QMessageBox.warning(self, "Valor Inválido", "El intervalo de limpieza de logs no puede ser negativo.")
                return
        except ValueError:
            QMessageBox.warning(self, "Valor Inválido", "El intervalo de limpieza de logs debe ser un número entero.")
            return
    
        for i, w in enumerate(self.camera_widgets):
            frame_skip_text = w['frame_skip'].text()
            try:
                frame_skip_value = int(frame_skip_text)
                if frame_skip_value < 1:
                    QMessageBox.warning(self, "Valor Inválido", f"El valor de 'Skip' para la cámara {i+1} debe ser 1 o mayor.")
                    return # No cerrar el diálogo
            except ValueError:
                QMessageBox.warning(self, "Valor Inválido", f"El valor de 'Skip' para la cámara {i+1} debe ser un número entero.")
                return # No cerrar el diálogo

        super().accept() # Si todo es válido, proceder a cerrar

    def open_vehicle_classification(self):
        dialog = VehicleClassificationDialog(self, self.vehicle_classification)
        if dialog.exec_() == QDialog.Accepted:
            self.vehicle_classification = dialog.get_classification()

    def get_vehicle_classification(self):
        return self.vehicle_classification

    def get_api_url(self):
        return self.api_url_edit.text()

    def get_log_clear_interval(self):
        try:
            return int(self.log_clear_interval_edit.text())
        except ValueError:
            return 0 # Default to disabled if invalid

class PlateDetectorApp(QMainWindow):
    # Señal para registrar mensajes de depuración desde cualquier hilo
    log_debug_signal = pyqtSignal(str)

    # Límite máximo de líneas en cada log para evitar consumo excesivo de memoria
    MAX_LOG_LINES = 500

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Sistema de Control de Parking - LPR v2.2.0"
                            + (" — MODO SOMBRA (no publica a ningún sistema real)" if lpr_sombra.ACTIVO else ""))
        self.global_log_text = QTextEdit()
        self.global_log_text.setReadOnly(True)
        self.global_log_text.setFont(QFont("Consolas", 10))
        self.debug_log_text = QTextEdit()
        self.debug_log_text.setReadOnly(True)
        self.debug_log_text.setFont(QFont("Consolas", 10))
        self.log_message_debug("Inicializando aplicación...")
        self.gpu_available = False
        try:
            if torch.cuda.is_available() and torch.cuda.device_count() > 0:
                _ = torch.cuda.is_available() 
                self.log_message_debug("CUDA detectado. La opción GPU estará disponible.")
                self.gpu_available = True
            else:
                self.log_message_debug("CUDA no disponible. La opción GPU no estará habilitada.")
        except Exception as e:
            self.log_message_debug(f"Error al verificar la disponibilidad de CUDA: {e}. La opción GPU no estará disponible.")
        
        self.default_camera_configs = [
            {"name": "Entrada", "url": "rtsp://...", "processing_type": "plate", "device": "gpu", "frame_skip": 5, "averaging_enabled": True},
            {"name": "Clasificación", "url": "rtsp://...", "processing_type": "vehicle", "device": "gpu", "frame_skip": 3, "averaging_enabled": True},
            {"name": "Salida", "url": "rtsp://...", "processing_type": "plate", "device": "gpu", "frame_skip": 5, "averaging_enabled": True}
        ]
        self.camera_configs = []
        self.device_id = "ocr_default"  # ID por defecto, se carga desde config
        self.is_running = False
        self.threads = []
        self.workers = []
        self.stopping_threads_count = 0
        self._stopping_all = False        # True solo durante un stop_all()
        self._stopping_threads = set()    # hilos que cuenta ese stop_all()
        self._restart_after_stop = False  # reinicio total pedido desde Ajustes
        self._retiring = []               # (thread, worker) de cámaras reiniciándose, hasta que terminen
        self.video_tabs_list = []
        self.log_widgets_list = []
        self.full_view_labels = []
        self.api_endpoint_url = "" # Nuevo atributo para la URL de la API
        self.frame_server = None  # Servidor de frames para Django
        self.log_clear_interval_minutes = 60
        # Config de categorización de vehículos (nombres/umbrales/tamaños).
        # Externalizable vía camera_config.json -> "vehicle_classification".
        self.vehicle_classification = json.loads(json.dumps(DEFAULT_VEHICLE_CLASSIFICATION))
        # Config de reconocimiento de patente (spike modelo secundario).
        self.plate_recognition = json.loads(json.dumps(DEFAULT_PLATE_RECOGNITION))
        # Config de rendimiento (reader compartido, tope de ROIs, hilos).
        self.performance = json.loads(json.dumps(DEFAULT_PERFORMANCE))
        # Filtro de logs de consola (se persiste para round-trip).
        self.console_log = {'only_frame_requests': True, 'cameras': []}
        self._load_config()  # Cargar config primero para obtener device_id
        self.redis_publisher = OCRRedisPublisher(device_id=self.device_id, redis_db=1, redis_password='CAMBIAR_CLAVE')
        # Modo sombra: corta el arranque si Redis no es el de esta máquina.
        lpr_sombra.verificar_cliente_redis(self.redis_publisher.redis_client)
        self.log_message_debug(f"OCRRedisPublisher inicializado para device_id: {self.device_id}")
        self.log_debug_signal.connect(self.log_message_debug)
        
        # Temporizador para limpieza de memoria global (cada 10 segundos)
        self.memory_cleanup_timer = QTimer(self)
        self.memory_cleanup_timer.timeout.connect(self._force_memory_cleanup)
        self.memory_cleanup_timer.start(10000)
        
        self.setup_ui()
        self._setup_log_clear_timer()
        self.start_all()

    def setup_ui(self):
        self.setStyleSheet("""
            QMainWindow { background-color: #1e1e1e; }
            QLabel { color: #ffffff; }
            QPushButton {
                background-color: #0d47a1; color: white;
                border: none; padding: 8px 16px;
                border-radius: 4px; font-weight: bold;
            }
            QPushButton:hover { background-color: #1565c0; }
            QPushButton:pressed { background-color: #0a3d91; }
            QPushButton:disabled { background-color: #555555; }
            QTextEdit {
                background-color: #232323; color: #f0f0f0;
                border: 1px solid #444444;
                border-radius: 6px; padding: 6px;
                font-family: 'Consolas', monospace;
            }
            QTabWidget::pane { border: 1px solid #444444; background: #232323; }
            QTabBar::tab {
                background: #232323; color: #f0f0f0;
                padding: 8px 18px; border: 1px solid #444444;
            }
            QTabBar::tab:selected { background: #1565c0; }
            QTabBar::tab:hover { background-color: #1976d2; }
        """)
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        main_splitter = QSplitter(Qt.Horizontal)
        main_layout = QHBoxLayout(main_widget)
        main_layout.addWidget(main_splitter)
        main_layout.setContentsMargins(0, 0, 0, 0)
        video_container = QWidget()
        video_layout = QVBoxLayout(video_container)
        video_layout.setContentsMargins(5, 5, 5, 5)
        control_layout = QHBoxLayout()
        self.start_button = QPushButton("▶ Iniciar")
        self.stop_button = QPushButton("⏹ Detener")
        self.settings_button = QPushButton("⚙ Ajustes")
        self.stop_button.setEnabled(False)
        self.start_button.clicked.connect(self.start_all)
        self.stop_button.clicked.connect(self.stop_all)
        self.settings_button.clicked.connect(self.open_settings)
        self.roi_edit_button = QPushButton("ROI Polígono")
        self.roi_undo_button = QPushButton("Deshacer Punto")
        self.roi_save_button = QPushButton("Guardar ROI")
        self.roi_clear_button = QPushButton("Limpiar ROI")
        self.roi_edit_button.clicked.connect(self.start_polygon_roi_editing)
        self.roi_undo_button.clicked.connect(self.pop_polygon_roi_point)
        self.roi_save_button.clicked.connect(self.save_polygon_roi)
        self.roi_clear_button.clicked.connect(self.clear_polygon_roi)
        self.display_toggle_checkbox = QCheckBox("Habilitar visualización de video")
        self.display_toggle_checkbox.setChecked(True)
        self.display_toggle_checkbox.setStyleSheet("color: white;")
        control_layout.addWidget(self.start_button)
        control_layout.addWidget(self.stop_button)
        control_layout.addWidget(self.settings_button)
        control_layout.addWidget(self.roi_edit_button)
        control_layout.addWidget(self.roi_undo_button)
        control_layout.addWidget(self.roi_save_button)
        control_layout.addWidget(self.roi_clear_button)
        control_layout.addWidget(self.display_toggle_checkbox)
        video_layout.addLayout(control_layout)
        self.video_tabs = QTabWidget()
        self.video_tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        full_view_container = QWidget()
        full_view_layout = QVBoxLayout(full_view_container)
        full_view_layout.setContentsMargins(5, 5, 5, 5)
        full_view_layout.setSpacing(5)
        full_view_controls_layout = QHBoxLayout()
        self.full_view_show_video_check = QCheckBox("Mostrar Video")
        self.full_view_show_video_check.setChecked(True)
        self.full_view_show_video_check.setStyleSheet("color: white;")
        self.full_view_show_video_check.stateChanged.connect(self._on_full_view_visibility_changed)
        self.full_view_bw_mode_check = QCheckBox("Blanco y Negro")
        self.full_view_bw_mode_check.setStyleSheet("color: white;")
        full_view_controls_layout.addWidget(self.full_view_show_video_check)
        full_view_controls_layout.addWidget(self.full_view_bw_mode_check)
        full_view_controls_layout.addStretch()
        full_view_layout.addLayout(full_view_controls_layout)
        self.full_view_tab = QWidget()
        flow = FlowLayout(self.full_view_tab, margin=5, spacing=5) 
        self.full_view_tab.setLayout(flow)
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setWidget(self.full_view_tab)
        full_view_layout.addWidget(scroll_area)
        self.video_tabs.addTab(full_view_container, "👁 Vista Completa")
        video_layout.addWidget(self.video_tabs)
        main_splitter.addWidget(video_container)
        log_container = QWidget()
        log_layout = QVBoxLayout(log_container)
        log_layout.setContentsMargins(5, 5, 5, 5)
        self.log_tabs = QTabWidget()
        self.log_tabs.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.individual_log_tabs = QTabWidget()
        self.log_tabs.addTab(self.individual_log_tabs, "Particular")
        self.log_tabs.addTab(self.global_log_text, "Global")
        self.log_tabs.addTab(self.debug_log_text, "Debug")

        log_layout.addWidget(self.log_tabs)
        main_splitter.addWidget(log_container)
        main_splitter.setSizes([800, 400])

        self.status_bar = QStatusBar()
        self.status_bar.setStyleSheet("QStatusBar { background-color: #1a1a1a; color: #ffffff; }")
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Sistema listo")
        self.setMinimumSize(800, 600)
        self.rebuild_dynamic_ui()

    def _clear_logs(self):
        """Limpia todos los widgets de log para liberar memoria, manteniendo las últimas 10 líneas."""
        msg = "Limpiando logs automáticamente para liberar memoria."

        def keep_last_10(text_edit):
            """Mantiene solo las últimas 10 líneas de un QTextEdit"""
            cursor = text_edit.textCursor()
            doc = text_edit.document()
            lines = doc.blockCount()
            if lines > 10:
                cursor.movePosition(cursor.Start)
                for _ in range(lines - 10):
                    cursor.movePosition(cursor.EndOfBlock, cursor.KeepAnchor)
                    cursor.movePosition(cursor.NextBlock, cursor.KeepAnchor)
                cursor.removeSelectedText()

        # Mantener últimas 10 líneas en lugar de borrar todo
        keep_last_10(self.global_log_text)
        keep_last_10(self.debug_log_text)
        for log_widget in self.log_widgets_list:
            keep_last_10(log_widget)

        # Loguear el mensaje de limpieza
        self.log_message_global(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}")
        self.log_message_debug(msg)

    def _setup_log_clear_timer(self):
        """Configura o reinicia el temporizador para limpiar los logs."""
        if hasattr(self, 'log_clear_timer') and self.log_clear_timer.isActive():
            self.log_clear_timer.stop()
        
        if not hasattr(self, 'log_clear_timer'):
            self.log_clear_timer = QTimer(self)
            self.log_clear_timer.timeout.connect(self._clear_logs)

        try:
            interval_minutes = int(self.log_clear_interval_minutes)
        except (ValueError, TypeError):
            self.log_message_debug(f"Valor inválido para intervalo de limpieza: '{self.log_clear_interval_minutes}'. Usando 60 min.")
            interval_minutes = 60
        
        self.log_clear_interval_minutes = interval_minutes
        interval_ms = interval_minutes * 60 * 1000

        if interval_ms > 0:
            self.log_clear_timer.start(interval_ms)
            self.log_message_debug(f"Temporizador de limpieza de logs configurado para cada {interval_minutes} minutos.")
        else:
            self.log_message_debug("Limpieza automática de logs deshabilitada (intervalo <= 0).")


    def _apply_performance_limits(self):
        """Aplica límites de hilos (torch/OpenCV) para evitar sobre-suscripción de CPU."""
        try:
            n = int(self.performance.get('torch_num_threads', 0) or 0)
            if n > 0:
                torch.set_num_threads(n)
                self.log_message_debug(f"torch.set_num_threads({n})")
        except Exception as e:
            self.log_message_debug(f"No se pudo fijar torch threads: {e}")
        try:
            n = int(self.performance.get('opencv_num_threads', 0) or 0)
            if n > 0:
                cv2.setNumThreads(n)
                self.log_message_debug(f"cv2.setNumThreads({n})")
        except Exception as e:
            self.log_message_debug(f"No se pudo fijar OpenCV threads: {e}")

    def _load_config(self):
        try:
            if os.path.exists(CONFIG_FILE):
                with open(CONFIG_FILE, 'r') as f:
                    config = json.load(f)
                    if 'cameras' in config and isinstance(config['cameras'], list):
                        # Filtros viejos (tamaño / sentido) -> reglas de filtro (v2.2.0).
                        self.camera_configs = [migrate_camera_filters(c) for c in config['cameras']]
                        # Cargar también la URL de la API
                        self.api_endpoint_url = config.get('api_endpoint_url', '')
                        # Cargar el device_id (identificador único del dispositivo)
                        self.device_id = config.get('device_id', 'ocr_default')
                        self.log_clear_interval_minutes = config.get('log_clear_interval_minutes', 60)
                        # Categorización de vehículos: usar la del archivo o defaults.
                        loaded_vc = config.get('vehicle_classification')
                        if isinstance(loaded_vc, dict) and loaded_vc.get('classes'):
                            self.vehicle_classification = loaded_vc
                        # Reconocimiento de patente (spike modelo secundario).
                        loaded_pr = config.get('plate_recognition')
                        if isinstance(loaded_pr, dict):
                            self.plate_recognition = {**DEFAULT_PLATE_RECOGNITION, **loaded_pr}
                        # Rendimiento (reader compartido, tope de ROIs, hilos).
                        loaded_perf = config.get('performance')
                        if isinstance(loaded_perf, dict):
                            self.performance = {**DEFAULT_PERFORMANCE, **loaded_perf}
                        self._apply_performance_limits()
                        # Filtro de logs de consola configurable (sin nombres hardcodeados).
                        console_log = config.get('console_log')
                        if isinstance(console_log, dict):
                            self.console_log = {
                                'only_frame_requests': console_log.get('only_frame_requests', True),
                                'cameras': console_log.get('cameras', []) or []
                            }
                        configure_console_logging(
                            only_frame_requests=self.console_log['only_frame_requests'],
                            cameras_to_log=self.console_log['cameras']
                        )
                        self.log_message_debug(f"Configuración cargada desde {CONFIG_FILE}")
                        self.log_message_debug(f"Device ID: {self.device_id}")
                        return
            self.log_message_debug(f"No se encontró {CONFIG_FILE} o formato inválido. Usando configuración por defecto.")
        except (json.JSONDecodeError, IOError) as e:
            self.log_message_debug(f"Error al cargar {CONFIG_FILE}: {e}. Usando configuración por defecto.")
        self.camera_configs = list(self.default_camera_configs)

    def _save_config(self):
        try:
            with open(CONFIG_FILE, 'w') as f:
                config_to_save = {
                    'device_id': self.device_id,
                    'cameras': self.camera_configs,
                    'api_endpoint_url': self.api_endpoint_url,
                    'log_clear_interval_minutes': self.log_clear_interval_minutes,
                    'vehicle_classification': self.vehicle_classification,
                    'plate_recognition': self.plate_recognition,
                    'performance': self.performance,
                    'console_log': self.console_log
                }
                json.dump(config_to_save, f, indent=4)
            self.log_message_debug(f"Configuración guardada en {CONFIG_FILE}")
        except IOError as e:
            self.log_message_debug(f"Error al guardar en {CONFIG_FILE}: {e}")

    # Campos de cámara cuyo cambio obliga a reiniciar ESA cámara (modelo o
    # conexión de video nuevos). El resto se aplica en caliente (CameraWorker.HOT_FIELDS).
    RESTART_FIELDS = ('name', 'url', 'processing_type', 'plate_engine', 'device',
                      'detection_group', 'enabled')

    @staticmethod
    def _norm(value):
        return '' if value is None else str(value).strip()

    def open_settings(self):
        """
        Ajustes con el sistema corriendo (v2.2.0). Al guardar, cada cambio se
        aplica de la forma menos invasiva:
          - En caliente, sin cortar nada: Skip, Promediar, filtros de
            patente, rol, URL de la API, limpieza de logs.
          - Reiniciando SOLO la cámara afectada (unos segundos sin leer esa
            cámara; las demás siguen): nombre, URL, tipo, motor, CPU/GPU,
            grupo, activa/inactiva. Cambios de categorización de vehículos
            reinician solo las cámaras de vehículo.
          - Reinicio de todas las cámaras: solo si se agregan o quitan cámaras.
        """
        gpu_available = self.gpu_available
        dialog = SettingsDialog(self, self.camera_configs, gpu_available, self.api_endpoint_url, self.log_clear_interval_minutes, self.vehicle_classification)
        if dialog.exec_() != QDialog.Accepted:
            return

        old_configs = [dict(c) for c in self.camera_configs]
        old_vehicle_classification = json.dumps(self.vehicle_classification, sort_keys=True)
        new_configs = dialog.get_configs()

        if self.is_running and len(new_configs) != len(old_configs):
            answer = QMessageBox.question(
                self, "Reiniciar cámaras",
                "Agregar o quitar cámaras necesita reiniciar TODAS las cámaras "
                "(unos segundos sin lectura).\n\n¿Guardar y reiniciar ahora?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return

        self.camera_configs = new_configs
        self.api_endpoint_url = dialog.get_api_url()
        self.log_clear_interval_minutes = dialog.get_log_clear_interval()
        self.vehicle_classification = dialog.get_vehicle_classification()
        self._save_config()
        self._setup_log_clear_timer()  # Reiniciar el timer con el nuevo valor

        if not self.is_running:
            self.rebuild_dynamic_ui()
            self.log_message_global("Configuración guardada. Se aplica al iniciar el sistema.")
            return

        if len(new_configs) != len(old_configs):
            self.log_message_global("Configuración guardada. Reiniciando todas las cámaras (cambió la cantidad de cámaras)...")
            self._restart_after_stop = True
            self.stop_all()
            return

        vehicle_changed = json.dumps(self.vehicle_classification, sort_keys=True) != old_vehicle_classification
        hot, restarted, stopped = self._apply_settings_live(old_configs, new_configs, vehicle_changed)

        partes = []
        if hot:
            partes.append("aplicado en caliente en " + ", ".join(hot))
        if restarted:
            partes.append("reiniciadas (solo ellas): " + ", ".join(restarted))
        if stopped:
            partes.append("desactivadas: " + ", ".join(stopped))
        resumen = "; ".join(partes) if partes else "sin cambios en las cámaras"
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.log_message_global(f"[{ts}] Configuración guardada sin detener el sistema: {resumen}.")
        self.status_bar.showMessage(f"Ajustes aplicados: {resumen}")

    def _apply_settings_live(self, old_configs, new_configs, vehicle_changed):
        """Aplica los cambios cámara por cámara. Devuelve (hot, reiniciadas, detenidas)."""
        hot, restarted, stopped = [], [], []
        for i, (old, new) in enumerate(zip(old_configs, new_configs)):
            name = new.get('name', f'Cámara {i + 1}')
            worker = self.workers[i] if i < len(self.workers) else None
            enabled = new.get('enabled', True)
            needs_restart = any(self._norm(old.get(f)) != self._norm(new.get(f)) for f in self.RESTART_FIELDS
                                if f != 'enabled')
            if vehicle_changed and new.get('processing_type') == 'vehicle':
                needs_restart = True

            self._refresh_camera_tab(i, new)

            if not enabled:
                if worker is not None:
                    self._stop_camera(i)
                    stopped.append(name)
                continue
            if worker is None:
                self._start_camera(i)  # recién activada (o había fallado al cargar)
                restarted.append(name)
                continue
            if needs_restart:
                self._stop_camera(i, restart=True)
                restarted.append(name)
                continue
            worker.apply_hot_config(new, api_url=self.api_endpoint_url)
            if any(json.dumps(old.get(f), sort_keys=True) != json.dumps(new.get(f), sort_keys=True)
                   for f in CameraWorker.HOT_FIELDS):
                hot.append(name)
        return hot, restarted, stopped

    def _refresh_camera_tab(self, i, config):
        """Actualiza nombre e ícono de las pestañas de la cámara i sin reconstruir la UI."""
        if i >= len(self.video_tabs_list):
            return
        name = config.get('name', f'Cámara {i+1}')
        icon = '📷'
        if config.get('processing_type') == 'plate': icon = '📥'
        elif config.get('processing_type') == 'vehicle': icon = '🚗'
        tab = self.video_tabs_list[i]
        tab.title = name
        self.video_tabs.setTabText(i, f"{icon} {name}")
        if i < self.individual_log_tabs.count():
            self.individual_log_tabs.setTabText(i, name)
        roi = config.get('roi_points', [])
        tab.camera_label.set_roi_points(roi if isinstance(roi, list) else [])

    def rebuild_dynamic_ui(self):
        while self.video_tabs.count() > 1:
            self.video_tabs.removeTab(0)
        self.individual_log_tabs.clear()
        flow_layout = self.full_view_tab.layout()
        while flow_layout.count():
            child = flow_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self.video_tabs_list.clear()
        self.log_widgets_list.clear()
        self.full_view_labels.clear()
        for i, config in enumerate(self.camera_configs):
            name = config.get('name', f'Cámara {i+1}')
            icon = '📷'
            if config.get('processing_type') == 'plate': icon = '📥'
            elif config.get('processing_type') == 'vehicle': icon = '🚗'
            video_tab = self.create_video_tab(name, config.get('roi_points', []))
            self.video_tabs.insertTab(i, video_tab, f"{icon} {name}")
            self.video_tabs_list.append(video_tab)
            log_widget = QTextEdit()
            log_widget.setReadOnly(True)
            log_widget.setFont(QFont("Consolas", 10))
            self.individual_log_tabs.addTab(log_widget, name)
            self.log_widgets_list.append(log_widget)
            full_label = QLabel(name)
            full_label.setAlignment(Qt.AlignCenter)
            full_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            full_label.setMinimumSize(QSize(320, 240))
            flow_layout.addWidget(full_label)
            self.full_view_labels.append(full_label)

    def create_video_tab(self, title, roi_points=None, min_size=QSize(160, 120)):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        camera_frame = CustomFrame()
        camera_layout = QVBoxLayout(camera_frame)
        camera_layout.setContentsMargins(5, 5, 5, 5)
        camera_label = PolygonVideoLabel(f"Cámara {title} detenida")
        camera_label.setAlignment(Qt.AlignCenter)
        camera_label.setMinimumSize(min_size)
        camera_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        camera_label.set_roi_points(roi_points if isinstance(roi_points, list) else [])
        camera_layout.addWidget(camera_label)
        layout.addWidget(camera_frame)
        controls_layout = QHBoxLayout()
        show_video_check = QCheckBox("Mostrar Video")
        show_video_check.setChecked(True)
        show_video_check.setStyleSheet("color: white;")
        bw_mode_check = QCheckBox("Blanco y Negro")
        bw_mode_check.setStyleSheet("color: white;")
        controls_layout.addWidget(show_video_check)
        controls_layout.addWidget(bw_mode_check)
        controls_layout.addStretch()
        layout.addLayout(controls_layout)
        tab.camera_label = camera_label
        tab.title = title
        tab.show_video_check = show_video_check
        tab.bw_mode_check = bw_mode_check
        return tab

    def _current_camera_index_for_roi(self):
        current_widget = self.video_tabs.currentWidget()
        for index, tab in enumerate(self.video_tabs_list):
            if tab is current_widget:
                if self.camera_configs[index].get('processing_type') not in ('plate', 'vehicle'):
                    QMessageBox.information(self, "ROI poligonal", "La edición poligonal solo aplica a cámaras de patente o vehículo.")
                    return None
                return index

        QMessageBox.information(self, "ROI poligonal", "Seleccione una pestaña individual de una cámara.")
        return None

    def _roi_payload_from_points(self, points):
        return [
            {
                'x': round(point_x, 6),
                'y': round(point_y, 6),
            }
            for point_x, point_y in points
        ]

    def _persist_camera_roi(self, camera_index, points):
        payload = self._roi_payload_from_points(points)
        if payload:
            self.camera_configs[camera_index]['roi_points'] = payload
        else:
            self.camera_configs[camera_index].pop('roi_points', None)

        if camera_index < len(self.workers) and self.workers[camera_index] is not None:
            if payload:
                self.workers[camera_index].config['roi_points'] = [dict(point) for point in payload]
            else:
                self.workers[camera_index].config.pop('roi_points', None)

        self._save_config()

    def start_polygon_roi_editing(self):
        camera_index = self._current_camera_index_for_roi()
        if camera_index is None:
            return

        label = self.video_tabs_list[camera_index].camera_label
        label.start_polygon_editing()
        self.status_bar.showMessage("ROI poligonal activo: click izquierdo agrega vértices, click derecho deshace.")

    def pop_polygon_roi_point(self):
        camera_index = self._current_camera_index_for_roi()
        if camera_index is None:
            return

        label = self.video_tabs_list[camera_index].camera_label
        label.pop_polygon_point()
        self.status_bar.showMessage(f"Vértices cargados: {len(label.draft_points)}")

    def save_polygon_roi(self):
        camera_index = self._current_camera_index_for_roi()
        if camera_index is None:
            return

        label = self.video_tabs_list[camera_index].camera_label
        if len(label.draft_points) < 3:
            QMessageBox.warning(self, "ROI poligonal", "Necesita al menos 3 vértices para guardar el polígono.")
            return

        if not label.save_polygon():
            QMessageBox.warning(self, "ROI poligonal", "No se pudo guardar el polígono.")
            return

        self._persist_camera_roi(camera_index, label.roi_points)
        camera_name = self.camera_configs[camera_index].get('name', f'Cámara {camera_index + 1}')
        self.log_message_debug(f"ROI poligonal guardado para {camera_name}: {self.camera_configs[camera_index].get('roi_points')}")
        self.status_bar.showMessage(f"ROI poligonal guardado para {camera_name}")

    def clear_polygon_roi(self):
        camera_index = self._current_camera_index_for_roi()
        if camera_index is None:
            return

        label = self.video_tabs_list[camera_index].camera_label
        label.clear_polygon()
        self._persist_camera_roi(camera_index, [])
        camera_name = self.camera_configs[camera_index].get('name', f'Cámara {camera_index + 1}')
        self.log_message_debug(f"ROI poligonal limpiado para {camera_name}")
        self.status_bar.showMessage(f"ROI poligonal limpiado para {camera_name}")

    def start_all(self):
        if self.is_running:
            return
        self.is_running = True
        self._stopping_all = False
        self._stopping_threads = set()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        # Ajustes queda habilitado: los cambios se aplican en caliente (v2.2.0).
        self.status_bar.showMessage("Iniciando cámaras...")
        self.redis_publisher.start()

        # Inicializar y arrancar FrameServer VACÍO (las cámaras se registrarán dinámicamente)
        try:
            self.frame_server = OCRFrameServer(self.redis_publisher.redis_client, {})
            self.frame_server.start()
            self.log_message_debug("FrameServer iniciado - esperando conexión de cámaras...")
        except Exception as e:
            self.log_message_debug(f"Error al iniciar FrameServer: {e}")
            self.frame_server = None

        # workers/threads quedan ALINEADOS por índice con camera_configs:
        # las cámaras deshabilitadas ocupan su lugar con None para no romper el
        # mapeo camera_index -> video_tabs_list / ROI.
        self.threads = [None] * len(self.camera_configs)
        self.workers = [None] * len(self.camera_configs)
        for i in range(len(self.camera_configs)):
            self._start_camera(i)
        self.status_bar.showMessage("Sistema en funcionamiento.")
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        self.log_message_global(f"[{ts}] Sistema iniciado.")

    def _start_camera(self, i):
        """
        Arranca el worker de UNA cámara en su lugar (índice i). workers/threads
        quedan ALINEADOS por índice con camera_configs: las cámaras
        deshabilitadas ocupan su lugar con None para no romper el mapeo
        camera_index -> video_tabs_list / ROI.
        """
        if not self.is_running or self._stopping_all or i >= len(self.camera_configs):
            return
        while len(self.workers) <= i:
            self.workers.append(None)
            self.threads.append(None)
        if self.workers[i] is not None:
            return  # ya arrancó (ej. dos guardados seguidos mientras se reiniciaba)
        config = self.camera_configs[i]
        if not config.get('enabled', True):
            self.log_message_debug(f"Cámara {i+1} deshabilitada (enabled=False). No se inicia.")
            return
        thread = QThread()
        device = config.get('device', 'cpu')
        averaging_enabled = config.get('averaging_enabled', True)
        # El worker recibe su propia copia de la config: los cambios en caliente
        # le llegan por apply_hot_config, no por mutación compartida.
        worker = CameraWorker(i, dict(config), device, self.api_endpoint_url, self.redis_publisher, self.frame_server, averaging_enabled, self.vehicle_classification, self.plate_recognition, self.performance)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._on_thread_finished)
        worker.frame_ready.connect(self.update_frame_slot)
        worker.connection_error.connect(self.handle_error_slot)
        worker.average_detection_ready.connect(self.process_average_detection_log) # Conectar la nueva señal
        worker.log_debug.connect(self.log_debug_signal)
        self.threads[i] = thread
        self.workers[i] = worker
        thread.start()
        self.log_message_debug(f"Iniciando worker para cámara {i+1} en hilo {thread.currentThreadId()}.")

    def _stop_camera(self, i, restart=False):
        """
        Detiene SOLO la cámara i (las demás siguen leyendo). Si restart=True,
        cuando su hilo termina se vuelve a arrancar con la config actual.
        """
        worker = self.workers[i] if i < len(self.workers) else None
        thread = self.threads[i] if i < len(self.threads) else None
        if worker is None:
            if restart:
                self._start_camera(i)
            return
        old_name = worker.config.get('name', f'Cámara {i + 1}')
        # Sacarlo del arreglo YA: sus últimos frames no deben tocar al worker nuevo.
        self.workers[i] = None
        self.threads[i] = None
        # Pero mantener vivas las referencias Python hasta que el hilo termine:
        # si el QThread/worker se recolectan mientras corren, Qt aborta el proceso.
        retiring = (thread, worker)
        self._retiring.append(retiring)
        if self.frame_server:
            self.frame_server.unregister_camera(old_name)
        if self.redis_publisher:
            self.redis_publisher.update_camera_status(old_name, connected=False)
        if thread is not None:
            thread.finished.connect(lambda r=retiring: self._retiring.remove(r) if r in self._retiring else None)
            if restart:
                thread.finished.connect(lambda i=i: self._start_camera(i))
        worker.stop()
        self.log_message_debug(f"Cámara {i+1} ('{old_name}') detenida{' para reiniciar' if restart else ''}.")

    @pyqtSlot()
    def _on_thread_finished(self):
        # Solo cuenta los hilos de una detención TOTAL (stop_all). Los hilos que
        # terminan por un reinicio individual de cámara (Ajustes en caliente) no
        # deben descontar nada.
        if not self.is_running or not self._stopping_all:
            return
        sender = self.sender()
        if sender is not None and self._stopping_threads and sender not in self._stopping_threads:
            return
        self._stopping_threads.discard(sender)
        self.stopping_threads_count -= 1
        self.log_message_debug(f"Un hilo ha terminado. Restantes por detener: {self.stopping_threads_count}")
        if self.stopping_threads_count <= 0:
            self.log_message_debug("Todos los hilos han terminado. Finalizando el procedimiento de detención.")
            self.is_running = False
            self.threads.clear()
            self.workers.clear()
            self.start_button.setEnabled(True)
            self.stop_button.setEnabled(False)
            self.settings_button.setEnabled(True)
            if self.video_tabs_list: # Solo si hay pestañas que actualizar
                for i, tab in enumerate(self.video_tabs_list):
                    tab.camera_label.clear()
                    tab.camera_label.setText(f"Cámara {tab.title} detenida")
                    if self.full_view_show_video_check.isChecked() and i < len(self.full_view_labels):
                        self.full_view_labels[i].clear()
                        self.full_view_labels[i].setText(tab.title)
            self.status_bar.showMessage("Sistema detenido.")
            ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            self.log_message_global(f"[{ts}] Sistema detenido.")
            self._after_full_stop()

    def _after_full_stop(self):
        self._stopping_all = False
        self._stopping_threads = set()
        if self._restart_after_stop:
            # Reinicio total pedido desde Ajustes (se agregaron/quitaron cámaras).
            self._restart_after_stop = False
            self.rebuild_dynamic_ui()
            QTimer.singleShot(0, self.start_all)

    def stop_all(self):
        if not self.is_running or not self.workers:
            return
        self.stop_button.setEnabled(False)
        self.status_bar.showMessage("Deteniendo cámaras...")
        self._stopping_all = True
        # Solo cuentan los workers activos (las cámaras deshabilitadas son None).
        self._stopping_threads = {t for t, w in zip(self.threads, self.workers) if w is not None and t is not None}
        self.stopping_threads_count = sum(1 for w in self.workers if w is not None)
        self.log_message_debug(f"Solicitando detención para {self.stopping_threads_count} workers.")

        # Sin workers activos (todas deshabilitadas): finalizar sin esperar hilos.
        if self.stopping_threads_count == 0:
            self.is_running = False
            self.threads.clear()
            self.workers.clear()
            self.start_button.setEnabled(True)
            self.settings_button.setEnabled(True)
            if self.redis_publisher:
                self.redis_publisher.stop()
            if self.frame_server:
                self.frame_server.stop()
            self.status_bar.showMessage("Sistema detenido.")
            self._after_full_stop()
            return

        # Detener el publisher de Redis y actualizar estado de cámaras
        if self.redis_publisher:
            # Primero marcar todas las cámaras como desconectadas
            for config in self.camera_configs:
                camera_name = config.get('name', 'Cámara')
                self.redis_publisher.update_camera_status(camera_name, connected=False, role=config.get('role', ''))

            # Detener el heartbeat automático
            self.redis_publisher.stop()
            self.log_message_debug("Redis Publisher detenido.")

            # Detener FrameServer
            if self.frame_server:
                self.frame_server.stop()
                self.log_message_debug("FrameServer detenido.")

        for worker in self.workers:
            if worker is not None:
                worker.stop()

    def _force_memory_cleanup(self):
        """Fuerza la recolección de basura y limpia caché de CUDA si está disponible."""
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    def _on_full_view_visibility_changed(self, state):
        is_visible = (state == Qt.Checked)
        if not is_visible:
            for label in self.full_view_labels:
                label.clear()
                label.setText("Visualización desactivada")
        else:
            if not self.is_running:
                for i, label in enumerate(self.full_view_labels):
                    if i < len(self.camera_configs):
                        name = self.camera_configs[i].get('name', f'Cámara {i+1}')
                        label.setText(name)
                    else:
                        label.clear()

    @pyqtSlot(int, np.ndarray, list)
    def update_frame_slot(self, camera_index, frame, detections):
        # Libera el hueco de contrapresión: este frame ya salió de la cola de Qt.
        # Se hace al principio para que el worker pueda encolar el siguiente cuanto antes.
        if 0 <= camera_index < len(self.workers):
            worker = self.workers[camera_index]
            if worker is not None:
                worker.notify_frame_consumed()
        if not self.display_toggle_checkbox.isChecked():
            self.process_detections_log(camera_index, detections)
            return
        if camera_index < len(self.video_tabs_list):
            tab = self.video_tabs_list[camera_index]
            if tab.show_video_check.isChecked():
                tab.camera_label.setStyleSheet("")
                bw_mode = tab.bw_mode_check.isChecked()
                self.display_frame(tab.camera_label, frame, bw_mode=bw_mode)
            else:
                tab.camera_label.clear()
                tab.camera_label.setText("Visualización desactivada")
            if self.full_view_show_video_check.isChecked():
                label_full = self.full_view_labels[camera_index]
                label_full.setStyleSheet("")
                bw_mode_full = self.full_view_bw_mode_check.isChecked()
                self.display_frame(label_full, frame, bw_mode=bw_mode_full)
        self.process_detections_log(camera_index, detections)

    def process_detections_log(self, camera_index, detections):
        if detections and camera_index < len(self.camera_configs):
            config = self.camera_configs[camera_index]
            name = config.get('name', f'Cámara {camera_index+1}')
            if config['processing_type'] == 'plate':
                for ts, plate in detections:
                    msg = f"[{ts}] ({name}) Patente detectada: {plate}"
                    self.log_message_individual(msg, camera_index)
                    self.log_message_global(msg)
            elif config['processing_type'] == 'vehicle':
                for ts, vehicle in detections:
                    msg = f"[{ts}] ({name}) Vehículo detectado: {vehicle}"
                    self.log_message_individual(msg, camera_index)
                    self.log_message_global(msg)

    @pyqtSlot(int, str, str)
    def process_average_detection_log(self, camera_index, ts, average_text):
        """Procesa y registra la detección 'promediada'."""
        if camera_index < len(self.camera_configs):
            config = self.camera_configs[camera_index]
            name = config.get('name', f'Cámara {camera_index+1}')
            
            if config['processing_type'] == 'plate':
                msg = f"[{ts}] ({name}) PROMEDIO Patente: {average_text}"
            elif config['processing_type'] == 'vehicle':
                msg = f"[{ts}] ({name}) PROMEDIO Vehículo: {average_text}"
            
            self.log_message_individual(msg, camera_index)
            self.log_message_global(msg)

    @pyqtSlot(int, str)
    def handle_error_slot(self, camera_index, error_message):
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        full_message = f"[{ts}] {error_message}"
        self.log_message_global(full_message)
        self.log_message_individual(full_message, camera_index)
        self.log_message_debug(full_message)
        if camera_index < len(self.video_tabs_list):
            label_ind = self.video_tabs_list[camera_index].camera_label
            label_ind.clear()
            label_ind.setText("Error de conexión")
            label_ind.setStyleSheet("color: red; font-weight: bold;")
            if self.full_view_show_video_check.isChecked():
                label_full = self.full_view_labels[camera_index]
                label_full.clear()
                label_full.setText("Error de conexión")
                label_full.setStyleSheet("color: red; font-weight: bold;")

    def display_frame(self, label, frame, bw_mode=False):
        try:
            if frame is None or frame.size == 0:
                return

            # OPTIMIZACIÓN: Reducir resolución antes de procesar para UI
            # Escalar frame a máximo 640px de ancho para display
            h, w = frame.shape[:2]
            if w > 640:
                scale = 640 / w
                new_w = 640
                new_h = int(h * scale)
                frame = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)

            display_target_frame = frame
            if bw_mode:
                gray_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                output_frame = cv2.cvtColor(gray_frame, cv2.COLOR_GRAY2BGR)
                mask = cv2.inRange(frame, np.array([0, 254, 0]), np.array([0, 255, 0]))
                output_frame[mask != 0] = frame[mask != 0]
                display_target_frame = output_frame
                del gray_frame, mask

            rgb_frame = cv2.cvtColor(display_target_frame, cv2.COLOR_BGR2RGB)
            h, w, ch = rgb_frame.shape
            bytes_per_line = ch * w

            # OPTIMIZACIÓN: Usar FastTransformation en lugar de SmoothTransformation
            # FastTransformation es más rápido y suficiente para visualización
            qt_image = QImage(rgb_frame.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
            scaled_pixmap = QPixmap.fromImage(qt_image).scaled(
                label.size(), Qt.KeepAspectRatio, Qt.FastTransformation
            )
            label.setPixmap(scaled_pixmap)

            # Liberar memoria temporal inmediatamente
            del rgb_frame, qt_image, scaled_pixmap
            if bw_mode:
                del output_frame

        except Exception as e:
            self.log_message_debug(f"Error displaying frame: {e}")

    def _trim_log_widget(self, text_edit):
        """
        Limita el número de líneas en un QTextEdit para evitar consumo excesivo de memoria.
        Elimina las líneas más antiguas cuando se excede MAX_LOG_LINES.
        """
        doc = text_edit.document()
        line_count = doc.blockCount()

        if line_count > self.MAX_LOG_LINES:
            # Calcular cuántas líneas eliminar (eliminar 20% extra para no hacer esto en cada append)
            lines_to_remove = line_count - int(self.MAX_LOG_LINES * 0.8)

            # Usar QTextCursor para eliminar las primeras líneas
            cursor = text_edit.textCursor()
            cursor.movePosition(cursor.Start)

            for _ in range(lines_to_remove):
                cursor.movePosition(cursor.EndOfBlock, cursor.KeepAnchor)
                cursor.movePosition(cursor.NextBlock, cursor.KeepAnchor)

            cursor.removeSelectedText()

    def log_message_global(self, message):
        self.global_log_text.append(message)
        self._trim_log_widget(self.global_log_text)
        self.global_log_text.ensureCursorVisible()

    def log_message_individual(self, message, camera_index):
        if camera_index < len(self.log_widgets_list):
            log_widget = self.log_widgets_list[camera_index]
            log_widget.append(message)
            self._trim_log_widget(log_widget)
            log_widget.ensureCursorVisible()

    def log_message_debug(self, message):
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_entry = f"[{ts}] DEBUG: {message}"
        self.debug_log_text.append(log_entry)
        self._trim_log_widget(self.debug_log_text)
        self.debug_log_text.ensureCursorVisible()

    def closeEvent(self, event):
        self.log_message_debug("Evento de cierre detectado. Deteniendo todos los hilos.")
        self.stop_all()
        if self.redis_publisher:
              self.redis_publisher.stop()
              self.log_message_debug("Redis Publisher detenido.")
        event.accept()

def main():
    """
    Inicializa la aplicaci n gr fica y ejecuta el bucle principal de la
    aplicaci n. La aplicaci n se configura con un tema oscuro y se
    muestra la ventana principal.
    """
    app = QApplication(sys.argv)
    app.setPalette(DarkPalette())
    window = PlateDetectorApp()
    window.show()
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
