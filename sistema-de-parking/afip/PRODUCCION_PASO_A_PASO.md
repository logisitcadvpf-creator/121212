# Activación Facturación Electrónica — PRODUCCIÓN

## Estado: ✅ PRODUCCIÓN ACTIVA desde 02/05/2026

- PV: 6 — PARKING ELECTRONICO — RECE
- Certificado: `afip/certs/certificado.prod.crt` (vence 26/04/2028)
- Clave: `afip/certs/clave.prod.pem`
- Tipos habilitados: Factura B (6), Factura A (1)

---

## PASO 1 — El cliente hace esto (en ARCA con su clave fiscal)

1. Entrar a **www.arca.gob.ar**
2. Ir a **Administrador de Relaciones de Clave Fiscal** → Nueva relación
3. CUIT a autorizar: `20-00000000-1`
4. Servicio: buscar y seleccionar **"Administración de Certificados Digitales"**
5. Confirmar y avisar que está hecho

**Mensaje para el cliente:**

> Hola! Para activar la facturación electrónica real necesito que me des acceso a un servicio de ARCA. No tenés que compartirme ninguna contraseña, solo autorizar mi CUIT una vez.
>
> Los pasos son:
> 1. Entrar a **www.arca.gob.ar** con tu clave fiscal
> 2. Ir a **"Administrador de Relaciones de Clave Fiscal"**
> 3. Hacer clic en **"Nueva relación"**
> 4. En el campo CUIT poner: **20-00000000-1**
> 5. En el campo Servicio buscar: **Administración de Certificados Digitales**
> 6. Confirmar
>
> Con eso ya puedo hacer todo yo. Cualquier duda te llamo.

---

## PASO 2 — Generar clave privada + CSR de producción

Correr en la terminal (Git Bash):

```bash
OPENSSL_CONF="D:/Program Files/Git/mingw64/etc/ssl/openssl.cnf" \
"D:/Program Files/Git/mingw64/bin/openssl.exe" genrsa -out afip/certs/clave.prod.pem 2048

OPENSSL_CONF="D:/Program Files/Git/mingw64/etc/ssl/openssl.cnf" \
"D:/Program Files/Git/mingw64/bin/openssl.exe" req -new \
  -key afip/certs/clave.prod.pem \
  -out afip/certs/solicitud.prod.csr \
  -subj "//C=AR\O=PARKING\CN=CUIT 20111111112"
```

Resultado esperado: dos archivos nuevos en `afip/certs/`:
- `clave.prod.pem` — clave privada ⚠️ nunca compartir, nunca commitear
- `solicitud.prod.csr` — este se sube a ARCA

---

## PASO 3 — Subir el CSR en ARCA y obtener el certificado

1. Entrar a **www.arca.gob.ar** con tu clave fiscal (`20-00000000-1`)
2. Seleccionar el CUIT del cliente: `20-11111111-2`
3. Ir a **Administración de Certificados Digitales** → Agregar alias
4. Alias: `parking-prod`
5. Pegar el contenido completo de `afip/certs/solicitud.prod.csr`
6. Confirmar → ARCA genera el certificado
7. Ir a **Asociar alias a servicio** → buscar `wsfe` → asociar `parking-prod`
8. Descargar el `.crt` → guardar como `afip/certs/certificado.prod.crt`

---

## PASO 4 — Verificar punto de venta

Antes de continuar, confirmar que el **punto de venta 4** esté habilitado en ARCA para el CUIT `20-11111111-2`.

- ARCA → Mis Servicios → Administración de Puntos de Venta
- Si no existe, crearlo como **Punto de venta 4**, tipo **Facturación Electrónica**

---

## PASO 5 — Configurar `.env`

```env
AFIP_MOCK=False
AFIP_ENV=prod
AFIP_CUIT=20-11111111-2
AFIP_PV=4
AFIP_CERT_PATH=afip/certs/certificado.prod.crt
AFIP_KEY_PATH=afip/certs/clave.prod.pem
```

---

## PASO 6 — Reiniciar y verificar

```bash
# Reiniciar Django
env/Scripts/python.exe manage.py runserver

# Verificar que devuelve CAE real (14 dígitos, no empieza con MOCK-)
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

El campo `cae` en la respuesta debe ser un número de 14 dígitos. Si es así, la facturación está activa.
