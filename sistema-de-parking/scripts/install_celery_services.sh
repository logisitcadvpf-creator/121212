#!/bin/bash
# Script para instalar servicios systemd de Celery en produccion Linux

set -e  # Salir si hay error

echo "========================================"
echo "  INSTALACION DE SERVICIOS CELERY"
echo "========================================"
echo ""

# Verificar que se ejecuta como root
if [ "$EUID" -ne 0 ]; then
    echo "ERROR: Este script debe ejecutarse como root (sudo)"
    exit 1
fi

# Detectar directorio del proyecto
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

echo "Directorio del proyecto: $PROJECT_DIR"
echo ""

# Preguntar por configuración
read -p "Usuario que ejecutará Celery [www-data]: " CELERY_USER
CELERY_USER=${CELERY_USER:-www-data}

read -p "Grupo que ejecutará Celery [www-data]: " CELERY_GROUP
CELERY_GROUP=${CELERY_GROUP:-www-data}

read -p "Ruta del virtualenv [$PROJECT_DIR/env]: " VENV_PATH
VENV_PATH=${VENV_PATH:-$PROJECT_DIR/env}

# Verificar que el virtualenv existe
if [ ! -f "$VENV_PATH/bin/celery" ]; then
    echo "ERROR: No se encuentra celery en $VENV_PATH/bin/celery"
    echo "Asegúrate de tener el virtualenv instalado con las dependencias"
    exit 1
fi

echo ""
echo "Configuración:"
echo "  Usuario: $CELERY_USER"
echo "  Grupo: $CELERY_GROUP"
echo "  Proyecto: $PROJECT_DIR"
echo "  Virtualenv: $VENV_PATH"
echo ""

read -p "¿Continuar con la instalación? (s/n): " CONFIRM
if [ "$CONFIRM" != "s" ]; then
    echo "Instalación cancelada"
    exit 0
fi

echo ""
echo "[1/6] Creando directorios..."
mkdir -p /var/log/celery
mkdir -p /var/run/celery
chown -R $CELERY_USER:$CELERY_GROUP /var/log/celery
chown -R $CELERY_USER:$CELERY_GROUP /var/run/celery
echo "✓ Directorios creados"

echo ""
echo "[2/6] Creando servicio celery-worker..."
cat > /etc/systemd/system/celery-worker.service << EOF
[Unit]
Description=Celery Worker for Parking System
After=network.target redis-server.service postgresql.service

[Service]
Type=forking
User=$CELERY_USER
Group=$CELERY_GROUP
WorkingDirectory=$PROJECT_DIR
Environment="PATH=$VENV_PATH/bin"
ExecStart=$VENV_PATH/bin/celery -A core worker \\
    --loglevel=info \\
    --logfile=/var/log/celery/worker.log \\
    --pidfile=/var/run/celery/worker.pid \\
    --detach

ExecStop=$VENV_PATH/bin/celery -A core control shutdown
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
echo "✓ Servicio celery-worker creado"

echo ""
echo "[3/6] Creando servicio celery-beat..."
cat > /etc/systemd/system/celery-beat.service << EOF
[Unit]
Description=Celery Beat Scheduler for Parking System
After=network.target redis-server.service postgresql.service

[Service]
Type=simple
User=$CELERY_USER
Group=$CELERY_GROUP
WorkingDirectory=$PROJECT_DIR
Environment="PATH=$VENV_PATH/bin"
ExecStart=$VENV_PATH/bin/celery -A core beat \\
    --loglevel=info \\
    --logfile=/var/log/celery/beat.log \\
    --pidfile=/var/run/celery/beat.pid \\
    --scheduler django_celery_beat.schedulers:DatabaseScheduler

Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
echo "✓ Servicio celery-beat creado"

echo ""
echo "[4/6] Configurando rotación de logs..."
cat > /etc/logrotate.d/celery << EOF
/var/log/celery/*.log {
    daily
    rotate 14
    compress
    delaycompress
    notifempty
    create 0644 $CELERY_USER $CELERY_GROUP
    sharedscripts
    postrotate
        systemctl reload celery-worker > /dev/null 2>&1 || true
        systemctl reload celery-beat > /dev/null 2>&1 || true
    endscript
}
EOF
echo "✓ Rotación de logs configurada"

echo ""
echo "[5/6] Recargando systemd..."
systemctl daemon-reload
echo "✓ Systemd recargado"

echo ""
echo "[6/6] Habilitando servicios..."
systemctl enable celery-worker
systemctl enable celery-beat
echo "✓ Servicios habilitados para inicio automático"

echo ""
echo "========================================"
echo "  INSTALACION COMPLETADA"
echo "========================================"
echo ""
echo "Para iniciar los servicios:"
echo "  sudo systemctl start celery-worker"
echo "  sudo systemctl start celery-beat"
echo ""
echo "Para verificar estado:"
echo "  sudo systemctl status celery-worker"
echo "  sudo systemctl status celery-beat"
echo ""
echo "Para ver logs:"
echo "  sudo tail -f /var/log/celery/worker.log"
echo "  sudo tail -f /var/log/celery/beat.log"
echo ""
echo "Script de verificación:"
echo "  $SCRIPT_DIR/check_celery.sh"
echo ""
