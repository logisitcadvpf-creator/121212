#!/bin/bash
# Script de verificacion de salud de Celery en produccion

echo "========================================"
echo "  VERIFICACION DE CELERY - PARKING"
echo "========================================"
echo ""

# Colores para output
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Función para verificar servicio
check_service() {
    local service=$1
    local name=$2

    if systemctl is-active --quiet $service; then
        echo -e "${GREEN}✓${NC} $name: ACTIVO"
        return 0
    else
        echo -e "${RED}✗${NC} $name: INACTIVO"
        return 1
    fi
}

# Función para verificar conexión
check_connection() {
    local test_cmd=$1
    local name=$2

    if eval $test_cmd > /dev/null 2>&1; then
        echo -e "${GREEN}✓${NC} $name: OK"
        return 0
    else
        echo -e "${RED}✗${NC} $name: ERROR"
        return 1
    fi
}

# 1. Verificar Redis
echo "1. REDIS"
check_connection "redis-cli ping" "  Conexión Redis"
check_service "redis-server" "  Servicio Redis"
echo ""

# 2. Verificar Celery Worker
echo "2. CELERY WORKER"
check_service "celery-worker" "  Servicio Worker"
if [ -f "/var/run/celery/worker.pid" ]; then
    worker_pid=$(cat /var/run/celery/worker.pid 2>/dev/null)
    if ps -p $worker_pid > /dev/null 2>&1; then
        echo -e "${GREEN}✓${NC}   Proceso Worker (PID: $worker_pid)"
    else
        echo -e "${YELLOW}⚠${NC}   PID file existe pero proceso no corre"
    fi
fi
echo ""

# 3. Verificar Celery Beat
echo "3. CELERY BEAT"
check_service "celery-beat" "  Servicio Beat"
if [ -f "/var/run/celery/beat.pid" ]; then
    beat_pid=$(cat /var/run/celery/beat.pid 2>/dev/null)
    if ps -p $beat_pid > /dev/null 2>&1; then
        echo -e "${GREEN}✓${NC}   Proceso Beat (PID: $beat_pid)"
    else
        echo -e "${YELLOW}⚠${NC}   PID file existe pero proceso no corre"
    fi
fi
echo ""

# 4. Verificar logs recientes
echo "4. LOGS RECIENTES"
if [ -f "/var/log/celery/worker.log" ]; then
    echo -e "${YELLOW}  Últimas 3 líneas de Worker:${NC}"
    tail -3 /var/log/celery/worker.log | sed 's/^/    /'
else
    echo -e "${RED}✗${NC}   No se encuentra /var/log/celery/worker.log"
fi
echo ""

if [ -f "/var/log/celery/beat.log" ]; then
    echo -e "${YELLOW}  Últimas 3 líneas de Beat:${NC}"
    tail -3 /var/log/celery/beat.log | sed 's/^/    /'
else
    echo -e "${RED}✗${NC}   No se encuentra /var/log/celery/beat.log"
fi
echo ""

# 5. Verificar tareas programadas
echo "5. TAREAS PROGRAMADAS (Django Admin)"
if command -v python3 &> /dev/null; then
    cd "$(dirname "$0")/.." || exit
    if [ -f "manage.py" ]; then
        echo -e "${YELLOW}  Verificando en base de datos...${NC}"
        python3 manage.py shell -c "
from django_celery_beat.models import PeriodicTask
tasks = PeriodicTask.objects.filter(enabled=True)
if tasks.exists():
    print('    Tareas activas:')
    for task in tasks:
        status = '✓' if task.enabled else '✗'
        print(f'    [{status}] {task.name} - {task.crontab}')
else:
    print('    ⚠ No hay tareas programadas activas')
" 2>/dev/null || echo -e "${RED}✗${NC}   Error al consultar base de datos"
    else
        echo -e "${YELLOW}⚠${NC}   No se encuentra manage.py (ejecuta desde raíz del proyecto)"
    fi
else
    echo -e "${YELLOW}⚠${NC}   Python3 no disponible"
fi
echo ""

# 6. Resumen
echo "========================================"
echo "  RESUMEN"
echo "========================================"

# Contar servicios activos
active_count=0
total_services=3

systemctl is-active --quiet redis-server && ((active_count++))
systemctl is-active --quiet celery-worker && ((active_count++))
systemctl is-active --quiet celery-beat && ((active_count++))

if [ $active_count -eq $total_services ]; then
    echo -e "${GREEN}ESTADO: TODOS LOS SERVICIOS ACTIVOS ($active_count/$total_services)${NC}"
    exit 0
elif [ $active_count -gt 0 ]; then
    echo -e "${YELLOW}ESTADO: ALGUNOS SERVICIOS INACTIVOS ($active_count/$total_services)${NC}"
    exit 1
else
    echo -e "${RED}ESTADO: TODOS LOS SERVICIOS INACTIVOS (0/$total_services)${NC}"
    exit 2
fi
