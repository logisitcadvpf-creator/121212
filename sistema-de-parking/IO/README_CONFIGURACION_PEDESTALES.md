# Configuración de Pedestales - Sistema de Control de Barreras

## 🚧 Problema Resuelto

Cada pedestal ahora **solo responde a comandos destinados a su `device_id` específico**.

Antes: Ambos pedestales abrían sus barreras cuando cualquiera de las dos vistas enviaba un comando.

Ahora: Cada pedestal filtra los comandos por `device_id` y solo ejecuta los que le corresponden.

---

## 📋 Configuración por Pedestal

### 1️⃣ Pedestal de Tickets (Entrada General)

**Ubicación:** PC del pedestal donde se imprimen tickets

**Vista asociada:** `http://localhost:8000/pedestal/`

**Archivo de configuración:** `exa_io_config.json`

```json
{
  "device_id": "PEDESTAL_IO",
  "serial_port": "COM3",
  "serial_baudrate": 9600,
  "redis_host": "192.168.1.100",
  "redis_port": 6379,
  "redis_password": "CAMBIAR_CLAVE",
  "redis_db": 1,
  "relay_count": 3,
  "autoconnect": true
}
```

**Cómo configurar:**

1. Copiar `exa_io_config_PEDESTAL_TICKETS.json` como `exa_io_config.json`
2. Ajustar `serial_port` si es necesario (verificar en Device Manager)
3. Ejecutar: `python exa_io_guif.py`

---

### 2️⃣ Pedestal de Abonados (Entrada RFID)

**Ubicación:** PC del pedestal de entrada de abonados

**Vista asociada:** `http://localhost:8000/entrada-abonados/`

**Archivo de configuración:** `exa_io_config.json`

```json
{
  "device_id": "PEDESTAL_ABONADOS_INGRESO",
  "serial_port": "COM5",
  "serial_baudrate": 9600,
  "redis_host": "192.168.1.100",
  "redis_port": 6379,
  "redis_password": "CAMBIAR_CLAVE",
  "redis_db": 1,
  "relay_count": 3,
  "autoconnect": true
}
```

**Cómo configurar:**

1. Copiar `exa_io_config_PEDESTAL_ABONADOS.json` como `exa_io_config.json`
2. Ajustar `serial_port` si es necesario (verificar en Device Manager)
3. Conectar lector RFID por USB
4. Ejecutar: `python exa_io_guif.py`

---

## 🔧 Cómo funciona el filtrado

### Flujo de comando:

1. **Usuario interactúa** con una vista (pedestal o entrada-abonados)
2. **Django envía comando a Redis** con `device_id` específico:
   ```json
   {
     "command": "OPEN",
     "relay": "R1",
     "device_id": "PEDESTAL_IO" // o "PEDESTAL_ABONADOS_INGRESO"
   }
   ```
3. **Ambos `exa_io_guif.py` reciben el mensaje** (están suscritos al mismo canal)
4. **Cada uno verifica:**
   ```python
   if target_device_id != my_device_id:
       # Ignorar comando, no es para mí
       continue
   ```
5. **Solo el pedestal correcto ejecuta el comando**

### Logs de filtrado:

Si un pedestal recibe un comando para otro, verás en consola:

```
⚠ Comando ignorado (destinado a 'PEDESTAL_ABONADOS_INGRESO', este es 'PEDESTAL_IO')
```

---

## 🧪 Cómo probar

### Probar Pedestal de Tickets:

1. Abrir: `http://localhost:8000/pedestal/`
2. Presionar: "Presionar acá para imprimir ticket"
3. **Verificar:**
   - ✅ Barrera del pedestal de tickets se abre
   - ❌ Barrera del pedestal de abonados NO se abre
   - En consola del pedestal de abonados: "Comando ignorado..."

### Probar Pedestal de Abonados:

1. Abrir: `http://localhost:8000/entrada-abonados/`
2. Acercar tarjeta RFID al lector
3. **Verificar:**
   - ✅ Barrera del pedestal de abonados se abre
   - ❌ Barrera del pedestal de tickets NO se abre
   - En consola del pedestal de tickets: "Comando ignorado..."

---

## 📝 Verificar configuración actual

Para ver qué `device_id` tiene configurado un pedestal:

1. Abrir el archivo `exa_io_config.json` en el pedestal
2. Buscar la línea `"device_id"`
3. Debe ser:
   - `"PEDESTAL_IO"` para pedestal de tickets
   - `"PEDESTAL_ABONADOS_INGRESO"` para pedestal de abonados

---

## 🆘 Troubleshooting

### Ambas barreras siguen abriéndose:

1. **Verificar que ambos pedestales tengan `device_id` diferentes**
2. **Reiniciar ambos `exa_io_guif.py`** después de cambiar configuración
3. **Verificar logs** para ver si hay mensajes de "Comando ignorado"

### Una barrera no abre:

1. Verificar que el `device_id` en `exa_io_config.json` coincida con el esperado
2. Ver logs de Django para confirmar qué `device_id` se está enviando
3. Ver logs de `exa_io_guif.py` para ver si recibe el comando

### ¿Cómo saber qué device_id se está enviando desde Django?

En la consola de Django, busca:

```
✓ Comando de apertura de barrera enviado para ticket T20260109-000123
```

O:

```
✓ Comando de apertura enviado para abonado (RFID: A1B2C3D4E5F6)
```

El código en Django es:

- **Pedestal tickets:** `'device_id': 'PEDESTAL_IO'` (línea 472 de apps/ticket/api/views.py)
- **Pedestal abonados:** `'device_id': 'PEDESTAL_ABONADOS_INGRESO'` (línea 616 de apps/ticket/api/views.py)

---

## 🔐 Seguridad

- Cada pedestal solo ejecuta comandos con su `device_id`
- Si no se especifica `device_id` en el comando, se ignora (por seguridad)
- Los logs registran todos los comandos ignorados para auditoría

---

**Última actualización:** 2026-01-09
**Versión:** 1.1 (con filtrado por device_id)
