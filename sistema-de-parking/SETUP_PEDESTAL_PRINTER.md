# Configuración de Impresora en Pedestal

## Problema Identificado

El pedestal NO estaba imprimiendo porque el `printer_client.py` estaba configurado con un `station_id` incorrecto.

### Arquitectura del Sistema

```
┌─────────────────┐         ┌──────────────┐         ┌─────────────────┐
│  Django Server  │────────>│    Redis     │<────────│ printer_client  │
│                 │  Publica│              │ Escucha │    (Pedestal)   │
│ station_id =    │         │  Channel:    │         │ station_id =    │
│ 'PEDESTAL'      │         │ printer:     │         │ 'PEDESTAL'      │
└─────────────────┘         │ print:       │         └─────────────────┘
                            │ request:     │
                            │ PEDESTAL     │
                            └──────────────┘
```

### Diferencias Caja vs Pedestal

| Aspecto | CAJA | PEDESTAL |
|---------|------|----------|
| **Código Django** | `station_id = request.session.get('station_id', 'CAJA_01')` | `station_id = 'PEDESTAL'` |
| **Canal Redis** | `printer:print:request:CAJA_01` | `printer:print:request:PEDESTAL` |
| **Config requerida** | `printer_config.json` con `"station_id": "CAJA_01"` | `printer_config_pedestal.json` con `"station_id": "PEDESTAL"` |
| **Vista** | `apps/ticket/views.py:329` | `apps/ticket/api/views.py:420` |

## Solución

### 1. En la PC del Pedestal

1. **Copiar el archivo de configuración específico del pedestal:**
   ```
   printer_config_pedestal.json
   ```

2. **Renombrarlo a `printer_config.json` en la PC del pedestal**

3. **Verificar configuración:**
   ```json
   {
       "redis_host": "192.168.1.100",
       "redis_port": 6379,
       "redis_password": "CAMBIAR_CLAVE",
       "redis_db": 1,
       "station_id": "PEDESTAL",    ← DEBE SER "PEDESTAL"
       "default_printer": null,
       "auto_cut": true,
       "copies": 1
   }
   ```

4. **Reiniciar el `printer_client.py` en el pedestal:**
   - Detener el cliente actual (Ctrl+C)
   - Iniciar nuevamente: `python printer_client.py`
   - Verificar en consola que diga:
     ```
     ✓ Cliente de impresión inicializado
       Estación: PEDESTAL           ← DEBE DECIR "PEDESTAL"
       Redis: 192.168.1.100:6379
     ```

### 2. En la PC de Caja (No cambiar, ya funciona)

La configuración actual en `printer_config.json`:
```json
{
    "station_id": "CAJA_01"    ← Correcto para caja
}
```

## Verificación

### Desde el servidor Django

Monitorear que se envíen trabajos correctamente:

```bash
# En la consola donde corre el servidor Django
# Deberías ver al crear un ticket desde el pedestal:
✓ Ticket XXXX enviado a PEDESTAL
```

### Desde la PC del Pedestal

En la consola donde corre `printer_client.py`:

```
📄 Nuevo trabajo de impresión:
   Job ID: uuid-aqui
   Modo: ESCPOS
   Ticket: XXXX
   Copias: 1
   ✓ Impreso correctamente
```

### Revisar Redis

Si tienes acceso a Redis CLI:

```bash
# Conectar a Redis
redis-cli -h 192.168.1.100 -p 6379 -a CAMBIAR_CLAVE -n 1

# Monitorear canales
SUBSCRIBE printer:print:request:PEDESTAL

# O ver todos los canales
PSUBSCRIBE printer:*
```

## Troubleshooting

### El pedestal sigue sin imprimir

1. **Verificar que el `printer_client.py` esté corriendo:**
   - Debe haber una consola abierta en la PC del pedestal
   - Debe decir "Estación: PEDESTAL"

2. **Verificar heartbeat en Django:**
   - Ir a Settings > Hardware en el panel Django
   - Debe aparecer el dispositivo "PEDESTAL" como online

3. **Verificar conexión Redis:**
   - El printer_client debe conectarse a: `192.168.1.100:6379`
   - Con password: `CAMBIAR_CLAVE`
   - Base de datos: `1`

4. **Verificar impresora física:**
   - Que esté encendida
   - Que tenga papel
   - Que esté instalada en Windows

### Error de conexión Redis

Si aparece "ERROR DE CONEXIÓN A REDIS":
- Verificar que Redis esté corriendo en el servidor
- Verificar firewall (puerto 6379)
- Verificar IP correcta (192.168.1.100)

## Archivos Importantes

- **Configuración Pedestal:** `printer_config_pedestal.json` (en repo)
- **Configuración Caja:** `printer_config.json` (en repo)
- **Cliente de impresión:** `printer_client.py`
- **Vista API Pedestal:** `apps/ticket/api/views.py:420`
- **Vista Web Caja:** `apps/ticket/views.py:329`

## Próximos Pasos

Una vez que el pedestal esté imprimiendo correctamente:

1. Documentar la configuración real de la impresora en el pedestal
2. Agregar el nombre de impresora específico en `default_printer` si es necesario
3. Monitorear logs para asegurar que todo funcione correctamente
