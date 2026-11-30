# Configuración AFIP / ARCA — Facturación Electrónica

## Estado actual

| Archivo | Estado |
|---|---|
| `afip/certs/clave.privada.pem` | ✅ Generado (nunca compartir) |
| `afip/certs/solicitud.csr` | ✅ Generado (para enviar al cliente) |
| `afip/certs/certificado.crt` | ⏳ Pendiente (lo genera ARCA) |

**AFIP_MOCK=True** — mientras no haya certificado, el sistema genera CAE ficticio local.

---

## Qué le tenés que pedir al cliente

**El cliente NO necesita compartir su clave fiscal.**

Solo necesita hacer esto una vez (≈5 minutos):

### Opción A — El cliente registra el certificado él mismo (recomendado)

1. **Vos le mandás** el archivo `afip/certs/solicitud.csr` (es un archivo de texto, no contiene la clave privada, es seguro compartir).

2. **El cliente ingresa** a ARCA con su clave fiscal:
   - **Homo (testing):** https://wsass-homo.afip.gob.ar/wsass/portal/Autoservicio/crearcomputador.aspx
   - **Producción:** https://www.arca.gob.ar → Mis Servicios → Administración de Certificados Digitales

3. **El cliente crea un nuevo certificado:**
   - Alias: `parking` (o el nombre que quiera)
   - Pega el contenido del archivo `solicitud.csr`
   - Confirma

4. **El cliente asocia el certificado al servicio WSFE:**
   - En el mismo portal busca el servicio `wsfe` (Facturación Electrónica V1)
   - Asocia el alias `parking` al servicio

5. **El cliente descarga el `.crt`** y te lo manda.

6. **Vos guardás** el archivo como `afip/certs/certificado.crt`.

---

### Opción B — El cliente te delega acceso ✅ (elegida)

El cliente delega al desarrollador sin compartir su clave fiscal. Hay que hacer esto **dos veces**: una para homo y otra para producción (son servicios distintos en ARCA).

---

#### HOMO (testing)

**Lo que hace el cliente:**

1. Ingresar a **https://www.arca.gob.ar** con su clave fiscal
2. Ir a **"Administrador de Relaciones de Clave Fiscal"**
3. Seleccionar **"Nueva relación"**
4. Completar:
   - **CUIT a autorizar:** `20-00000000-1`
   - **Servicio:** buscar `wsass` → seleccionar **"WSASS - Autoservicio de Acceso a APIs de Homologación"**
5. Confirmar y avisarte.

**Lo que hacés vos:**

1. Ingresar a **https://wsass-homo.afip.gob.ar/wsass/** con tu clave fiscal (`20-00000000-1`)
2. Seleccionar el CUIT del cliente: `20-11111111-2`
3. Ir a **"Crear computador/alias"**
   - Alias: `parking-homo`
   - Pegar el contenido de `afip/certs/solicitud.csr`
   - Confirmar → ARCA genera el certificado
4. Ir a **"Asociar alias a servicio"** → buscar `wsfe` → asociar `parking-homo`
5. Descargar el `.crt` → guardar como `afip/certs/certificado.crt`

**Mensaje para el cliente (homo):**

> Hola! Para conectar el sistema de facturación con AFIP en modo prueba necesito que me des acceso a un servicio desde tu cuenta de ARCA. No tenés que compartirme ninguna contraseña, solo autorizar mi CUIT una vez.
>
> Los pasos son:
> 1. Entrar a **www.arca.gob.ar** con tu clave fiscal
> 2. Ir a **"Administrador de Relaciones de Clave Fiscal"**
> 3. Hacer clic en **"Nueva relación"**
> 4. En el campo CUIT poner: **20-00000000-1**
> 5. En el campo Servicio buscar: **WSASS**
> 6. Confirmar
>
> Con eso ya puedo hacer todo yo. Cualquier duda te llamo.

---

#### PRODUCCIÓN

**Lo que hace el cliente:**

1. Ingresar a **https://www.arca.gob.ar** con su clave fiscal
2. Ir a **"Administrador de Relaciones de Clave Fiscal"**
3. Seleccionar **"Nueva relación"**
4. Completar:
   - **CUIT a autorizar:** `20-00000000-1`
   - **Servicio:** buscar y seleccionar **"Administración de Certificados Digitales"**
5. Confirmar y avisarte.

**Lo que hacés vos:**

1. Primero generá el par clave/CSR de producción (ver sección "Para producción" más abajo)
2. Ingresar a **https://www.arca.gob.ar** con tu clave fiscal (`20-00000000-1`)
3. Seleccionar el CUIT del cliente: `20-11111111-2`
4. Ir a **"Administración de Certificados Digitales"** → **"Agregar alias"**
   - Alias: `parking-prod`
   - Pegar el contenido de `afip/certs/solicitud.prod.csr`
   - Confirmar → ARCA genera el certificado
5. Ir a **"Asociar alias a servicio"** → buscar `wsfe` → asociar `parking-prod`
6. Descargar el `.crt` → guardar como `afip/certs/certificado.prod.crt`

**Mensaje para el cliente (producción):**

> Hola! Para activar la facturación real necesito que me des acceso a otro servicio de ARCA (diferente al de prueba). Son los mismos pasos de antes pero con otro servicio.
>
> Los pasos son:
> 1. Entrar a **www.arca.gob.ar** con tu clave fiscal
> 2. Ir a **"Administrador de Relaciones de Clave Fiscal"**
> 3. Hacer clic en **"Nueva relación"**
> 4. En el campo CUIT poner: **20-00000000-1**
> 5. En el campo Servicio buscar: **Administración de Certificados Digitales**
> 6. Confirmar
>
> Con eso queda todo listo para producción.

---

## Diferencias entre homo y producción

| | Homo (testing) | Producción |
|---|---|---|
| Servicio a delegar | `WSASS` | `Administración de Certificados Digitales` |
| Portal para subir CSR | https://wsass-homo.afip.gob.ar/wsass/ | https://www.arca.gob.ar → Mis Servicios |
| CSR/clave privada | El mismo `solicitud.csr` | **Generar un nuevo par** (clave + CSR) |
| `.env` | `AFIP_ENV=homo` | `AFIP_ENV=prod` |

> ⚠️ Para producción se recomienda generar una clave privada nueva (no reutilizar la de homo).

---

## Qué tenés que hacer vos cuando tenés el certificado

### Para homo (testing)

1. Guardá el `.crt` en `afip/certs/certificado.crt`
2. En `.env` cambiá:
   ```
   AFIP_MOCK=False
   AFIP_ENV=homo
   ```
3. Reiniciá el servidor Django
4. Creá un comprobante de prueba desde la UI → debe devolver CAE real de AFIP

### Para producción

1. Generar nuevo par clave/CSR para producción:
   ```bash
   OPENSSL_CONF="D:/Program Files/Git/mingw64/etc/ssl/openssl.cnf" \
   "D:/Program Files/Git/mingw64/bin/openssl.exe" genrsa -out afip/certs/clave.prod.pem 2048

   OPENSSL_CONF="D:/Program Files/Git/mingw64/etc/ssl/openssl.cnf" \
   "D:/Program Files/Git/mingw64/bin/openssl.exe" req -new \
     -key afip/certs/clave.prod.pem \
     -out afip/certs/solicitud.prod.csr \
     -subj "//C=AR\O=PARKING\CN=CUIT 20111111112"
   ```
2. El cliente delega el servicio **"Administración de Certificados Digitales"** a tu CUIT en ARCA (mismo proceso que homo pero con ese servicio)
3. Subís `solicitud.prod.csr` en **https://www.arca.gob.ar** bajo el CUIT del cliente
4. Asociás el alias al servicio `wsfe`
5. Descargás el `.crt` → `afip/certs/certificado.prod.crt`
6. En `.env` de producción:
   ```
   AFIP_MOCK=False
   AFIP_ENV=prod
   AFIP_CERT_PATH=afip/certs/certificado.prod.crt
   AFIP_KEY_PATH=afip/certs/clave.prod.pem
   ```

---

## Variables .env necesarias

```env
# Facturación Electrónica AFIP/ARCA
AFIP_MOCK=False               # True = CAE ficticio local, False = AFIP real
AFIP_CUIT=20-XXXXXXXX-X       # CUIT del cliente (emisor de facturas)
AFIP_PV=4                     # Punto de venta habilitado en AFIP para este sistema
AFIP_ENV=homo                 # 'homo' para testing, 'prod' para producción
AFIP_CERT_PATH=afip/certs/certificado.crt
AFIP_KEY_PATH=afip/certs/clave.privada.pem
AFIP_TA_PATH=afip/ta.xml      # Token de acceso (se genera automáticamente, no tocar)

# Datos del encabezado del comprobante impreso
BILLING_COMPANY_NAME=EMPRESA DEMO
BILLING_OWNER_NAME=NOMBRE APELLIDO DEL TITULAR
BILLING_ING_BRUTOS=XXXXXXXX-XX
BILLING_ADDRESS=DIRECCIÓN - CP.XXXX
BILLING_CITY=C.A.B.A.
BILLING_START_DATE=DD/MM/YYYY
BILLING_IVA_CONDITION=IVA RESPONSABLE INSCRIPTO
```

---

## Datos del certificado ya generado

- **CUIT:** 20-11111111-2
- **Organización:** PARKING
- **Algoritmo:** RSA 2048 bits
- **Archivo CSR:** `afip/certs/solicitud.csr`
- **Clave privada:** `afip/certs/clave.privada.pem` ⚠️ NO compartir, NO commitear

---

## Verificación rápida

Una vez configurado con `AFIP_MOCK=False`:

```bash
# Crear un tique de prueba y verificar que devuelve CAE real
curl -X POST http://localhost:8000/api/billing/ \
  -H "Content-Type: application/json" \
  -d '{
    "cbte_tipo": 83,
    "doc_tipo": 99,
    "doc_nro": "0",
    "items": [{"description": "HORAS", "amount": "0.01"}],
    "total": "0.01",
    "imp_neto": "0.01",
    "imp_iva": "0.00",
    "payment_method": "EFECTIVO",
    "station_id": "CAJA_01"
  }'
```

El campo `cae` en la respuesta debe ser un número real de 14 dígitos (no el mock `MOCK-...`).

---

## Notas importantes

- La **clave privada** (`clave.privada.pem`) NUNCA se comparte ni se commitea al repositorio.
- El **certificado** (`certificado.crt`) es público, puede commitearse si se desea.
- El **TA** (`ta.xml`) se regenera automáticamente cada 12 horas. No requiere intervención.
- El punto de venta (`AFIP_PV`) debe estar habilitado en AFIP para el CUIT del cliente antes de usarlo.
