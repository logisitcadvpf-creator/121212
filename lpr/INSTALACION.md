# Manual de instalación — Sistema OCR (LEAN / parking-rottec)

Guía para dejar el OCR corriendo en una **PC nueva** desde cero. Para los
parámetros de funcionamiento (cámaras, roles, performance, Redis) ver
`CONFIGURACION.md`; este documento es solo **puesta en marcha**.

---

## 0. Resumen en 10 pasos

```text
1. Instalar Python 3.10/3.11 (64-bit)
2. (GPU) Instalar driver NVIDIA + reiniciar
3. Clonar / copiar el repo OCR a la PC
4. Crear el .venv:           python -m venv .venv
5. Activar el .venv:         .venv\Scripts\activate
6. Actualizar pip:           python -m pip install -U pip
7. Instalar torch (GPU o CPU) — ver §3
8. Instalar el resto:        pip install -r requirements.txt
9. Verificar GPU/EasyOCR:    python check_gpu.py
10. Configurar camera_config.json y arrancar: python src/OCR.py
```

---

## 1. Requisitos de la PC

| Componente | Recomendado | Mínimo |
|---|---|---|
| SO | Windows 10/11 64-bit | Windows 10 64-bit |
| Python | **3.11 (64-bit)** | 3.10 |
| RAM | 16 GB | 8 GB |
| GPU | NVIDIA con CUDA (≥4 GB VRAM) | — (corre en CPU, más lento) |
| Disco | 10 GB libres (modelos + venv) | 5 GB |
| Red | Acceso a las cámaras RTSP y al host de Redis | igual |

> **GPU es muy recomendable.** Con 5 cámaras en CPU el sistema va lento y consume
> muchos recursos. Si no hay GPU, ajustar `performance` en el config (ver §7 y
> `CONFIGURACION.md`).

---

## 2. Software previo (una sola vez)

1. **Python 3.11 64-bit** — https://www.python.org/downloads/
   - En el instalador marcar **"Add python.exe to PATH"**.
   - Verificar: `python --version` → `Python 3.11.x`.

2. **Driver NVIDIA** (solo si hay GPU) — https://www.nvidia.com/Download/index.aspx
   - Instalar el driver Game Ready / Studio más reciente y **reiniciar**.
   - Verificar: `nvidia-smi` muestra la GPU. **No** hace falta instalar el CUDA
     Toolkit completo: las wheels de PyTorch traen las libs CUDA necesarias.

3. **Redis / Memurai** — el OCR habla con el parking por Redis.
   - Normalmente Redis corre en la **misma PC que el parking (Django)**, no en la
     del OCR. Solo asegurate de que la PC del OCR **llegue por red** a ese host:
     `Test-NetConnection <host_redis> -Port 6379`.
   - Conexión que usa el OCR: `db=1`, `password='CAMBIAR_CLAVE'` (ver §6).

---

## 3. Instalar PyTorch (paso crítico — hacerlo ANTES de requirements.txt)

`torch/torchvision/torchaudio` están **comentados** en `requirements.txt` a
propósito, porque la versión depende de si la PC tiene GPU y de la versión de
CUDA. Instalalos **primero**, a mano:

### Opción A — PC con GPU NVIDIA (recomendada)
```powershell
.venv\Scripts\activate
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
```
> `cu121` (CUDA 12.1) es la combinación probada. Si la GPU/driver es muy nuevo y
> falla, probar `cu124` o `cu130` cambiando el sufijo del index-url.

### Opción B — PC sin GPU (solo CPU)
```powershell
.venv\Scripts\activate
pip install torch torchvision torchaudio
```
> En este caso, en `camera_config.json` poné `"device": "cpu"` en todas las
> cámaras (ver §7).

---

## 4. Crear el entorno e instalar dependencias

Desde la carpeta `OCR\` (donde está `requirements.txt`):

```powershell
# 1. Crear el entorno virtual
python -m venv .venv

# 2. Activarlo (PowerShell)
.venv\Scripts\Activate.ps1
#   si PowerShell bloquea el script:
#   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass

# 3. Actualizar pip
python -m pip install -U pip

# 4. Instalar PyTorch primero (ver §3)
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121

# 5. Instalar el resto de dependencias
pip install -r requirements.txt
```

`requirements.txt` incluye, entre otros: **easyocr**, **ultralytics** (YOLO),
**opencv-python(-headless)**, **PyQt5**, **fast-plate-ocr** (reconocedor
secundario AR del spike; trae `onnxruntime`). Todo queda dentro de `.venv`, que
está en `.gitignore` — **no se commitea**.

> **Modelos:** la primera ejecución de EasyOCR **descarga** sus modelos a
> `C:\Users\<usuario>\.EasyOCR\` (necesita internet la primera vez). YOLO usa
> `yolov5su.pt`, que ya viene en el repo. fast-plate-ocr descarga su modelo ONNX
> la primera vez que se activa `secondary_enabled`.

---

## 5. Verificar la instalación

```powershell
# GPU + CUDA + que EasyOCR pueda usar la GPU
python check_gpu.py
```
Salida esperada con GPU: `CUDA disponible: True`, nombre de la GPU, y
`EasyOCR puede usar GPU`. Si dice `CUDA NO DISPONIBLE`:
- reinstalar torch con el index-url correcto (§3),
- revisar `nvidia-smi`,
- o forzar CPU en el config.

```powershell
# Chequeo de sintaxis del programa principal (no arranca cámaras)
python -m py_compile src\OCR.py
```

---

## 6. Conectividad con Redis y el parking

El OCR **no expone API propia**; se integra con el parking por Redis. Verificá
desde la PC del OCR:

```powershell
# ¿Llega al host de Redis?
Test-NetConnection <host_redis> -Port 6379
```

Parámetros que usa el OCR (hardcodeados en `src/OCR.py`, línea del
`OCRRedisPublisher`): `db=1`, `password='CAMBIAR_CLAVE'`, `host='localhost'`,
`port=6379`. **Si Redis NO está en la misma PC que el OCR**, hay que cambiar el
`redis_host` (ver `CONFIGURACION.md` §7 para el detalle de canales y contratos).

> Recordá: el pub/sub de Redis es **global a la instancia** (no por DB), así que
> OCR y parking se comunican aunque usen `db` distintos, siempre que apunten al
> **mismo servidor Redis**.

---

## 7. Configuración mínima antes del primer arranque

Editar `src/camera_config.json` (referencia completa en `CONFIGURACION.md`):

- **`url`** de cada cámara: IP/credenciales RTSP reales.
- **`device`**: `"gpu"` si instalaste torch CUDA; `"cpu"` si no.
- **`role`**: rol de cada cámara para el parking (`ENTRY_PLATE`,
  `ENTRY_CATEGORY`, `SUBSCRIBER_ENTRY`, `SUBSCRIBER_EXIT`, o `""`).
- **`enabled`**: `true`/`false` para prender/apagar una cámara sin borrarla.
- **`performance.plate_reader_pool_size`**: en CPU dejá `1`–`2`; con buena GPU
  podés subirlo o usar `0` (un modelo por cámara, máx. paralelismo y memoria).

---

## 8. Arrancar el sistema

```powershell
.venv\Scripts\activate
python src\OCR.py
```
Abre la interfaz PyQt5. Botón **Iniciar** levanta todas las cámaras `enabled`.
Logs en `src\logs\` (`ocr_info.log` diario 14 días, `ocr_warnings.log` 30 días).
La consola muestra solo arranque (modelos, warm-up, conexión) y warnings/errores.

### (Opcional) Arranque automático con auto-reinicio
Crear `start_ocr.bat` en `OCR\`:
```bat
@echo off
cd /d %~dp0
:loop
call .venv\Scripts\activate.bat
python src\OCR.py
echo OCR se cerro, reiniciando en 5s...
timeout /t 5
goto loop
```
Y, si se quiere que arranque con Windows, poner un acceso directo a este `.bat`
en `shell:startup`.

---

## 9. Problemas frecuentes

| Síntoma | Causa probable | Solución |
|---|---|---|
| `CUDA NO DISPONIBLE` | torch CPU o driver viejo | Reinstalar torch con index-url CUDA (§3); actualizar driver |
| `ModuleNotFoundError: easyocr/PyQt5/...` | `.venv` no activado o `requirements.txt` no instalado | Activar `.venv` y reinstalar |
| Cuelga / muy lento con 5 cámaras | Corriendo en CPU o pool grande | `device: cpu` + bajar `plate_reader_pool_size`, subir `frame_skip` (§7) |
| No descarga modelos EasyOCR | Sin internet en el 1er arranque | Conectar a internet una vez; quedan cacheados en `~\.EasyOCR` |
| El parking no recibe detecciones | Redis host/credenciales mal, o circuito abierto | Verificar `Test-NetConnection`, `db=1`/`password` (§6) |
| `running scripts is disabled` al activar venv | Política de PowerShell | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` |
| `fast-plate-ocr` no carga | onnxruntime no instaló bien | Reinstalar `pip install fast-plate-ocr`; igual es opcional (spike off por defecto) |

---

## 10. Checklist final

- [ ] `python --version` → 3.10/3.11 64-bit
- [ ] `.venv` creado y activado
- [ ] torch instalado (GPU: `check_gpu.py` dice `CUDA disponible: True`)
- [ ] `pip install -r requirements.txt` sin errores
- [ ] `camera_config.json` con URLs, `device`, `role` reales
- [ ] Redis alcanzable desde la PC del OCR (`Test-NetConnection ... 6379`)
- [ ] `python src\OCR.py` abre la UI y las cámaras conectan
- [ ] El parking recibe heartbeat/detecciones
