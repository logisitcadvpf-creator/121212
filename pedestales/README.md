# Pedestal (unificado)

Una sola carpeta que sirve para los **tres tipos** de pedestal. El tipo se elige
durante el install y queda guardado en `exa_io_config.json`:

| Tipo | `device_id` | Pantalla (kiosko) | Imprime ticket | COM por defecto |
|------|-------------|-------------------|----------------|-----------------|
| Entrada por hora | `PEDESTAL_ENTRADA_HORA` | `/entrada-por-hora` | **Sí** | COM6 |
| Salida por hora  | `PEDESTAL_SALIDA_HORA`  | `/salida-por-hora`  | No  | COM6 |
| Abonados         | `PEDESTAL_ABONADOS`     | `/abonados`         | No  | COM5 |

El pedestal es un **cliente**: se conecta por red al Redis del **server**
(`parking-rottec`, que corre Django + Redis). Aquí solo hace falta Python, las
libs y el Arduino conectado por USB.

## Instalación en una PC nueva

1. Copiar esta carpeta a la PC del pedestal.
2. Abrir **PowerShell como Administrador** en la carpeta.
3. Ejecutar:

   ```powershell
   .\install.ps1
   ```

   El install:
   - Instala Chocolatey + Python 3.12 + crea `.venv` con las dependencias.
   - Pregunta **el tipo de pedestal** (entrada-hora / salida-hora / abonados).
   - Pide la **IP del server** (parking-rottec) y el puerto web.
   - Pide las **credenciales de Redis** (puerto, db, password).
   - Pide el **puerto COM** del Arduino (muestra los detectados).
   - Escribe `exa_io_config.json` con todo eso + los valores comunes.
   - Si es **entrada**, configura la impresión (`printer_config.json`).
     Los otros tipos no imprimen.
   - Genera `focus_browser.vbs` apuntando al host configurado.

   Es **idempotente**: se puede volver a correr para reconfigurar.

   **Bypass:** si todavía no tenés algún dato (credenciales de Redis, COM del
   Arduino, impresora, o incluso el tipo), podés saltearlo: en cualquier
   pregunta escribí `-` para dejarlo vacío, o ENTER en el tipo para no definirlo.
   El install no falla; completás lo que falte volviéndolo a correr.

   Al terminar, el install te **pregunta si querés correr el test**.

## Test (¿funciona?)

```powershell
.\test_pedestal.bat        # o:  python test_pedestal.py
```

**Parte A — chequeo automático.** Prueba las tres patas y **saltea lo que no
tenga datos avisando** (no frena):

- **Redis** — conecta al server y hace PING. Sin `redis_host` → "Faltan credenciales".
- **Arduino** — abre el COM y manda `PING`, espera `OK`/`READY`. Sin `serial_port`
  → "Falta el COM del Arduino" (es necesario para que la barrera funcione).
  No abre la barrera (usa `dtr=False`).
- **Impresora** — solo si hay `printer_config.json`; verifica que la impresora
  configurada exista en Windows. Sin nombre → bypass.

Cierra con un **resumen** (OK / FALLO / bypass por cada pata).

**Parte B — modo manual interactivo, según el tipo.** Después del resumen
pregunta si querés probar a mano. Las opciones dependen del `pedestal_type`:

| Tipo | Imprimir | Abrir barrera | Escribir en el HTML |
|------|:--------:|:-------------:|:-------------------:|
| entrada-hora | ✓ (N veces) | ✓ (N veces) | — (la pantalla se maneja sola) |
| salida-hora  | — | ✓ (N veces) | ✓ |
| abonados     | — | ✓ (N veces) | ✓ |

- **Imprimir** manda un ticket ESC/POS de prueba a la impresora (1 o N copias).
- **Abrir barrera** pulsa `R1` (`ACK:R1` + verifica que el Arduino sigue vivo);
  podés repetirlo N veces.
- **Escribir en el HTML** deja en Redis lo que la pantalla vigila, sin necesidad
  del server: `salida-hora` → key `salida_abonados:barrier_event` ("apertura
  manual"); `abonados` → publica en el canal SSE `entrada_abonados:events`
  ("¡Bienvenido!" con patente `TEST123`). Si el kiosko está abierto, lo muestra.

## Arranque

```powershell
.\start_pedestal.bat   # barrera (exa_io_minimal.py) + impresión si corresponde
.\run_browser.bat      # kiosko en Edge a la pantalla del tipo elegido
```

Para que arranque solo con Windows:

```powershell
.\instalar_startup.bat
```

## Archivos

- `exa_io_minimal.py` — control de la barrera (Redis → Arduino serial). Código
  canónico (versión con fix `dtr=False`, deduplicación de tickets y logging
  rotativo). El comportamiento es el mismo para los tres tipos; lo único que
  cambia es el `device_id` (de `exa_io_config.json`).
- `printer.py` — cliente de impresión del ticket. **Solo se lanza si existe
  `printer_config.json`** (que el install crea únicamente para entrada).
- `run_browser.bat` — abre el kiosko; arma la URL desde el JSON.
- `start_pedestal.bat` — lanza barrera (+ printer si hay `printer_config.json`),
  con auto-reinicio.
- `install.ps1` — instalación + configuración interactiva.
- `arduino/pedestal_io.ino` — sketch del Arduino (idéntico para los tres).
