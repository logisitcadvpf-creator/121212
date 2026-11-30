# Integración AFIP/ARCA — Facturación Electrónica

Sistema de parking Django — documentación técnica completa de la integración con WSAA + WSFE.

---

## Índice

1. [Arquitectura general](#arquitectura-general)
2. [Variables de entorno (.env)](#variables-de-entorno)
3. [Modelo de datos](#modelo-de-datos)
4. [Backend — Servicio AFIP](#backend--servicio-afip)
5. [Backend — Serializer](#backend--serializer)
6. [Backend — Vista API](#backend--vista-api)
7. [Backend — ESC/POS](#backend--escpos)
8. [Backend — PDF](#backend--pdf)
9. [Frontend — Modal aside (billing)](#frontend--modal-aside)
10. [Frontend — Cierre de ticket (finish)](#frontend--cierre-de-ticket)
11. [Modo Mock](#modo-mock)
12. [Certificados producción](#certificados-producción)
13. [Errores conocidos y soluciones](#errores-conocidos-y-soluciones)

---

## Arquitectura general

```
Frontend (Bootstrap 5 / jQuery / Webpack)
    │
    ├── src/js/views/billing/aside.js     → Modal "Crear comprobante" (desde billetería)
    └── src/js/views/ticket/ticket/finish.js → Toggle comprobante al cerrar ticket
                │
                │ POST /api/billing/
                ▼
apps/billing/views.py  (FacturaListCreateView)
    │
    ├── apps/billing/serializers.py       → Validación + normalización doc_tipo/doc_nro
    ├── apps/billing/afip_service.py      → WSAA auth + WSFE solicitar_cae()
    ├── apps/billing/models.py            → Modelo Factura (PostgreSQL)
    ├── apps/billing/escpos_invoice.py    → Impresión térmica ESC/POS
    └── apps/billing/views.py             → PDF (ReportLab 80mm)
```

**Flujo de una emisión:**
1. Frontend valida datos localmente y hace POST a `/api/billing/`
2. Serializer normaliza (ej: doc_nro vacío → doc_tipo=99)
3. `AFIPService.solicitar_cae()` → si MOCK=True retorna CAE ficticio, sino:
   - Renueva TA (Token/Sign) si venció (válido 12h)
   - Consulta último número (`FECompUltimoAutorizado`)
   - Envía `FECAESolicitar` con SOAP/XML
   - Parsea respuesta → retorna `{number, cae, cae_expiry}`
4. Se guarda `Factura` en DB (con o sin CAE)
5. Si hay CAE y `skip_print=False` → envía ESC/POS por Redis pub/sub a impresora
6. Respuesta JSON al frontend → SweetAlert de éxito/error

---

## Variables de entorno

Archivo: `.env` (raíz del proyecto)

```env
# ── AFIP ──────────────────────────────────────────────────────────
# True = modo mock (CAE ficticio, sin certificados). False = AFIP real.
AFIP_MOCK=True

# CUIT del emisor (con guiones, se normaliza internamente)
AFIP_CUIT=20-11111111-2

# Punto de venta habilitado en AFIP como tipo RECE (NO fiscal printer)
AFIP_PV=6

# Ambiente: 'homo' (homologación) o 'prod' (producción)
AFIP_ENV=prod

# Rutas a certificados (relativas al directorio del proyecto)
AFIP_CERT_PATH=afip/certs/certificado.prod.crt
AFIP_KEY_PATH=afip/certs/clave.prod.pem
AFIP_TA_PATH=afip/ta.prod.xml

# ── Datos del emisor (header del comprobante) ──────────────────────
BILLING_COMPANY_NAME=EMPRESA DEMO
BILLING_OWNER_NAME=TITULAR DEMO
BILLING_ING_BRUTOS=000000-00
BILLING_ADDRESS=CALLE 123 - CP.1000
BILLING_CITY=C.A.B.A.
BILLING_START_DATE=01/01/2020
BILLING_IVA_CONDITION=IVA RESPONSABLE INSCRIPTO
```

**Configuración en `settings.py`** (cargada desde `.env` via `environ`):

```python
AFIP_MOCK      = env.bool('AFIP_MOCK', default=False)
AFIP_CUIT      = env('AFIP_CUIT', default='')
AFIP_PV        = env.int('AFIP_PV', default=1)
AFIP_ENV       = env('AFIP_ENV', default='homo')
AFIP_CERT_PATH = env('AFIP_CERT_PATH', default='afip/certs/certificado.crt')
AFIP_KEY_PATH  = env('AFIP_KEY_PATH',  default='afip/certs/clave.privada.pem')
AFIP_TA_PATH   = env('AFIP_TA_PATH',   default='afip/ta.xml')
AUTO_PRINT_TICKETS = env.bool('AUTO_PRINT_TICKETS', default=True)
```

---

## Modelo de datos

Archivo: `apps/billing/models.py`

```python
CBTE_TIPO_CHOICES = [
    (6, 'FACTURA B (Consumidor Final)'),
    (1, 'FACTURA A (Resp. Inscripto)'),
]

DOC_TIPO_CHOICES = [
    (99, 'Sin identificar / Consumidor Final'),
    (80, 'CUIT'),
    (86, 'CUIL'),
    (96, 'DNI'),
    (87, 'CDI'),
]

class Factura(models.Model):
    ticket        = FK('ticket.Ticket', null=True)   # ticket de parking (opcional)
    cbte_tipo     = IntegerField(choices=...)         # 6=Fact.B / 1=Fact.A
    pv            = IntegerField()                    # Punto de venta (desde .env)
    number        = IntegerField()                    # Nro autorizado por AFIP
    doc_tipo      = IntegerField(default=99)
    doc_nro       = CharField(default='0')
    customer_name = CharField(blank=True)
    total         = DecimalField(12,2)
    imp_neto      = DecimalField(12,2)
    imp_iva       = DecimalField(12,2, default=0)
    payment_method= CharField(choices=PAYMENT_METHOD_CHOICES)
    items         = JSONField(default=list)           # [{"description": str, "amount": str}]
    cae           = CharField(blank=True)             # 14 dígitos
    cae_expiry    = DateField(null=True)
    afip_error    = TextField(blank=True)             # guardado aunque falle
    date          = DateTimeField(auto_now_add=True)
    cashier       = FK(User)
    station_id    = CharField(default='CAJA_01')
```

**Índices:** `date`, `(cbte_tipo, pv, number)`, `cae`

---

## Backend — Servicio AFIP

Archivo: `apps/billing/afip_service.py`

### Clases y funciones principales

| Elemento | Descripción |
|---|---|
| `_LegacySSLAdapter` | HTTPAdapter con SSL SECLEVEL=1 para compatibilidad con servidores AFIP (DH keys chicos) |
| `AFIPAuthError` | Exception WSAA |
| `AFIPRequestError` | Exception WSFE |
| `_mock_cae(cbte_tipo, pv)` | Genera CAE ficticio (14 dígitos random) + número consecutivo en memoria |
| `AFIPService.__init__()` | Lee settings, determina URLs prod/homo |
| `_ta_valido()` | Parsea `ta.xml` y verifica `expirationTime` |
| `_create_login_ticket()` | Genera XML de login con `uniqueId`, `generationTime`, `expirationTime` |
| `_sign_ticket(xml)` | Firma XML con cert+key usando PKCS7/SHA256 (cryptography lib) |
| `_call_wsaa(signed_cms)` | POST SOAP a WSAA, retorna TA en base64 |
| `_guardar_ta(xml_b64)` | Decodifica y guarda `ta.xml` |
| `_get_token_sign()` | Renueva TA si vencido, retorna `(token, sign)` |
| `get_last_cbte(cbte_tipo, pv)` | Llama `FECompUltimoAutorizado` → int |
| `solicitar_cae(...)` | Flujo completo: auth → last+1 → `FECAESolicitar` → `{number, cae, cae_expiry}` |
| `build_afip_qr_url(...)` | Genera URL QR AFIP (`https://www.afip.gob.ar/fe/qr/?p=<base64>`) |

### URLs WSAA / WSFE

| Ambiente | WSAA | WSFE |
|---|---|---|
| `prod` | `https://wsaa.afip.gov.ar/ws/services/LoginCms` | `https://servicios1.afip.gov.ar/wsfev1/service.asmx` |
| `homo` | `https://wsaahomo.afip.gov.ar/ws/services/LoginCms` | `https://wswhomo.afip.gov.ar/wsfev1/service.asmx` |

### Parámetros de `solicitar_cae()`

```python
solicitar_cae(
    cbte_tipo: int,      # 6=Fact.B, 1=Fact.A
    pv: int,             # Punto de venta (RECE)
    doc_tipo: int,       # 99=CF, 80=CUIT, 86=CUIL, 96=DNI
    doc_nro: str,        # '0' para consumidor final
    imp_total: Decimal,  # Total facturado
    imp_neto: Decimal,   # Base imponible (= total en monotributo)
    imp_iva: Decimal,    # IVA (= 0.00 en monotributo)
    fecha: str,          # 'YYYYMMDD'
    concepto: int = 1,   # 1=Productos, 2=Servicios, 3=Ambos
    iva_id: int = 5,     # 3=0% 4=10.5% 5=21% 6=27%
)
```

### Reglas AFIP importantes

- **IVA array obligatorio** cuando `ImpNeto > 0`: se incluye `AlicIva` con `Id`, `BaseImp`, `Importe`
- **IVA exento** (`iva_exento=True`): `imp_iva = 0.00`, `imp_neto = 0.00`, `imp_op_ex = total`, sin nodo `Iva`. Las Facturas A y B no exentas siempre declaran neto + IVA 21% discriminado (`iva_id = 5`)
- **CondicionIVAReceptorId**: `1` (Resp. Inscripto) si `doc_tipo == 80`, sino `5` (Consumidor Final)
- **DocTipo=99 con DocNro=0**: única combinación válida para consumidor final sin identificar
- **PV debe ser tipo RECE**: no sirven los PV de impresora fiscal (tipo distinto)
- **CbteTipo 6 y 1** son los únicos válidos en WSFE (83 y 11 son solo para impresoras fiscales)

---

## Backend — Serializer

Archivo: `apps/billing/serializers.py`

### Campos de `FacturaCreateSerializer`

| Campo | Tipo | Default | Notas |
|---|---|---|---|
| `cbte_tipo` | ChoiceField | 6 | Solo 6 (B) o 1 (A) |
| `doc_tipo` | ChoiceField | 99 | 99/80/86/96/87 |
| `doc_nro` | CharField | '0' | Se normaliza si vacío |
| `customer_name` | CharField | '' | Opcional |
| `items` | List | — | Mínimo 1 ítem requerido |
| `total` | Decimal | — | |
| `imp_neto` | Decimal | — | |
| `imp_iva` | Decimal | 0 | |
| `payment_method` | ChoiceField | 'EFECTIVO' | |
| `ticket_id` | Integer | null | FK opcional a Ticket |
| `station_id` | CharField | 'CAJA_01' | |
| `skip_print` | Boolean | False | True = no imprime |

### Validaciones clave

```python
# Factura A requiere CUIT obligatorio
if cbte_tipo == 1:
    if doc_tipo != 80: raise ValidationError(...)
    if not doc_nro or doc_nro == '0': raise ValidationError(...)

# Sin número → forzar consumidor final (AFIP error [10015] si no)
if not doc_nro or doc_nro == '0':
    data['doc_tipo'] = 99
    data['doc_nro'] = '0'
```

---

## Backend — Vista API

Archivo: `apps/billing/views.py`

### Endpoints

| Método | URL | Vista | Descripción |
|---|---|---|---|
| `POST` | `/api/billing/` | `FacturaListCreateView` | Crear factura (AFIP + DB + print) |
| `GET` | `/api/billing/` | `FacturaListCreateView` | Listar facturas paginadas |
| `GET` | `/api/billing/{id}/` | `FacturaDetailView` | Detalle factura |
| `POST` | `/api/billing/{id}/reprint/` | `FacturaReprintView` | Reimprimir factura existente |
| `GET` | `/billing/` | `BillingIndexView` | Vista HTML listado |
| `GET` | `/billing/datatables/` | `BillingDataTablesView` | DataTables JSON |
| `GET` | `/billing/{id}/pdf/` | `FacturaPDFView` | Descargar PDF |

### Flujo POST `/api/billing/`

```python
1. serializer.is_valid()
2. Resuelve ticket_id → Ticket (si viene)
3. fecha_afip = now_local.strftime('%Y%m%d')
4. afip.solicitar_cae(...) → {number, cae, cae_expiry}
   - En caso de error: guarda factura con cae='' y afip_error=str(e)
5. Factura.objects.create(...)
6. if cae and not skip_print and AUTO_PRINT_TICKETS:
       generate_invoice_escpos(factura) → Redis → impresora
7. return FacturaSerializer(factura).data + printed + afip_error_detail
   - HTTP 201 si ok, 207 si hubo error AFIP
```

### Condición de impresión

```python
if cae and not data.get('skip_print', False) and getattr(settings, 'AUTO_PRINT_TICKETS', True):
    # enviar a impresora
```

---

## Backend — ESC/POS

Archivo: `apps/billing/escpos_invoice.py`

Genera bytes ESC/POS para impresora térmica de 80mm.

### Función principal

```python
generate_invoice_escpos(factura: Factura) -> bytes
```

Convierte el objeto `Factura` Django en `invoice_data` dict y llama a `ESCPOSInvoiceGenerator.generate()`.

### Estructura del ticket impreso

```
[INIT][FONT_B][LINE_SPACING]
[CENTER] NOMBRE EMPRESA (doble ancho)
         PROPIETARIO
         CUIT Nro.: XX-XXXXXXXX-X
         Ing. Brutos XXXXXX
         Dirección
         Ciudad
         Inicio de Actividades
         IVA RESPONSABLE INSCRIPTO
         A CONSUMIDOR FINAL / RESPONSABLE INSCRIPTO
         [Nombre + Doc si identificado]
--------------------------------
[CENTER] Cód. 006 - FACTURA B
         P.V. Nro. 00006 - Nro. T. 00000001
[LEFT]   Fecha DD/MM/YYYY         Hora HH:MM:SS
--------------------------------
         HORAS              $X.XXX,XX
--------------------------------
BOLD     TOTAL              $X.XXX,XX
--------------------------------
         RECIBI(MOS)
         EFECTIVO           $X.XXX,XX
--------------------------------
         147 TEL GRATUITO CABA AREA
         DE DEFENSA Y PROT. AL CONS.
                              CAJERO
[QR AFIP nativo ESC/POS size=6]
         86183844912327   V: 1.00
         www.rottec.ar
[CUT]
```

### QR nativo ESC/POS

```python
# Se usa GS(k (QR nativo) con size=6, NO raster bitmap
qr_data = ESCPOSTicketGenerator._generate_qr_escpos(qr_url, size=6)
```

Esto es crítico: el QR raster (PIL/bitmap) llegaba pixelado y algunas impresoras no lo podían leer. El modo nativo genera cuadraditos perfectos directamente en la impresora.

---

## Backend — PDF

Función `_generate_factura_pdf(factura)` en `apps/billing/views.py`

Genera PDF de 80mm de ancho usando **ReportLab**. El diseño replica el ticket térmico físico.

### Parámetros de diseño

```python
width  = 80 * mm
height = (170 + n_items * 12) * mm   # crece con ítems
SEP    = '-' * 32                     # separador de línea
```

### QR en PDF

```python
qr = qrcode.QRCode(version=1, box_size=3, border=2)
qr_size = 20 * mm   # 20mm en el PDF
```

---

## Frontend — Modal aside

Archivo: `src/js/views/billing/aside.js`
Template: `templates/components/aside.html`

Modal Bootstrap accesible desde el sidebar. Permite emitir comprobantes independientes (no atados al cierre de ticket).

### Configuración de tipos

```javascript
const CBTE_TIPO = {
    6: { code: '006', label: 'FACTURA B', desc: 'Consumidor Final',      receptor: 'optional', doc_tipo: 99 },
    1: { code: '001', label: 'FACTURA A', desc: 'Responsable Inscripto', receptor: 'cuit',     doc_tipo: 80 },
};
```

### Campos del modal

- **Tipo comprobante**: radio cards visuales (B / A)
- **Receptor Factura B** (opcional): select doc_tipo + input doc_nro + nombre/razón social
- **Receptor Factura A** (obligatorio): CUIT (validado `^\d{10,11}$`) + razón social
- **Vincular ticket**: búsqueda por patente (debounce 400ms), auto-completa ítem HORAS y método de pago
- **Ítems**: lista dinámica (add/remove), recalcula total automáticamente
- **Total**: calculado desde ítems, editable
- **Método de pago**: select EFECTIVO/TARJETA/DEBITO/MERCADOPAGO/OTRO
- **Sin impresión**: checkbox → `skip_print: true`

### Feedback SweetAlert

- **Loading**: "Solicitando CAE a AFIP..." (con spinner)
- **Éxito**: Tipo, número, PV, CAE, estado impresión
- **Sin CAE (error AFIP)**: warning con mensaje de error
- **Error validación**: campos inválidos
- **Error conexión**: catch de fetch

---

## Frontend — Cierre de ticket

Archivo: `src/js/views/ticket/ticket/finish.js`
Template: `templates/ticket/ticket/finish.html`

### Toggle "Emitir comprobante fiscal"

El toggle está **siempre visible** en la columna izquierda (fuera de `#imagesSection`).

**Con imágenes:**
- Toggle visible → al marcar: oculta `#imagesSection`, muestra `#sectionComprobante` en columna izquierda
- Al desmarcar: vuelven las imágenes

**Sin imágenes:**
- Toggle en columna derecha (única), `#sectionComprobante` aparece inline debajo

### Función `initComprobanteSection()`

```javascript
// Reset forzado al cargar (previene restauración del browser tras F5)
chk.checked = false;
imagesSection?.classList.remove('d-none');
sectionComprobante?.classList.add('d-none');

chk.addEventListener('change', () => {
    imagesSection?.classList.toggle('d-none', chk.checked);
    sectionComprobante.classList.toggle('d-none', !chk.checked);
});
```

### Función `emitirComprobante(ticket)`

Toma datos del ticket cerrado (total, payment_method, id) y los campos del formulario:

```javascript
// Factura B
doc_tipo = parseInt(finishSelectDocTipo.value)  // default DNI=96
doc_nro  = finishInputDocNro.value || '0'
nombre   = finishInputNombre.value

// Factura A
doc_tipo = 80
doc_nro  = finishInputCuit.value.replace(/\D/g, '')
nombre   = finishInputRazonSocial.value

// Payload
{
    cbte_tipo, doc_tipo, doc_nro,
    customer_name: razonSocial,
    items: [{ description: 'HORAS', amount: total }],
    total, imp_neto: total, imp_iva: '0.00',
    payment_method: PM_MAP[ticket.payment_method],
    ticket_id: ticket.id,
    skip_print: finishChkSkipPrint.checked,
}
```

### Mapeo métodos de pago (finish → billing)

```javascript
const PM_MAP = {
    CASH:         'EFECTIVO',
    CREDIT_CARD:  'TARJETA',
    DEBIT_CARD:   'DEBITO',
    MERCADOPAGO:  'MERCADOPAGO',
    GRATIFICATION:'EFECTIVO',
    OTHER:        'OTRO',
};
```

### Feedback SweetAlert

```javascript
// Éxito
SweetAlerts.success('Comprobante emitido', `CAE: ${data.cae}`)

// Error AFIP
SweetAlerts.error('Error comprobante', data.afip_error_detail || data.afip_error)

// Error de red
SweetAlerts.error('Error comprobante', 'No se pudo conectar con el servidor.')
```

---

## Modo Mock

Activar en `.env`:
```env
AFIP_MOCK=True
```

Comportamiento con mock activo:
- No lee certificados ni llama a AFIP
- Genera CAE ficticio de 14 dígitos (random)
- Mantiene contador en memoria por `(cbte_tipo, pv)` (se resetea al reiniciar Django)
- Guarda `Factura` normal en DB con CAE ficticio
- Imprime ESC/POS normal (si `skip_print=False`)
- Genera PDF normal

**Útil para:** desarrollo local, testing de UI, testing de impresión sin afectar registros reales.

---

## Certificados producción

Ubicación en el **servidor** (`ssh parking`): `C:\Users\Administrador\parking\afip\certs\`

| Archivo | Descripción |
|---|---|
| `clave.prod.pem` | Clave privada RSA 2048 (generada con `openssl genrsa`) |
| `solicitud.prod.csr` | CSR (solo necesaria para la solicitud inicial) |
| `certificado.prod.crt` | Certificado emitido por ARCA (alias: `parking-prod`) |

**Vigencia:** vence el 26/04/2028

**Punto de venta activo:** PV 6 "PARKING ELECTRONICO" — tipo RECE (requerido por WSFE)

**CUIT emisor:** 20-11111111-2

### Para copiar certs del servidor a otra máquina

```bash
# Desde la PC destino
scp parking:parking/afip/certs/certificado.prod.crt afip/certs/
scp parking:parking/afip/certs/clave.prod.pem afip/certs/
```

### Para usar producción real

```env
AFIP_MOCK=False
AFIP_PV=6
AFIP_ENV=prod
AFIP_CERT_PATH=afip/certs/certificado.prod.crt
AFIP_KEY_PATH=afip/certs/clave.prod.pem
AFIP_TA_PATH=afip/ta.prod.xml
```

---

## Errores conocidos y soluciones

| Código AFIP | Mensaje | Causa | Solución |
|---|---|---|---|
| `[10005]` | PV debe ser tipo RECE | PV es de impresora fiscal | Crear PV tipo RECE en ARCA |
| `[10007]` | CbteTipo no corresponde al PV | Tipo 83/11 no válido en WSFE | Usar solo cbte_tipo 6 o 1 |
| `[10015]` | DocTipo != 99 con DocNro = 0 | Frontend enviaba doc_tipo=96 sin número | Serializer normaliza: si doc_nro vacío → doc_tipo=99 |
| `[10070]` | Objeto IVA obligatorio | Faltaba AlicIva en SOAP cuando ImpNeto > 0 | Agregar bloque `<Iva><AlicIva>` en `solicitar_cae()` |
| WSAA HTTP 500 `notAuthorized` | Certificado no autorizado para wsfe | Cert no asociado al servicio en ARCA | Cliente asocia cert a "Facturación Electrónica" en ARCA |

### Delegación en ARCA (para nuevos clientes)

El cliente debe ingresar a **arca.gob.ar** con su CUIT y delegar al desarrollador (CUIT 20-11111111-2) dos servicios:

1. **Administración de Certificados Digitales** — para que el desarrollador pueda generar/gestionar certs
2. **Facturación Electrónica** — para que el sistema pueda operar WSFE

Luego el desarrollador:
1. Genera `clave.pem` + `solicitud.csr` con OpenSSL
2. Sube el CSR a ARCA → descarga `certificado.crt`
3. Crea PV tipo RECE en ARCA del cliente
4. Copia certs al servidor, actualiza `.env`

Ver guía completa: `afip/PRODUCCION_PASO_A_PASO.md`
