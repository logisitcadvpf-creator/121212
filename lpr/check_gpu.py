"""Script de diagnostico para verificar GPU y CUDA"""
import sys

print("=" * 60)
print("DIAGNOSTICO DE GPU Y CUDA")
print("=" * 60)

# 1. Verificar PyTorch
try:
    import torch
    print(f"\n[OK] PyTorch instalado: {torch.__version__}")
    print(f"  - CUDA disponible: {torch.cuda.is_available()}")
    print(f"  - Version CUDA compilada: {torch.version.cuda}")
    print(f"  - Cantidad de GPUs: {torch.cuda.device_count()}")

    if torch.cuda.is_available():
        for i in range(torch.cuda.device_count()):
            print(f"  - GPU {i}: {torch.cuda.get_device_name(i)}")
            print(f"    Memoria total: {torch.cuda.get_device_properties(i).total_memory / 1024**3:.2f} GB")
    else:
        print("\n[WARN] CUDA NO DISPONIBLE en PyTorch")
        print("  Posibles causas:")
        print("  1. PyTorch instalado sin soporte CUDA (version CPU)")
        print("  2. Drivers NVIDIA no instalados o desactualizados")
        print("  3. No hay GPU NVIDIA en el sistema")

except ImportError:
    print("\n[ERROR] PyTorch NO instalado")
    sys.exit(1)

# 2. Verificar EasyOCR
try:
    import easyocr
    print(f"\n[OK] EasyOCR instalado")
    print(f"  Intentando crear Reader con GPU...")

    # Test rapido de GPU con EasyOCR
    try:
        reader = easyocr.Reader(['es'], gpu=True, verbose=False)
        print("  [OK] EasyOCR puede usar GPU")
    except Exception as e:
        print(f"  [ERROR] EasyOCR NO puede usar GPU: {e}")

except ImportError:
    print("\n[ERROR] EasyOCR NO instalado")

# 3. Verificar CUDA Runtime (nvcc)
print("\n" + "=" * 60)
print("Verificando CUDA Runtime en el sistema...")
print("=" * 60)

import subprocess
try:
    result = subprocess.run(['nvcc', '--version'], capture_output=True, text=True)
    if result.returncode == 0:
        print("[OK] CUDA Toolkit instalado:")
        print(result.stdout)
    else:
        print("[ERROR] nvcc no encontrado")
except FileNotFoundError:
    print("[ERROR] CUDA Toolkit NO instalado (nvcc no encontrado)")

# 4. Verificar nvidia-smi
print("\n" + "=" * 60)
print("Verificando drivers NVIDIA...")
print("=" * 60)

try:
    result = subprocess.run(['nvidia-smi'], capture_output=True, text=True, timeout=5)
    if result.returncode == 0:
        print("[OK] Drivers NVIDIA instalados:")
        print(result.stdout)
    else:
        print("[ERROR] nvidia-smi fallo")
except FileNotFoundError:
    print("[ERROR] nvidia-smi NO encontrado - No hay drivers NVIDIA instalados")
except subprocess.TimeoutExpired:
    print("[ERROR] nvidia-smi timeout")

print("\n" + "=" * 60)
print("RECOMENDACIONES")
print("=" * 60)

if not torch.cuda.is_available():
    print("""
Para habilitar GPU en este sistema:

1. Verificar que tienes una GPU NVIDIA:
   - Abre 'Administrador de dispositivos' > 'Adaptadores de pantalla'

2. Instalar drivers NVIDIA mas recientes:
   - Descarga desde: https://www.nvidia.com/Download/index.aspx

3. Reinstalar PyTorch con soporte CUDA:
   - pip uninstall torch torchvision torchaudio
   - pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu118

   (Reemplaza cu118 con tu version de CUDA: cu117, cu118, cu121, etc.)

4. Verificar compatibilidad:
   - EasyOCR requiere CUDA 11.0 o superior
   - Tu GPU debe tener Compute Capability 3.5+
""")
else:
    print("\n[OK] Todo configurado correctamente para usar GPU")
