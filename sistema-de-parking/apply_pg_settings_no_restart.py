"""
Aplica configuraciones de PostgreSQL sin reiniciar el servicio
NOTA: shared_buffers SÍ requiere reinicio, pero otros parámetros se pueden cambiar
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from django.db import connection

def apply_settings():
    """Aplica settings que no requieren reinicio"""

    settings_to_apply = [
        ("work_mem", "32MB", "Memoria por operación de ordenamiento/hash"),
        ("maintenance_work_mem", "512MB", "Memoria para VACUUM y mantenimiento"),
        ("effective_cache_size", "8GB", "Indica al planner cuánta RAM tiene el sistema"),
        ("idle_session_timeout", "30min", "Cierra sesiones idle después de 30 min"),
    ]

    print("=" * 80)
    print("APLICANDO CONFIGURACIONES DE POSTGRESQL (sin reinicio)")
    print("=" * 80)
    print("\nNOTA: shared_buffers requiere reinicio y se debe cambiar en postgresql.conf")
    print("Consulta postgresql_memory_fix.txt para instrucciones completas.\n")

    with connection.cursor() as cursor:
        # Verificar que somos superuser
        cursor.execute("SELECT current_user, usesuper FROM pg_user WHERE usename = current_user;")
        user, is_super = cursor.fetchone()

        if not is_super:
            print(f"⚠️  ADVERTENCIA: Usuario '{user}' no es superusuario")
            print("   Algunas configuraciones pueden fallar\n")

        for setting_name, new_value, description in settings_to_apply:
            try:
                # Obtener valor actual
                cursor.execute(f"SHOW {setting_name};")
                current_value = cursor.fetchone()[0]

                print(f"\n{setting_name}:")
                print(f"  Descripción: {description}")
                print(f"  Valor actual: {current_value}")

                # Aplicar nuevo valor
                cursor.execute(f"ALTER SYSTEM SET {setting_name} = %s;", [new_value])
                print(f"  ✓ Cambiado a: {new_value}")

            except Exception as e:
                print(f"  ❌ Error: {e}")

        # Recargar configuración
        print("\n" + "-" * 80)
        print("Recargando configuración...")
        try:
            cursor.execute("SELECT pg_reload_conf();")
            print("✓ Configuración recargada exitosamente")
        except Exception as e:
            print(f"❌ Error al recargar: {e}")

    # Verificar que se aplicaron
    print("\n" + "=" * 80)
    print("VERIFICACIÓN DE CAMBIOS APLICADOS")
    print("=" * 80)

    with connection.cursor() as cursor:
        for setting_name, expected_value, _ in settings_to_apply:
            try:
                cursor.execute(f"SHOW {setting_name};")
                actual_value = cursor.fetchone()[0]
                status = "✓" if actual_value == expected_value else "⚠️"
                print(f"{status} {setting_name}: {actual_value}")
            except Exception as e:
                print(f"❌ {setting_name}: Error - {e}")

    print("\n" + "=" * 80)
    print("IMPORTANTE:")
    print("=" * 80)
    print("Para aplicar shared_buffers = 2GB, debes:")
    print("1. Editar postgresql.conf manualmente")
    print("2. Reiniciar PostgreSQL: net stop/start postgresql-x64-18")
    print("3. Consultar postgresql_memory_fix.txt para detalles")
    print("=" * 80)

if __name__ == "__main__":
    apply_settings()
