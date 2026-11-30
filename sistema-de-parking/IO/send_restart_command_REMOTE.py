#!/usr/bin/env python
"""
Script helper para enviar comando de reinicio al EXA IO Controller via Redis
VERSIÓN PARA PC REMOTA (C:\Users\rotte\printer)

Usado por restart_exa_io_REMOTE.bat cuando Django solicita un reinicio remoto
"""

import redis
import json
import sys
from pathlib import Path

# Cargar configuración desde exa_io_config.json (en el mismo directorio)
CONFIG_FILE = Path(__file__).parent / "exa_io_config.json"

try:
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        config = json.load(f)
except Exception as e:
    print(f"❌ Error cargando configuración: {e}")
    sys.exit(1)

try:
    # Conectar a Redis
    r = redis.Redis(
        host=config.get('redis_host', 'localhost'),
        port=config.get('redis_port', 6379),
        db=config.get('redis_db', 1),
        password=config.get('redis_password') if config.get('redis_password') else None,
        decode_responses=True
    )

    # Verificar conexión
    r.ping()

    # Enviar comando de reinicio
    device_id = config.get('device_id', 'PEDESTAL_IO')

    restart_command = {
        'device_id': device_id,
        'command': 'RESTART',
        'timestamp': None  # El receptor generará el timestamp
    }

    r.publish('system:command', json.dumps(restart_command))

    print(f"✓ Comando de reinicio enviado para {device_id}")
    print(f"  Redis: {config.get('redis_host')}:{config.get('redis_port')}/DB{config.get('redis_db')}")

    sys.exit(0)

except redis.exceptions.ConnectionError as e:
    print(f"❌ Error conectando a Redis: {e}")
    print(f"   Host: {config.get('redis_host')}:{config.get('redis_port')}")
    sys.exit(1)
except Exception as e:
    print(f"❌ Error enviando comando: {e}")
    sys.exit(1)
