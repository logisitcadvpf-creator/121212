# 🖨️ Sistema de Impresión Automática - Guía Rápida

## ¿Qué es esto?

Un sistema que permite imprimir tickets **automáticamente** en la impresora del cajero cuando se crea un ticket en el sistema web, sin necesidad de descargar el PDF manualmente.

---

## 🏗️ Arquitectura

```
SERVIDOR (Django)          CLIENTE (PC Cajero)
┌─────────────┐            ┌──────────────┐
│  Web App    │────Redis───│ printer_     │
│             │   Pub/Sub  │ client.py    │
│ Crea Ticket │            │              │
│ Genera PDF  │            │ Recibe PDF   │
│ Envía a     │            │ Imprime      │
│ Redis       │            │ Automático   │
└─────────────┘            └──────┬───────┘
                                  │
                                  ▼
                           ┌──────────────┐
                           │  Impresora   │
                           │  Térmica     │
                           └──────────────┘
```

---

## 🚀 Quick Start

### En el Servidor

1. **Ya está listo!** El código ya está integrado en Django.

2. **Configurar `.env` (opcional):**
   ```bash
   AUTO_PRINT_TICKETS=True
   PRINTER_WAIT_CONFIRMATION=False
   ```

### En la PC del Cajero

1. **Copiar archivos a la PC del cajero:**
   ```
   printer_client.py
   printer_config.example.json → printer_config.json
   ```

2. **Instalar dependencias:**
   ```cmd
   pip install redis pywin32
   ```

3. **Editar `printer_config.json`:**
   ```json
   {
       "redis_host": "IP_DEL_SERVIDOR",
       "redis_port": 6379,
       "station_id": "CAJA_01",
       "default_printer": "EPSON TM-T20II"
   }
   ```

4. **Ejecutar el cliente:**
   ```cmd
   python printer_client.py
   ```

5. **Crear un ticket desde Django** → Debería imprimirse automáticamente!

---

## 📚 Documentación Completa

Ver documentación detallada en: **[docs/PRINTER_SETUP.md](docs/PRINTER_SETUP.md)**

Incluye:
- Instalación paso a paso
- Configuración para inicio automático
- Troubleshooting
- Monitoreo y logs
- Seguridad

---

## 🔑 Archivos Importantes

| Archivo | Ubicación | Descripción |
|---------|-----------|-------------|
| `printer_redis_client.py` | `apps/ticket/` | Cliente Redis en Django (envía trabajos) |
| `printer_client.py` | Raíz del proyecto | Cliente que se ejecuta en PC del cajero |
| `printer_config.json` | Junto a `printer_client.py` | Configuración del cliente |
| `PRINTER_SETUP.md` | `docs/` | Documentación completa |

---

## ⚡ Características

- ✅ **Impresión automática** al crear tickets
- ✅ **Sin intervención del usuario**
- ✅ **Soporte múltiples estaciones** (CAJA_01, CAJA_02, etc.)
- ✅ **Compatible con impresoras térmicas** (EPSON, Star, etc.)
- ✅ **Usa infraestructura Redis existente**
- ✅ **Tolerante a fallos** (no bloquea creación de tickets)
- ✅ **Confirmación opcional** de impresión

---

## 🧪 Probar el Sistema

1. **Iniciar el cliente en la PC del cajero:**
   ```cmd
   python printer_client.py
   ```

2. **Desde Django, crear un ticket nuevo**

3. **Verificar:**
   - En consola del cliente verás: `📄 Nuevo trabajo de impresión`
   - La impresora debería imprimir automáticamente

---

## 🔧 Configuración Avanzada

### Deshabilitar Impresión Automática

En `.env` del servidor:
```bash
AUTO_PRINT_TICKETS=False
```

### Esperar Confirmación de Impresión

```bash
PRINTER_WAIT_CONFIRMATION=True
```
⚠️ Hace el sistema más lento pero confirma que se imprimió.

### Múltiples Cajeros

Cada cajero debe tener su propio `station_id`:
```json
// CAJA 1
{"station_id": "CAJA_01"}

// CAJA 2
{"station_id": "CAJA_02"}
```

Para enviar a una caja específica desde Django, modificar:
```python
printer_client.send_print_job(
    pdf_data=pdf_data,
    station_id="CAJA_01"  # Específico
)
```

---

## ❓ FAQ

**¿Funciona sin conexión a internet?**
✅ Sí, solo necesita red local (LAN) para conectarse a Redis.

**¿Qué pasa si la impresora está apagada?**
⚠️ El trabajo se pierde. El cajero puede reimprimir desde la interfaz web.

**¿Funciona en Linux?**
✅ Sí, usa el comando `lp` estándar de CUPS.

**¿Puedo usar impresoras que no sean térmicas?**
✅ Sí, funciona con cualquier impresora instalada en el sistema.

**¿Consume muchos recursos?**
✅ No, el cliente es muy liviano (<10 MB RAM).

---

## 📞 Soporte

Ver documentación completa: **[docs/PRINTER_SETUP.md](docs/PRINTER_SETUP.md)**

---

**Sistema:** Parking Management v1.0
**Módulo:** Impresión Automática
**Fecha:** 2025-01-25
