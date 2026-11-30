# Sistema de Reinicio Remoto - EXA IO Controller

## Descripción

Sistema para reiniciar remotamente el controlador de barrera (exa_io_guif.py) desde Django usando Redis como mensajería.

## Componentes

### 1. Scripts Python

- **exa_io_guif.py**: Programa principal con listener de comandos de reinicio
- **send_restart_command.py**: Helper para enviar comando de reinicio vía Redis

### 2. Scripts Batch

- **start_exa_io_loop.bat**: Ejecuta el programa en modo auto-reinicio
- **restart_exa_io.bat**: Envía comando de reinicio (se llama desde Django)

### 3. Vista Django

- **RestartExaIOView**: Vista en `/apps/ticket/views.py` que ejecuta `restart_exa_io.bat`

## Cómo Funciona

```
┌──────────┐       ┌──────────┐       ┌──────────┐       ┌──────────────┐
│ Usuario  │──────>│  Django  │──────>│  Redis   │──────>│ exa_io_guif  │
│ Presiona │       │   View   │       │ system:  │       │   Listener   │
│  Botón   │       │          │       │ command  │       │              │
└──────────┘       └──────────┘       └──────────┘       └──────────────┘
                         │                                        │
                         │                                        v
                         │                                  Salir con
                         │                                  código 123
                         │                                        │
                         │                                        v
                         │                              ┌──────────────┐
                         └─────────────────────────────>│ start_exa_io │
                                                        │   _loop.bat  │
                                                        │  Reinicia    │
                                                        │ Automático   │
                                                        └──────────────┘
```

## Instalación y Configuración

### En la PC Remota (192.168.1.101)

1. **Iniciar el programa en modo auto-reinicio**:
   ```batch
   cd C:\Users\rotte\printer\IO
   start_exa_io_loop.bat
   ```

2. **Crear Tarea Programada (Opcional)**:
   - Para que se inicie automáticamente al arrancar Windows
   - Ejecutar: `taskschd.msc`
   - Crear Tarea Básica:
     - Nombre: "EXA IO Controller"
     - Desencadenador: Al iniciar el sistema
     - Acción: Iniciar programa
     - Programa: `C:\Users\rotte\printer\IO\start_exa_io_loop.bat`
     - En "Condiciones": Desmarcar "Iniciar solo si el equipo está conectado a la red eléctrica"

### En Django (192.168.1.100)

1. **Verificar que la vista esté habilitada**:
   - En `/apps/ticket/views.py` línea 1521
   - La clase `RestartExaIOView` debe estar activa

2. **Verificar la URL**:
   - En `/apps/ticket/urls.py`
   - Debe existir: `path('api/restart-exa-io/', RestartExaIOView.as_view())`

3. **Agregar botón en el template** (si no existe):
   ```html
   <button onclick="restartEXAIO()" class="btn btn-warning">
     🔄 Reiniciar Barrera
   </button>

   <script>
   function restartEXAIO() {
     if (!confirm('¿Reiniciar el controlador de barrera?')) return;

     fetch('/ticket/api/restart-exa-io/', {
       method: 'POST',
       headers: {
         'X-CSRFToken': getCookie('csrftoken'),
       }
     })
     .then(res => res.json())
     .then(data => {
       if (data.success) {
         alert('✓ ' + data.message);
       } else {
         alert('❌ ' + data.message);
       }
     })
     .catch(err => alert('❌ Error: ' + err));
   }
   </script>
   ```

## Configuración de Redis

En `exa_io_config.json`:
```json
{
  "device_id": "PEDESTAL_IO",
  "serial_port": "COM6",
  "redis_host": "192.168.1.100",
  "redis_port": 6379,
  "redis_db": 1,
  "redis_password": "CAMBIAR_CLAVE",
  "autoconnect": true
}
```

## Comandos Disponibles

### Canal: `system:command`

```json
{
  "device_id": "PEDESTAL_IO",
  "command": "RESTART"
}
```

### Respuesta: `system:events`

```json
{
  "device_id": "PEDESTAL_IO",
  "status": "restarting",
  "timestamp": "2026-01-10T07:30:00"
}
```

## Pruebas Manuales

### 1. Probar desde línea de comandos (en PC remota):

```batch
cd C:\Users\rotte\printer\IO
restart_exa_io.bat
```

### 2. Probar desde Python:

```python
import redis
import json

r = redis.Redis(
    host='192.168.1.100',
    port=6379,
    db=1,
    password='CAMBIAR_CLAVE',
    decode_responses=True
)

restart_cmd = {
    'device_id': 'PEDESTAL_IO',
    'command': 'RESTART'
}

r.publish('system:command', json.dumps(restart_cmd))
```

### 3. Probar desde Django shell:

```python
from apps.ticket.views import RestartExaIOView
# O ejecutar el .bat directamente:
import subprocess
from pathlib import Path

script_path = Path('C:/Users/Administrador/parking/IO/restart_exa_io.bat')
subprocess.Popen([str(script_path)], shell=True)
```

## Códigos de Salida

- **0**: Salida normal
- **123**: Reinicio solicitado (el loop lo detecta y reinicia automáticamente)
- **Otro**: Error (el loop espera 5 segundos y reinicia)

## Logs

- **exa_io_debug.log**: Log completo del programa
- **stdout**: Mensajes del loop de reinicio

## Troubleshooting

### El reinicio no funciona

1. Verificar que el programa esté corriendo con `start_exa_io_loop.bat`
2. Verificar conexión a Redis:
   ```batch
   python send_restart_command.py
   ```

### El programa no se reinicia automáticamente

1. Verificar que `start_exa_io_loop.bat` esté corriendo
2. No cerrar la ventana del CMD con el loop

### Django no puede ejecutar el .bat

1. Verificar permisos de ejecución
2. Verificar la ruta en `RestartExaIOView`
3. Verificar que Python esté en el PATH del sistema

## Notas de Seguridad

- El comando de reinicio solo afecta al dispositivo especificado por `device_id`
- Se requiere autenticación en Django (LoginRequiredMixin)
- El .bat solo ejecuta Python scripts del mismo directorio
