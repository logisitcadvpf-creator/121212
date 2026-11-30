#!/bin/bash
# Script para gestionar servicios de Celery en produccion

# Colores
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Función para mostrar uso
show_usage() {
    echo "Uso: $0 {start|stop|restart|status|logs|enable|disable}"
    echo ""
    echo "Comandos:"
    echo "  start      - Inicia Worker y Beat"
    echo "  stop       - Detiene Worker y Beat"
    echo "  restart    - Reinicia Worker y Beat"
    echo "  status     - Muestra estado de servicios"
    echo "  logs       - Muestra logs en tiempo real"
    echo "  enable     - Habilita inicio automático"
    echo "  disable    - Deshabilita inicio automático"
    echo ""
    exit 1
}

# Verificar que se ejecuta como root para comandos que lo requieren
check_root() {
    if [ "$EUID" -ne 0 ] && [ "$1" != "status" ] && [ "$1" != "logs" ]; then
        echo -e "${RED}ERROR: Este comando requiere privilegios de root${NC}"
        echo "Ejecuta: sudo $0 $1"
        exit 1
    fi
}

# Función para mostrar estado
show_status() {
    echo "========================================"
    echo "  ESTADO DE SERVICIOS CELERY"
    echo "========================================"
    echo ""

    echo -e "${BLUE}Redis:${NC}"
    systemctl status redis-server --no-pager -l || echo -e "${RED}Redis no encontrado${NC}"
    echo ""

    echo -e "${BLUE}Celery Worker:${NC}"
    systemctl status celery-worker --no-pager -l || echo -e "${RED}Worker no encontrado${NC}"
    echo ""

    echo -e "${BLUE}Celery Beat:${NC}"
    systemctl status celery-beat --no-pager -l || echo -e "${RED}Beat no encontrado${NC}"
}

# Función para mostrar logs
show_logs() {
    echo "========================================"
    echo "  LOGS DE CELERY (Ctrl+C para salir)"
    echo "========================================"
    echo ""
    echo -e "${YELLOW}Mostrando logs en tiempo real...${NC}"
    echo ""

    # Mostrar logs de ambos archivos
    tail -f /var/log/celery/worker.log /var/log/celery/beat.log
}

# Función para iniciar servicios
start_services() {
    echo "========================================"
    echo "  INICIANDO SERVICIOS CELERY"
    echo "========================================"
    echo ""

    echo -n "Iniciando Redis... "
    systemctl start redis-server && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Iniciando Celery Worker... "
    systemctl start celery-worker && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Iniciando Celery Beat... "
    systemctl start celery-beat && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo ""
    echo -e "${GREEN}Servicios iniciados${NC}"
    echo ""
    echo "Verifica el estado con: $0 status"
}

# Función para detener servicios
stop_services() {
    echo "========================================"
    echo "  DETENIENDO SERVICIOS CELERY"
    echo "========================================"
    echo ""

    echo -n "Deteniendo Celery Beat... "
    systemctl stop celery-beat && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Deteniendo Celery Worker... "
    systemctl stop celery-worker && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo ""
    echo -e "${YELLOW}Redis sigue corriendo (usado por otras apps)${NC}"
    echo "Para detener Redis: sudo systemctl stop redis-server"
    echo ""
    echo -e "${GREEN}Servicios detenidos${NC}"
}

# Función para reiniciar servicios
restart_services() {
    echo "========================================"
    echo "  REINICIANDO SERVICIOS CELERY"
    echo "========================================"
    echo ""

    echo -n "Reiniciando Celery Worker... "
    systemctl restart celery-worker && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Reiniciando Celery Beat... "
    systemctl restart celery-beat && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo ""
    echo -e "${GREEN}Servicios reiniciados${NC}"
    echo ""
    echo "Verifica el estado con: $0 status"
}

# Función para habilitar inicio automático
enable_services() {
    echo "========================================"
    echo "  HABILITANDO INICIO AUTOMATICO"
    echo "========================================"
    echo ""

    echo -n "Habilitando Redis... "
    systemctl enable redis-server && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Habilitando Celery Worker... "
    systemctl enable celery-worker && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Habilitando Celery Beat... "
    systemctl enable celery-beat && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo ""
    echo -e "${GREEN}Servicios habilitados para inicio automático${NC}"
}

# Función para deshabilitar inicio automático
disable_services() {
    echo "========================================"
    echo "  DESHABILITANDO INICIO AUTOMATICO"
    echo "========================================"
    echo ""

    echo -n "Deshabilitando Celery Worker... "
    systemctl disable celery-worker && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo -n "Deshabilitando Celery Beat... "
    systemctl disable celery-beat && echo -e "${GREEN}OK${NC}" || echo -e "${RED}ERROR${NC}"

    echo ""
    echo -e "${YELLOW}Redis no fue deshabilitado (usado por otras apps)${NC}"
    echo ""
    echo -e "${GREEN}Servicios deshabilitados${NC}"
}

# Main
case "$1" in
    start)
        check_root "$1"
        start_services
        ;;
    stop)
        check_root "$1"
        stop_services
        ;;
    restart)
        check_root "$1"
        restart_services
        ;;
    status)
        show_status
        ;;
    logs)
        show_logs
        ;;
    enable)
        check_root "$1"
        enable_services
        ;;
    disable)
        check_root "$1"
        disable_services
        ;;
    *)
        show_usage
        ;;
esac

exit 0
