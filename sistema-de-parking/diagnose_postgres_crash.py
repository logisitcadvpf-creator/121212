"""
Script de diagnóstico para identificar por qué PostgreSQL se detiene
Ejecutar: python diagnose_postgres_crash.py
"""
import os
import sys
import django
import shutil
from pathlib import Path

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from django.db import connection
from django.conf import settings

def check_disk_space():
    """Verifica espacio en disco"""
    print("\n" + "=" * 80)
    print("1. ESPACIO EN DISCO")
    print("=" * 80)

    # Verificar disco C:
    total, used, free = shutil.disk_usage("C:\\")

    total_gb = total / (1024**3)
    used_gb = used / (1024**3)
    free_gb = free / (1024**3)
    usage_pct = (used / total) * 100

    print(f"Disco C:")
    print(f"  Total: {total_gb:.2f} GB")
    print(f"  Usado: {used_gb:.2f} GB ({usage_pct:.1f}%)")
    print(f"  Libre: {free_gb:.2f} GB")

    if free_gb < 10:
        print(f"\n⚠️  CRÍTICO: Espacio libre bajo ({free_gb:.2f} GB)")
        print("   PostgreSQL necesita espacio para WAL logs y temp files")
    elif free_gb < 20:
        print(f"\n⚠️  ADVERTENCIA: Espacio libre moderado ({free_gb:.2f} GB)")
    else:
        print(f"\n✓ Espacio en disco adecuado ({free_gb:.2f} GB libre)")

def check_postgres_config():
    """Verifica configuración de PostgreSQL"""
    print("\n" + "=" * 80)
    print("2. CONFIGURACIÓN DE POSTGRESQL")
    print("=" * 80)

    with connection.cursor() as cursor:
        # Configuración de memoria
        settings_to_check = [
            'shared_buffers',
            'work_mem',
            'maintenance_work_mem',
            'effective_cache_size',
            'max_connections',
            'idle_in_transaction_session_timeout',
            'statement_timeout',
        ]

        issues = []

        for setting in settings_to_check:
            try:
                cursor.execute(f"SHOW {setting};")
                value = cursor.fetchone()[0]
                print(f"{setting:40s}: {value}")

                # Verificar valores problemáticos
                if setting == 'shared_buffers' and 'MB' in value:
                    mb = int(value.replace('MB', ''))
                    if mb < 512:
                        issues.append(f"shared_buffers muy bajo ({value}) - debería ser ~2GB")

                if setting == 'work_mem' and 'MB' in value:
                    mb = int(value.replace('MB', ''))
                    if mb < 16:
                        issues.append(f"work_mem muy bajo ({value}) - debería ser ~32MB")

                if setting == 'idle_in_transaction_session_timeout' and value == '0':
                    issues.append("idle_in_transaction_session_timeout = 0 (sin timeout)")

                if setting == 'statement_timeout' and value == '0':
                    issues.append("statement_timeout = 0 (sin timeout)")

            except Exception as e:
                print(f"{setting:40s}: Error - {e}")

        if issues:
            print("\n⚠️  PROBLEMAS DETECTADOS:")
            for i, issue in enumerate(issues, 1):
                print(f"   {i}. {issue}")
        else:
            print("\n✓ Configuración de memoria adecuada")

def check_postgres_version():
    """Verifica versión de PostgreSQL y servicios corriendo"""
    print("\n" + "=" * 80)
    print("3. VERSIÓN DE POSTGRESQL Y SERVICIOS")
    print("=" * 80)

    with connection.cursor() as cursor:
        cursor.execute("SELECT version();")
        version = cursor.fetchone()[0]
        print(f"Versión conectada: {version}")

        cursor.execute("SHOW data_directory;")
        data_dir = cursor.fetchone()[0]
        print(f"Data directory: {data_dir}")

def check_database_size():
    """Verifica tamaño de la base de datos"""
    print("\n" + "=" * 80)
    print("4. TAMAÑO DE BASE DE DATOS")
    print("=" * 80)

    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT pg_size_pretty(pg_database_size(current_database())) as size;
        """)
        size = cursor.fetchone()[0]
        print(f"Tamaño de la BD 'parking': {size}")

        # Verificar tamaño de WAL
        cursor.execute("""
            SELECT pg_size_pretty(
                pg_wal_lsn_diff(pg_current_wal_lsn(), '0/0')
            ) as wal_size;
        """)
        wal = cursor.fetchone()[0]
        print(f"WAL acumulado: {wal}")

        # Tablas más grandes
        cursor.execute("""
            SELECT
                schemaname || '.' || tablename as table_name,
                pg_size_pretty(pg_total_relation_size(schemaname||'.'||tablename)) as size
            FROM pg_tables
            WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
            ORDER BY pg_total_relation_size(schemaname||'.'||tablename) DESC
            LIMIT 5;
        """)
        print("\nTablas más grandes:")
        for table, size in cursor.fetchall():
            print(f"  {table:50s}: {size}")

def check_active_connections_detail():
    """Verifica conexiones activas en detalle"""
    print("\n" + "=" * 80)
    print("5. CONEXIONES ACTIVAS")
    print("=" * 80)

    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_stat_activity;")
        total = cursor.fetchone()[0]

        cursor.execute("SHOW max_connections;")
        max_conn = int(cursor.fetchone()[0])

        usage_pct = (total / max_conn) * 100

        print(f"Conexiones actuales: {total}/{max_conn} ({usage_pct:.1f}%)")

        # Por estado
        cursor.execute("""
            SELECT state, count(*)
            FROM pg_stat_activity
            WHERE datname = current_database()
            GROUP BY state;
        """)
        print("\nPor estado:")
        for state, count in cursor.fetchall():
            state_name = state if state else "sin estado"
            print(f"  {state_name:20s}: {count}")

def check_logs_location():
    """Indica dónde están los logs de PostgreSQL"""
    print("\n" + "=" * 80)
    print("6. UBICACIÓN DE LOGS")
    print("=" * 80)

    with connection.cursor() as cursor:
        cursor.execute("SHOW data_directory;")
        data_dir = cursor.fetchone()[0]
        log_dir = os.path.join(data_dir, "log")

        print(f"Logs de PostgreSQL: {log_dir}")
        print("\nPara ver los últimos errores, ejecuta en PowerShell:")
        print(f'  cd "{log_dir}"')
        print('  Get-Content *.log | Select-String "ERROR|FATAL|PANIC" | Select-Object -Last 50')

def main():
    print("=" * 80)
    print("DIAGNÓSTICO DE CRASH DE POSTGRESQL")
    print("=" * 80)
    print("Este script verificará las causas más comunes de crashes")

    try:
        check_disk_space()
        check_postgres_config()
        check_postgres_version()
        check_database_size()
        check_active_connections_detail()
        check_logs_location()

        print("\n" + "=" * 80)
        print("RECOMENDACIONES")
        print("=" * 80)
        print("1. Revisar los logs de PostgreSQL (ubicación indicada arriba)")
        print("2. Verificar Event Viewer de Windows (eventvwr.msc)")
        print("3. Si shared_buffers < 512MB, incrementar a 2GB")
        print("4. Si espacio en disco < 10GB, liberar espacio")
        print("5. Consultar postgresql_memory_fix.txt para ajustes de memoria")
        print("=" * 80)

    except Exception as e:
        print(f"\n❌ Error durante diagnóstico: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main()
