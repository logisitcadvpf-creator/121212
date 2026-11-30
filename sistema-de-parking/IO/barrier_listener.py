#!/usr/bin/env python
"""
Listener minimalista para comandos de barrera via Redis.

Este script es SUPER SIMPLE y ROBUSTO:
- Escucha canal Redis 'barrier:command'
- Cuando recibe comando OPEN, ejecuta open_barrier.bat
- No mantiene estado, no tiene threads complejos
- Si algo falla, el próximo comando es una ejecución limpia
"""

import redis
import json
import subprocess
import time
import sys
from pathlib import Path
from datetime import datetime

def load_config():
    """Carga configuración del JSON"""
    config_file = Path(__file__).parent / "exa_io_config.json"

    if not config_file.exists():
        print(f"❌ Error: No se encontró {config_file}")
        sys.exit(1)

    with open(config_file, 'r', encoding='utf-8') as f:
        return json.load(f)

def execute_barrier_command():
    """
    Ejecuta el script de apertura de barrera.
    Cada ejecución es independiente y limpia.
    """
    script_dir = Path(__file__).parent
    bat_file = script_dir / "open_barrier.bat"

    if not bat_file.exists():
        print(f"❌ Error: No se encontró {bat_file}")
        return False

    try:
        print(f"\n🔄 Ejecutando apertura de barrera...")
        print(f"   Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        # Ejecutar .bat y esperar a que termine
        result = subprocess.run(
            str(bat_file),
            cwd=str(script_dir),
            capture_output=True,
            text=True,
            timeout=10  # Timeout de 10 segundos
        )

        # Mostrar output
        if result.stdout:
            print(result.stdout)

        if result.returncode == 0:
            print(f"✓ Apertura exitosa (código: {result.returncode})")
            return True
        else:
            print(f"❌ Apertura falló (código: {result.returncode})")
            if result.stderr:
                print(f"   Error: {result.stderr}")
            return False

    except subprocess.TimeoutExpired:
        print(f"❌ Timeout: El script tardó más de 10 segundos")
        return False
    except Exception as e:
        print(f"❌ Error ejecutando script: {e}")
        return False

def main():
    """Loop principal del listener"""
    config = load_config()

    redis_host = config.get('redis_host', 'localhost')
    redis_port = config.get('redis_port', 6379)
    redis_db = config.get('redis_db', 1)
    redis_password = config.get('redis_password')
    device_id = config.get('device_id', 'PEDESTAL_IO')

    print("\n" + "="*70)
    print("BARRIER LISTENER - Escuchando comandos de Redis")
    print("="*70)
    print(f"Device ID: {device_id}")
    print(f"Redis: {redis_host}:{redis_port}/DB{redis_db}")
    print(f"Canal: barrier:command")
    print("="*70 + "\n")

    # Conectar a Redis
    try:
        r = redis.Redis(
            host=redis_host,
            port=redis_port,
            db=redis_db,
            password=redis_password if redis_password else None,
            decode_responses=True
        )
        r.ping()
        print("✓ Conectado a Redis exitosamente\n")
    except Exception as e:
        print(f"❌ Error conectando a Redis: {e}")
        sys.exit(1)

    # Suscribirse al canal
    pubsub = r.pubsub()
    pubsub.subscribe('barrier:command')

    print("👂 Escuchando comandos...\n")
    print("Presiona Ctrl+C para detener\n")

    # Loop de escucha (simple y robusto)
    try:
        for message in pubsub.listen():
            if message['type'] == 'message':
                try:
                    # Parsear comando
                    data = json.loads(message['data'])
                    target_device_id = data.get('device_id')
                    command = data.get('command')
                    relay = data.get('relay', 'R1')

                    # Verificar que el comando es para este dispositivo
                    if target_device_id and target_device_id != device_id:
                        continue  # Ignorar comandos para otros dispositivos

                    # Log del comando recibido
                    print("\n" + "─"*70)
                    print(f"📨 Comando recibido:")
                    print(f"   Device: {target_device_id}")
                    print(f"   Comando: {command}")
                    print(f"   Relay: {relay}")
                    print(f"   Timestamp: {data.get('timestamp', 'N/A')}")
                    print("─"*70)

                    # Ejecutar apertura si el comando es OPEN
                    if command == 'OPEN':
                        success = execute_barrier_command()

                        # Publicar resultado (opcional)
                        if success:
                            result_data = {
                                'device_id': device_id,
                                'status': 'success',
                                'timestamp': datetime.now().isoformat(),
                                'message': 'Barrera abierta exitosamente'
                            }
                        else:
                            result_data = {
                                'device_id': device_id,
                                'status': 'error',
                                'timestamp': datetime.now().isoformat(),
                                'message': 'Error al abrir barrera'
                            }

                        try:
                            r.publish('barrier:status', json.dumps(result_data))
                        except:
                            pass  # No crítico si falla la publicación

                    else:
                        print(f"⚠ Comando '{command}' no reconocido (se esperaba 'OPEN')")

                except json.JSONDecodeError:
                    print(f"⚠ Error: Mensaje no es JSON válido: {message['data']}")
                except Exception as e:
                    print(f"⚠ Error procesando comando: {e}")

    except KeyboardInterrupt:
        print("\n\n⚠ Ctrl+C detectado. Cerrando listener...")
    except Exception as e:
        print(f"\n❌ Error crítico en listener: {e}")
    finally:
        try:
            pubsub.close()
            print("✓ Conexión Redis cerrada")
        except:
            pass

    print("\n" + "="*70)
    print("Listener finalizado")
    print("="*70 + "\n")

if __name__ == '__main__':
    main()
