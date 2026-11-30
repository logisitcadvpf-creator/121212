# ✅ Pruebas del Sistema de Reinicio Remoto

## Estado del Sistema

### ✅ Componentes Activados

1. **Botón en Django** - `/templates/ticket/ticket/index.html`
   - ✅ Visible (eliminada clase `d-none`)
   - ✅ JavaScript completo
   - ✅ Confirmación antes de reiniciar
   - ✅ Feedback visual (spinner, success)

2. **Vista Django** - `RestartExaIOView` en `/apps/ticket/views.py`
   - ✅ Implementada
   - ✅ Envía comando vía Redis a canal `system:command`
   - ✅ Requiere autenticación (LoginRequiredMixin)
   - ✅ Retorna JSON con status

3. **URL Configurada** - `/apps/ticket/urls.py`
   - ✅ `api/restart-exa-io/`
   - ✅ Nombre: `ticket.restart_exa_io`

4. **Script Python** - `exa_io_guif.py`
   - ✅ Listener en canal `system:command`
   - ✅ Detecta comando `RESTART`
   - ✅ Sale con código 123
   - ✅ Modo headless (`--no-gui`)

5. **Scripts Batch**
   - ✅ `start_exa_io_loop.bat` - Loop con auto-reinicio
   - ✅ `restart_exa_io.bat` - Reinicio manual local
   - ✅ Versiones `_REMOTE` para PC remota

## 🧪 Plan de Pruebas

### Prueba 1: Verificar conexión Redis (PC remota)

**En la PC remota (192.168.1.101):**

```bash
cd C:\Users\rotte\printer
python
```

```python
import redis
r = redis.Redis(
    host='192.168.1.100',
    port=6379,
    db=1,
    password='CAMBIAR_CLAVE',
    decode_responses=True
)
r.ping()  # Debe retornar True
```

**Resultado esperado:** `True`

---

### Prueba 2: Iniciar script en modo loop (PC remota)

**En la PC remota:**

```bash
cd C:\Users\rotte\printer
start_exa_io_loop.bat
```

**Resultado esperado:**
```
========================================
EXA IO Controller - Auto Restart Mode
========================================
Directorio: C:\Users\rotte\printer

Activando entorno virtual...
Entorno virtual activado: env

Python encontrado:
Python 3.x.x

Iniciando en 3 segundos...
========================================
[fecha hora] Iniciando EXA IO Controller...
========================================

✓ Configuración cargada desde: exa_io_config.json
  Device ID: PEDESTAL_IO
  Redis: 192.168.1.100:6379/DB1
  Puerto Serial: COM6

🖥️  Modo HEADLESS (sin interfaz gráfica)
  Presioná Ctrl+C para detener

  Autoconectando...
✓ Thread serial_reader iniciado
✓ Escuchando comandos en canal 'barrier:command'
✓ Escuchando comandos de sistema en canal 'system:command'
```

**✅ Verificación:** Debe decir "✓ Escuchando comandos de sistema"

---

### Prueba 3: Reinicio local desde PC remota

**En otra terminal en PC remota:**

```bash
cd C:\Users\rotte\printer
restart_exa_io.bat
```

**Resultado esperado:**
```
========================================
Reinicio remoto de EXA IO Controller
========================================
Fecha: 10/01/2026 ...

Enviando comando de reinicio via Redis...
✓ Comando de reinicio enviado para PEDESTAL_IO
  Redis: 192.168.1.100:6379/DB1

----------------------------------------
Comando de reinicio enviado exitosamente
El proceso se reiniciara automaticamente
----------------------------------------
```

**En la ventana del loop, deberías ver:**
```
🔄 Comando de reinicio recibido para PEDESTAL_IO
   Cerrando script para reinicio...

----------------------------------------
[fecha hora] Proceso finalizado con codigo: 123
MOTIVO: Reinicio solicitado remotamente
Reiniciando en 2 segundos...
----------------------------------------
[fecha hora] Iniciando EXA IO Controller...
```

**✅ Verificación:** El programa debe reiniciarse automáticamente en 2 segundos.

---

### Prueba 4: Reinicio desde Django (servidor)

**En el servidor (192.168.1.100):**

1. Abrir navegador: `http://192.168.1.100:8000/ticket`
2. Buscar el botón amarillo "Reiniciar Barrera" (arriba a la derecha)
3. Click en el botón
4. Confirmar el diálogo

**Resultado esperado en navegador:**
- Botón cambia a "Reiniciando..." con spinner
- Aparece alert: "✓ Controlador de barrera reiniciado exitosamente"
- Botón cambia a verde "Reiniciado" por 3 segundos
- Botón vuelve a estado normal

**Resultado esperado en PC remota (ventana del loop):**
```
🔄 Comando de reinicio recibido para PEDESTAL_IO
   Cerrando script para reinicio...

----------------------------------------
[fecha hora] Proceso finalizado con codigo: 123
MOTIVO: Reinicio solicitado remotamente
Reiniciando en 2 segundos...
```

**✅ Verificación:** El script debe reiniciarse en la PC remota.

---

### Prueba 5: Verificar que funciona después del reinicio

**Después del reinicio, en la PC remota:**

1. Verificar que el log muestre:
   ```
   ✓ Thread serial_reader iniciado
   ✓ Escuchando comandos en canal 'barrier:command'
   ✓ Escuchando comandos de sistema en canal 'system:command'

   🚧 Estado de barrera cambió: UNKNOWN → CLOSED
   ```

2. Verificar que el heartbeat esté funcionando:
   ```
   ✓ Health check OK | Errores escritura: 0
   ```

**✅ Verificación:** El script debe estar completamente funcional tras el reinicio.

---

## 🔍 Debugging

### Si el botón Django no funciona:

**Verificar en consola del navegador (F12):**
```javascript
console.log('URL:', RESTART_EXA_IO_URL);
```
Debe mostrar: `/ticket/api/restart-exa-io/`

**Verificar que el botón existe:**
```javascript
document.getElementById('btnRestartExaIO')
```
No debe ser `null`

### Si el comando no llega a la PC remota:

**Suscribirse al canal Redis (servidor o PC remota):**
```bash
redis-cli -h 192.168.1.100 -p 6379 -a CAMBIAR_CLAVE -n 1
SUBSCRIBE system:command
```

Luego hacer click en el botón Django. Deberías ver:
```
1) "message"
2) "system:command"
3) "{\"device_id\":\"PEDESTAL_IO\",\"command\":\"RESTART\",...}"
```

### Si el script no se reinicia:

1. Verificar que está corriendo con `start_exa_io_loop.bat` (no manualmente)
2. Ver logs en `exa_io_debug.log`
3. Verificar que el listener de sistema esté activo:
   ```
   ✓ Escuchando comandos de sistema en canal 'system:command'
   ```

---

## 📊 Checklist Final

- [ ] Redis accesible desde ambas PCs
- [ ] Script corriendo con `start_exa_io_loop.bat` en PC remota
- [ ] Listener de sistema activo (ver logs)
- [ ] Botón visible en Django
- [ ] Usuario autenticado en Django
- [ ] Reinicio local funciona (`restart_exa_io.bat`)
- [ ] Reinicio desde Django funciona (botón web)
- [ ] Script se reinicia automáticamente
- [ ] Barrera funcional después del reinicio

---

## 🎯 Flujo Completo de Reinicio

```
┌─────────────────────────────────────────────────────────────┐
│ 1. Usuario hace click en botón "Reiniciar Barrera"         │
│    (Django en 192.168.1.100)                                │
└────────────────────┬────────────────────────────────────────┘
                     │
                     v
┌─────────────────────────────────────────────────────────────┐
│ 2. JavaScript envía POST a /ticket/api/restart-exa-io/     │
└────────────────────┬────────────────────────────────────────┘
                     │
                     v
┌─────────────────────────────────────────────────────────────┐
│ 3. RestartExaIOView publica mensaje en Redis               │
│    Canal: system:command                                    │
│    Mensaje: {"device_id":"PEDESTAL_IO","command":"RESTART"}│
└────────────────────┬────────────────────────────────────────┘
                     │
                     v
┌─────────────────────────────────────────────────────────────┐
│ 4. exa_io_guif.py en PC remota (192.168.1.101)            │
│    recibe el mensaje en redis_system_listener()            │
└────────────────────┬────────────────────────────────────────┘
                     │
                     v
┌─────────────────────────────────────────────────────────────┐
│ 5. Script cierra conexiones y sale con código 123          │
│    (os._exit(123))                                          │
└────────────────────┬────────────────────────────────────────┘
                     │
                     v
┌─────────────────────────────────────────────────────────────┐
│ 6. start_exa_io_loop.bat detecta código 123                │
│    → "Reinicio solicitado remotamente"                     │
│    → Espera 2 segundos                                      │
└────────────────────┬────────────────────────────────────────┘
                     │
                     v
┌─────────────────────────────────────────────────────────────┐
│ 7. Loop ejecuta nuevamente: python exa_io_guif.py --no-gui │
│    → Script reinicia completamente                          │
│    → Reconecta a Redis                                      │
│    → Reconecta a Serial                                     │
│    → Vuelve a escuchar comandos                             │
└─────────────────────────────────────────────────────────────┘
```

---

## 📝 Notas Importantes

1. **Siempre usar `start_exa_io_loop.bat`** - Si ejecutas `python exa_io_guif.py` directamente, el reinicio remoto cerrará el programa pero NO lo reiniciará.

2. **No cerrar la ventana del loop** - Mantener abierta la ventana CMD/PowerShell donde corre `start_exa_io_loop.bat`.

3. **Verificar conexión a Redis** - Antes de probar, asegurarse de que ambas PCs pueden llegar a Redis.

4. **Logs útiles**:
   - `exa_io_debug.log` - Log completo del script Python
   - Ventana CMD del loop - Estado del auto-reinicio

5. **Para detener completamente**: Presionar Ctrl+C **dos veces** en la ventana del loop.
