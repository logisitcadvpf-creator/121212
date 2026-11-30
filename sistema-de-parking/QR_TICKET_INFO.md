# 📱 Sistema de Código QR en Tickets

## 🔍 ¿Qué contiene el QR?

El código QR del ticket contiene **únicamente el número de ticket**.

**Ejemplo:**
```
000123
```

**NO contiene:**
- ❌ URLs
- ❌ Información de la patente
- ❌ Datos del vehículo
- ❌ Ninguna otra información

## 🎯 Flujo de Uso

### 1️⃣ Cuando el Cliente Ingresa:
```
┌─────────────────┐
│  Cliente llega  │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ Se crea ticket  │
│   en sistema    │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Se imprime     │
│   ticket con    │
│   QR: "000123"  │
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ Cliente recibe  │
│   el ticket     │
└─────────────────┘
```

### 2️⃣ Cuando el Cliente Sale:

**Opción A - Escaneo QR:**
```
┌──────────────────┐
│ Empleado escanea │
│   QR del ticket  │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│   Lector QR lee  │
│    "000123"      │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│ Empleado ingresa │
│   000123 en el   │
│   input/modal    │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│  Sistema busca   │
│ ticket N° 000123 │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│   Redirige a     │
│ página de cierre │
└──────────────────┘
```

**Opción B - Búsqueda por Patente:**
```
┌──────────────────┐
│ Empleado ingresa │
│ patente: ABC123  │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│  Sistema busca   │
│ por patente      │
└────────┬─────────┘
         │
         ▼
┌──────────────────┐
│   Redirige a     │
│ página de cierre │
└──────────────────┘
```

## 🖥️ Interface del Sistema

### Modal de Búsqueda

Al abrir el listado de tickets, aparece automáticamente un modal:

```
╔═══════════════════════════════════════╗
║         🔍 Buscar Vehículo            ║
╠═══════════════════════════════════════╣
║                                       ║
║  Patente o N° de Ticket              ║
║  ┌─────────────────────────────────┐ ║
║  │ Ej: ABC123 o 000123            │ ║
║  └─────────────────────────────────┘ ║
║                                       ║
║  💡 Ingrese la patente, N° de ticket ║
║     o escanee el código QR           ║
║                                       ║
║  ┌─────────────────────────────────┐ ║
║  │  ✅ Escaneo QR: El código QR   │ ║
║  │  del ticket contiene el número │ ║
║  │  de ticket. Escanéelo con un   │ ║
║  │  lector y el sistema buscará   │ ║
║  │  automáticamente.              │ ║
║  └─────────────────────────────────┘ ║
║                                       ║
║  ┌─────────────────────────────────┐ ║
║  │      🔍 Buscar Ticket          │ ║
║  └─────────────────────────────────┘ ║
║                                       ║
╚═══════════════════════════════════════╝
```

### Atajo de Teclado

- **Ctrl + Q**: Abre el modal de búsqueda en cualquier momento

## 🔄 Lógica de Búsqueda

El sistema es inteligente y busca automáticamente:

### Si el valor es NUMÉRICO (ej: "000123"):
1. Busca por **número de ticket**
2. Si encuentra el ticket → Redirige a cerrar
3. Si NO encuentra → Muestra mensaje de error

### Si el valor es ALFANUMÉRICO (ej: "ABC123"):
1. Busca por **patente**
2. Si encuentra el ticket → Redirige a cerrar
3. Si NO encuentra → Pregunta si desea crear un nuevo ticket

## 📋 Ejemplo de Uso Real

### Caso 1: Escaneo QR Exitoso

```
Usuario escanea QR → Lee "000123"
      ↓
Usuario ingresa "000123" en el input
      ↓
Sistema busca: Ticket.objects.filter(ticket_number="000123", status="OPEN")
      ↓
✅ Encuentra: Ticket #42 - Patente ABC123
      ↓
Muestra mensaje: "Ticket Encontrado - Ticket N° 000123 - ABC123"
      ↓
Redirige a: /ticket/finish/42
```

### Caso 2: Búsqueda por Patente

```
Usuario ingresa "XYZ789"
      ↓
Sistema detecta: No es numérico, busca por patente
      ↓
Busca: Ticket.objects.filter(license_plate="XYZ789", status="OPEN")
      ↓
✅ Encuentra: Ticket #55 - Patente XYZ789
      ↓
Muestra mensaje: "Ticket Encontrado - Ticket N° 000567 - XYZ789"
      ↓
Redirige a: /ticket/finish/55
```

### Caso 3: Ticket No Encontrado (Número)

```
Usuario escanea QR → Lee "999999"
      ↓
Usuario ingresa "999999"
      ↓
Sistema busca: Ticket.objects.filter(ticket_number="999999", status="OPEN")
      ↓
❌ No encuentra nada
      ↓
Muestra mensaje: "⚠️ No hay un ticket abierto con el número 999999"
      ↓
Muestra modal nuevamente para reintentar
```

### Caso 4: Patente No Encontrada

```
Usuario ingresa "ZZZ999"
      ↓
Sistema busca: Ticket.objects.filter(license_plate="ZZZ999", status="OPEN")
      ↓
❌ No encuentra nada
      ↓
Muestra pregunta: "No hay un ticket abierto para ZZZ999. ¿Desea crear uno nuevo?"
      ↓
Si acepta → Redirige a /ticket/create/?license_plate=ZZZ999
Si cancela → Muestra modal nuevamente
```

## 🛠️ Implementación Técnica

### Backend (Python/Django)

**Archivo:** `apps/ticket/views.py`

```python
class SearchTicketByPlateView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        search_value = request.GET.get('license_plate', '').strip().upper()

        # Buscar por número de ticket si es numérico
        if search_value.isdigit():
            ticket = Ticket.objects.filter(
                ticket_number=search_value,
                status='OPEN'
            ).first()

        # Si no, buscar por patente
        if not ticket:
            ticket = Ticket.objects.filter(
                license_plate=search_value,
                status='OPEN'
            ).first()

        # Retornar resultado...
```

### Frontend (JavaScript)

**Archivo:** `src/js/views/ticket/ticket/index.js`

```javascript
// Detectar si es numérico o patente
const searchValue = input.value.trim();
const isNumeric = searchValue.match(/^\d+$/);

// Buscar en API
const response = await fetch(
    `${SEARCH_TICKET_BY_PLATE_URL}?license_plate=${encodeURIComponent(searchValue)}`
);

// Manejar respuesta diferente según tipo de búsqueda
if (isNumeric) {
    // Búsqueda por número: solo mostrar error
} else {
    // Búsqueda por patente: ofrecer crear nuevo
}
```

### Generación del QR

**Archivo:** `apps/ticket/escpos_printer.py`

```python
def generate_ticket_escpos(ticket):
    # El QR contiene solo el número de ticket
    qr_content = str(ticket.ticket_number)

    ticket_data = {
        'ticket_number': ticket.ticket_number,
        'license_plate': ticket.license_plate or 'SIN PATENTE',
        'entry_time': ticket.entry_time,
        'vehicle_type': ticket.vehicle_type.label,
        'qr_url': qr_content,  # Solo el número
    }

    return ESCPOSTicketGenerator.generate_ticket_escpos(ticket_data)
```

## 🎯 Ventajas de Este Sistema

✅ **Simple:** El QR solo contiene un número, fácil de leer
✅ **Compacto:** Menos información = QR más pequeño y rápido de escanear
✅ **Flexible:** Permite buscar por número O patente
✅ **Offline-first:** No requiere conexión para leer el QR
✅ **Universal:** Cualquier lector QR puede leerlo (no necesita app especial)
✅ **Eficiente:** Búsqueda directa en base de datos por índice
✅ **Seguro:** No expone información sensible en el QR

## 📊 Comparación

| Aspecto | QR con URL | QR con Número ✅ |
|---------|------------|------------------|
| Contenido | `http://domain.com/ticket/finish/123` | `000123` |
| Tamaño QR | Más grande | Más pequeño |
| Velocidad escaneo | Más lento | Más rápido |
| Requiere internet | Al abrir URL | No |
| Requiere login | Sí | Sí (en el sistema) |
| Info expuesta | URL + ID interno | Solo número visible |
| Flexibilidad | Solo abre URL | Busca en sistema |

## 🔐 Seguridad

- ✅ El número de ticket es un identificador público (está impreso en el ticket)
- ✅ Se requiere login en el sistema para buscar/cerrar tickets
- ✅ No se expone el ID interno de la base de datos
- ✅ Los tickets cerrados no aparecen en búsquedas
- ✅ Solo personal autorizado puede acceder al sistema

## 📝 Notas Adicionales

- El número de ticket se genera automáticamente al crear el ticket
- El QR se genera con tamaño 5 (50x50pt) para ser compacto
- El sistema busca solo tickets con `status='OPEN'`
- Los tickets cerrados deben buscarse manualmente en el listado completo
