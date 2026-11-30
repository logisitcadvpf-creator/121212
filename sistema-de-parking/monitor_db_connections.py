"""
Script de monitoreo de conexiones PostgreSQL
Ejecutar en el servidor para ver conexiones en tiempo real
Uso: python monitor_db_connections.py
Presiona Ctrl+C para detener
"""
import os
import django
import time
from datetime import datetime

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')
django.setup()

from django.db import connection

def get_connection_stats():
    """Obtiene estadísticas de conexiones"""
    with connection.cursor() as cursor:
        # Total de conexiones
        cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database();")
        total = cursor.fetchone()[0]

        # Conexiones por estado
        cursor.execute("""
            SELECT state, count(*)
            FROM pg_stat_activity
            WHERE datname = current_database()
            GROUP BY state;
        """)
        by_state = dict(cursor.fetchall())

        # Conexiones idle in transaction (PROBLEMA)
        cursor.execute("""
            SELECT count(*)
            FROM pg_stat_activity
            WHERE state = 'idle in transaction'
              AND datname = current_database();
        """)
        idle_trans = cursor.fetchone()[0]

        # Conexiones antiguas (>10 min)
        cursor.execute("""
            SELECT count(*)
            FROM pg_stat_activity
            WHERE datname = current_database()
              AND NOW() - backend_start > interval '10 minutes';
        """)
        old_conns = cursor.fetchone()[0]

        # Max conexiones
        cursor.execute("SHOW max_connections;")
        max_conn = int(cursor.fetchone()[0])

        return {
            'total': total,
            'by_state': by_state,
            'idle_trans': idle_trans,
            'old_conns': old_conns,
            'max_conn': max_conn,
            'usage_pct': (total / max_conn * 100)
        }

def print_stats(stats):
    """Imprime estadísticas de manera legible"""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    print(f"\n{'='*70}")
    print(f"MONITOREO DE CONEXIONES - {timestamp}")
    print(f"{'='*70}")
    print(f"Total conexiones: {stats['total']}/{stats['max_conn']} ({stats['usage_pct']:.1f}%)")

    # Estado de las conexiones
    print("\nPor estado:")
    for state, count in stats['by_state'].items():
        state_name = state if state else "sin estado"
        indicator = "⚠️ " if state == "idle in transaction" else "  "
        print(f"  {indicator}{state_name}: {count}")

    # Alertas
    if stats['idle_trans'] > 0:
        print(f"\n⚠️  ALERTA: {stats['idle_trans']} conexiones 'idle in transaction'")

    if stats['old_conns'] > 5:
        print(f"⚠️  ADVERTENCIA: {stats['old_conns']} conexiones de más de 10 minutos")

    if stats['usage_pct'] > 80:
        print(f"⚠️  CRÍTICO: Uso de conexiones al {stats['usage_pct']:.1f}% (>80%)")
    elif stats['usage_pct'] > 60:
        print(f"⚠️  ADVERTENCIA: Uso de conexiones al {stats['usage_pct']:.1f}% (>60%)")

def monitor(interval=10):
    """Monitorea conexiones continuamente"""
    print("Iniciando monitoreo de conexiones PostgreSQL...")
    print(f"Actualizando cada {interval} segundos")
    print("Presiona Ctrl+C para detener\n")

    try:
        while True:
            stats = get_connection_stats()
            print_stats(stats)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n\nMonitoreo detenido por el usuario.")
    except Exception as e:
        print(f"\n\n❌ Error: {e}")

if __name__ == "__main__":
    import sys

    # Permitir especificar intervalo como argumento
    interval = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    monitor(interval)
