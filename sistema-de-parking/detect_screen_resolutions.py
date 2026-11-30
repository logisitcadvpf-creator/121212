"""
Script para detectar las resoluciones de los monitores conectados al sistema.
Útil para optimizar templates según las resoluciones reales de cada estación de trabajo.

Uso:
    python detect_screen_resolutions.py
"""

import sys

def detect_resolutions():
    """Detecta las resoluciones de todos los monitores conectados"""

    try:
        # Intentar con screeninfo (cross-platform)
        try:
            from screeninfo import get_monitors

            monitors = get_monitors()

            if not monitors:
                print("❌ No se detectaron monitores")
                return

            print(f"\n{'='*60}")
            print(f"📺 RESOLUCIONES DE MONITORES DETECTADAS")
            print(f"{'='*60}\n")

            for i, monitor in enumerate(monitors, 1):
                print(f"Monitor {i}:")
                print(f"  • Nombre: {monitor.name}")
                print(f"  • Resolución: {monitor.width} x {monitor.height} px")
                print(f"  • Posición: X={monitor.x}, Y={monitor.y}")

                # Calcular ratio de aspecto
                gcd = calculate_gcd(monitor.width, monitor.height)
                ratio_w = monitor.width // gcd
                ratio_h = monitor.height // gcd
                print(f"  • Ratio: {ratio_w}:{ratio_h}")

                # Clasificar según resolución común
                classification = classify_resolution(monitor.width, monitor.height)
                print(f"  • Tipo: {classification}")

                # Es monitor principal?
                is_primary = monitor.x == 0 and monitor.y == 0
                if is_primary:
                    print(f"  • ⭐ Monitor Principal")

                print()

            print(f"{'='*60}")
            print(f"\n💡 RECOMENDACIONES PARA OPTIMIZACIÓN DE TEMPLATES:\n")

            # Generar recomendaciones
            for i, monitor in enumerate(monitors, 1):
                width = monitor.width
                height = monitor.height

                print(f"Monitor {i} ({width}x{height}):")

                if width <= 1366:
                    print("  ✓ Usa diseños compactos, minimiza espacios en blanco")
                    print("  ✓ Considera ocultar columnas secundarias en tablas")
                    print("  ✓ Tamaño de fuente: 14-16px")
                elif width <= 1920:
                    print("  ✓ Diseño estándar, uso balanceado del espacio")
                    print("  ✓ Todas las columnas visibles")
                    print("  ✓ Tamaño de fuente: 14-16px")
                else:
                    print("  ✓ Aprovecha el espacio extra con dashboards amplios")
                    print("  ✓ Considera mostrar más información simultáneamente")
                    print("  ✓ Tamaño de fuente: 16-18px")

                print()

            # Información adicional
            print(f"{'='*60}")
            print(f"\n📊 BREAKPOINTS RECOMENDADOS PARA BOOTSTRAP:")
            print(f"  • xs: < 576px   (móviles)")
            print(f"  • sm: ≥ 576px   (tablets)")
            print(f"  • md: ≥ 768px   (tablets landscape)")
            print(f"  • lg: ≥ 992px   (escritorio pequeño)")
            print(f"  • xl: ≥ 1200px  (escritorio)")
            print(f"  • xxl: ≥ 1400px (escritorio grande)")
            print()

            return monitors

        except ImportError:
            print("⚠ El paquete 'screeninfo' no está instalado.")
            print("\nInstalando screeninfo...")
            import subprocess
            subprocess.check_call([sys.executable, "-m", "pip", "install", "screeninfo"])
            print("✓ Instalación completada. Ejecuta el script nuevamente.")
            return

    except Exception as e:
        print(f"❌ Error al detectar monitores: {e}")
        print("\nIntentando método alternativo (solo Windows)...")

        # Método alternativo para Windows
        try_windows_method()


def try_windows_method():
    """Método alternativo usando ctypes en Windows"""
    try:
        import ctypes
        import ctypes.wintypes

        user32 = ctypes.windll.user32

        # Obtener resolución del monitor principal
        width = user32.GetSystemMetrics(0)  # SM_CXSCREEN
        height = user32.GetSystemMetrics(1)  # SM_CYSCREEN

        print(f"\n{'='*60}")
        print(f"📺 RESOLUCIÓN DEL MONITOR PRINCIPAL (Windows)")
        print(f"{'='*60}\n")
        print(f"Monitor Principal:")
        print(f"  • Resolución: {width} x {height} px")

        gcd = calculate_gcd(width, height)
        ratio_w = width // gcd
        ratio_h = height // gcd
        print(f"  • Ratio: {ratio_w}:{ratio_h}")

        classification = classify_resolution(width, height)
        print(f"  • Tipo: {classification}")
        print()

        # Intentar detectar múltiples monitores
        class RECT(ctypes.Structure):
            _fields_ = [
                ('left', ctypes.c_long),
                ('top', ctypes.c_long),
                ('right', ctypes.c_long),
                ('bottom', ctypes.c_long)
            ]

        monitors = []

        def callback(hMonitor, hdcMonitor, lprcMonitor, dwData):
            rect = lprcMonitor.contents
            monitor_info = {
                'width': rect.right - rect.left,
                'height': rect.bottom - rect.top,
                'x': rect.left,
                'y': rect.top
            }
            monitors.append(monitor_info)
            return True

        MonitorEnumProc = ctypes.WINFUNCTYPE(
            ctypes.c_bool,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.POINTER(RECT),
            ctypes.c_double
        )

        user32.EnumDisplayMonitors(None, None, MonitorEnumProc(callback), 0)

        if len(monitors) > 1:
            print(f"\n{'='*60}")
            print(f"📺 TODOS LOS MONITORES DETECTADOS")
            print(f"{'='*60}\n")

            for i, mon in enumerate(monitors, 1):
                print(f"Monitor {i}:")
                print(f"  • Resolución: {mon['width']} x {mon['height']} px")
                print(f"  • Posición: X={mon['x']}, Y={mon['y']}")
                print()

        print(f"Total de monitores: {len(monitors)}")

    except Exception as e:
        print(f"❌ Error con método Windows: {e}")
        print("\nNo se pudo detectar la resolución automáticamente.")
        print("Por favor, revisa manualmente la configuración de pantalla de Windows.")


def calculate_gcd(a, b):
    """Calcula el máximo común divisor"""
    while b:
        a, b = b, a % b
    return a


def classify_resolution(width, height):
    """Clasifica la resolución en categorías comunes"""

    # Resoluciones comunes
    resolutions = {
        (1280, 720): "HD (720p)",
        (1280, 800): "WXGA",
        (1366, 768): "HD (768p) - Laptop común",
        (1440, 900): "WXGA+",
        (1600, 900): "HD+",
        (1680, 1050): "WSXGA+",
        (1920, 1080): "Full HD (1080p)",
        (1920, 1200): "WUXGA",
        (2560, 1440): "QHD (1440p)",
        (2560, 1600): "WQXGA",
        (3840, 2160): "4K UHD (2160p)",
        (5120, 2880): "5K",
        (7680, 4320): "8K UHD",
    }

    if (width, height) in resolutions:
        return resolutions[(width, height)]

    # Clasificación por rango
    if width >= 3840:
        return "Ultra HD (4K+)"
    elif width >= 2560:
        return "QHD/2K"
    elif width >= 1920:
        return "Full HD"
    elif width >= 1366:
        return "HD"
    else:
        return "HD Reducido"


def save_to_file(monitors):
    """Guarda la información de monitores en un archivo"""
    try:
        with open('monitor_resolutions.txt', 'w', encoding='utf-8') as f:
            f.write("="*60 + "\n")
            f.write("RESOLUCIONES DE MONITORES DETECTADAS\n")
            f.write("="*60 + "\n\n")

            for i, monitor in enumerate(monitors, 1):
                f.write(f"Monitor {i}:\n")
                f.write(f"  Nombre: {monitor.name}\n")
                f.write(f"  Resolución: {monitor.width} x {monitor.height} px\n")
                f.write(f"  Posición: X={monitor.x}, Y={monitor.y}\n\n")

        print(f"✓ Información guardada en 'monitor_resolutions.txt'\n")
    except Exception as e:
        print(f"⚠ No se pudo guardar el archivo: {e}\n")


if __name__ == "__main__":
    # Configurar UTF-8 para Windows
    import sys
    import io
    if sys.platform == 'win32':
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')

    print("\n[DETECTOR DE RESOLUCIONES DE MONITORES]")
    print("   Para optimizacion de templates Django\n")

    monitors = detect_resolutions()

    if monitors and len(monitors) > 0:
        save_to_file(monitors)

    print("\n[OK] Script completado")
    input("\nPresiona Enter para salir...")
