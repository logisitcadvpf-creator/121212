#!/usr/bin/env python
"""
Script de prueba de conexión Redis
====================================
Ejecutar en la PC del CLIENTE (192.168.1.111) para verificar conexión al servidor Redis.

Uso:
    python test_redis_connection.py
"""

import redis
import sys

def test_redis_connection():
    """Prueba la conexión a Redis del servidor"""

    # Configuración
    REDIS_HOST = "192.168.1.100"  # IP del SERVIDOR
    REDIS_PORT = 6379
    REDIS_PASSWORD = "CAMBIAR_CLAVE"
    REDIS_DB = 1

    print("=" * 60)
    print("  PRUEBA DE CONEXIÓN REDIS")
    print("=" * 60)
    print(f"\n📡 Intentando conectar a Redis...")
    print(f"   Host: {REDIS_HOST}")
    print(f"   Port: {REDIS_PORT}")
    print(f"   DB: {REDIS_DB}")
    print(f"   Password: {'***' if REDIS_PASSWORD else 'Sin password'}")
    print()

    try:
        # Intentar conectar
        client = redis.Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            db=REDIS_DB,
            password=REDIS_PASSWORD,
            decode_responses=True,
            socket_connect_timeout=5
        )

        # Hacer ping
        response = client.ping()

        if response:
            print("✅ CONEXIÓN EXITOSA!")
            print()

            # Probar operaciones básicas
            print("🧪 Probando operaciones...")

            # Set
            test_key = "test:printer_client"
            test_value = "Conexión OK desde PC cliente"
            client.set(test_key, test_value, ex=10)  # Expira en 10 segundos
            print(f"   ✓ SET '{test_key}' = '{test_value}'")

            # Get
            value = client.get(test_key)
            print(f"   ✓ GET '{test_key}' = '{value}'")

            # Info
            info = client.info('server')
            print(f"\n📊 Info del servidor Redis:")
            print(f"   Versión: {info.get('redis_version', 'N/A')}")
            print(f"   Uptime: {info.get('uptime_in_days', 'N/A')} días")

            # Limpiar
            client.delete(test_key)
            print(f"\n   ✓ Clave de prueba eliminada")

            print()
            print("=" * 60)
            print("✅ TODO FUNCIONA CORRECTAMENTE")
            print("=" * 60)
            print()
            print("✨ Puedes ejecutar el cliente de impresión:")
            print("   python printer_client.py")
            print()

            return True

    except redis.ConnectionError as e:
        print("❌ ERROR DE CONEXIÓN")
        print()
        print(f"No se pudo conectar al servidor Redis: {e}")
        print()
        print("🔧 Posibles causas:")
        print("   1. Redis no está corriendo en el servidor (192.168.1.100)")
        print("   2. El firewall está bloqueando el puerto 6379")
        print("   3. Redis no está configurado para aceptar conexiones remotas")
        print("   4. La contraseña es incorrecta")
        print()
        print("📝 Verificar en el SERVIDOR (192.168.1.100):")
        print()
        print("   Windows:")
        print("   -------")
        print("   # Ver si Redis está escuchando en la red (no solo localhost)")
        print("   netstat -an | findstr 6379")
        print()
        print("   # Debería mostrar: 0.0.0.0:6379 (no 127.0.0.1:6379)")
        print()
        print("   # Abrir firewall:")
        print("   New-NetFirewallRule -DisplayName \"Redis\" -Direction Inbound -LocalPort 6379 -Protocol TCP -Action Allow")
        print()
        print("   Linux:")
        print("   ------")
        print("   # Verificar que Redis escuche en todas las interfaces")
        print("   sudo netstat -tlnp | grep 6379")
        print()
        print("   # Editar /etc/redis/redis.conf:")
        print("   # bind 0.0.0.0  (cambiar de bind 127.0.0.1)")
        print()
        print("   # Reiniciar Redis:")
        print("   sudo systemctl restart redis")
        print()
        return False

    except redis.AuthenticationError as e:
        print("❌ ERROR DE AUTENTICACIÓN")
        print()
        print(f"Contraseña incorrecta: {e}")
        print()
        print("🔧 Verificar en printer_config.json que la contraseña sea: CAMBIAR_CLAVE")
        print()
        return False

    except Exception as e:
        print("❌ ERROR INESPERADO")
        print()
        print(f"Error: {e}")
        print()
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    success = test_redis_connection()
    sys.exit(0 if success else 1)
