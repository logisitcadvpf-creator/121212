# 📏 Referencia de Tamaños de Tickets para Parking

## 📋 Tamaños Estándares de Tickets Térmicos

### **Ancho del papel (común en parkings):**

| Tamaño | Milímetros | Pulgadas | Puntos (72 dpi) | Uso común |
|--------|------------|----------|------------------|-----------|
| **80mm** | 80mm | 3.15" | 226.77 pt | ✅ **MÁS COMÚN** - Impresoras EPSON, Star |
| 58mm | 58mm | 2.28" | 164.41 pt | Tickets pequeños, recibos |
| 3" | 76.2mm | 3" | 216 pt | Estándar USA |

### **Altura del ticket:**

- **Variable** según contenido (tickets térmicos se cortan automáticamente)
- **Rango típico:** 150mm - 250mm (5.9" - 9.8")
- **Nuestro ticket actual:** ~140mm (400 puntos)

---

## 🎨 Tamaños de Fuente Recomendados (80mm de ancho)

### Para impresoras térmicas 80mm:

| Elemento | Tamaño Fuente | Peso | Notas |
|----------|---------------|------|-------|
| **Título principal** | 9-11 pt | Bold | Nombre del parking |
| **Información importante** | 8-9 pt | Bold | Fecha/hora, N° ticket, patente |
| **Información secundaria** | 7-8 pt | Regular | Dirección, categoría |
| **Texto legal/instrucciones** | 5-6 pt | Regular | Advertencias, términos |
| **QR Code** | 60-80 pt | - | Para escaneo desde 30-40cm |

---

## ✅ Cambios Aplicados en el Sistema

### **Antes:**
```python
ticket_height = 600  # Muy alto
Título: 14 pt  # Muy grande
QR: 100 pt     # Muy grande
```

### **Ahora:**
```python
ticket_height = 400  # Más compacto (~140mm)
Título: 11 pt        # Apropiado
QR: 80 pt            # Legible pero compacto
```

### **Reducciones aplicadas:**

| Elemento | Antes | Ahora | Reducción |
|----------|-------|-------|-----------|
| Altura total | 600 pt | 400 pt | -33% |
| Título "Empresa Demo" | 14 pt | 11 pt | -21% |
| "Bienvenidos a" | 12 pt | 9 pt | -25% |
| Dirección | 9 pt | 7 pt | -22% |
| Fecha/Hora | 9 pt | 8 pt | -11% |
| N° Ticket | 9 pt | 8 pt | -11% |
| Patente | 10 pt | 9 pt | -10% |
| Texto legal | 6 pt | 5 pt | -17% |
| QR Code | 100 pt | 80 pt | -20% |
| URL final | 8 pt | 7 pt | -13% |
| Espaciado vertical | Variable | Reducido | ~-20% |

---

## 🖨️ Métodos de Impresión

### **Método 0: RAW Direct Print** ⭐ RECOMENDADO
- **Ventaja:** No requiere lector PDF, envía directo a la impresora
- **Ideal para:** Impresoras térmicas (EPSON, Star, Bixolon)
- **Velocidad:** Muy rápida

### **Método 1-4: Fallbacks**
- Adobe Reader, SumatraPDF, ShellExecute, PowerShell
- Usados solo si RAW falla

---

## 📐 Cálculo de Dimensiones

### **Conversiones útiles:**

```
1 mm = 2.83465 puntos (72 dpi)
1 pulgada = 72 puntos
1 pulgada = 25.4 mm

80mm = 3.15" = 226.77 puntos
58mm = 2.28" = 164.41 puntos
```

### **Ejemplo de ticket de 140mm:**

```
Altura: 400 puntos = 141.11 mm = 5.56"

Contenido:
- Header (título + dirección): ~40mm
- Info principal (fecha, ticket, patente): ~30mm
- Instrucciones: ~20mm
- QR Code: ~30mm
- Legal + footer: ~20mm
Total: ~140mm ✓
```

---

## 🎯 Recomendaciones Finales

### **Para tickets de parking:**

1. ✅ **Ancho:** 80mm (estándar mundial)
2. ✅ **Fuentes:** 5-11pt (legibles en papel térmico)
3. ✅ **QR:** 60-80pt (escaneable desde 30cm)
4. ✅ **Altura:** 120-180mm (económico en papel)
5. ✅ **Impresión:** Modo RAW directo

### **Ahorro de papel:**

- Ticket antiguo: ~211mm (600pt)
- Ticket nuevo: ~141mm (400pt)
- **Ahorro:** 33% de papel térmico

---

## 📊 Comparación con Tickets Reales

### **Ejemplos de parkings reales:**

| Parking | Ancho | Alto | Observaciones |
|---------|-------|------|---------------|
| McDonald's Drive | 80mm | ~150mm | QR grande, info básica |
| Estacionamiento Centro | 80mm | ~120mm | Solo texto, sin QR |
| Aeropuerto | 80mm | ~180mm | QR + código de barras |
| **Empresa Demo (nuevo)** | 80mm | ~140mm | ✅ Óptimo |

---

## 🔧 Ajustes Adicionales (si es necesario)

### Si el ticket es muy largo:
```python
# En views.py, reducir altura del QR:
qr_size = 60  # En lugar de 80
```

### Si el texto es ilegible:
```python
# Aumentar fuentes críticas:
pdf.setFont("Helvetica-Bold", 10)  # Patente más grande
```

### Si quieres aún más compacto:
```python
ticket_height = 350  # ~124mm
```

---

**Sistema optimizado para impresoras térmicas de 80mm tipo EPSON TM-T20II, Star TSP100, Bixolon SRP-350** ✅
