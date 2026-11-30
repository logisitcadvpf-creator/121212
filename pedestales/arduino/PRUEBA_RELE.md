# Prueba del relé / barrera (al montar el pedestal)

Guía corta para validar el firmware `pedestal_io.ino` cuando se monta el hardware.
Aplica igual a los 3 pedestales (entrada-hora, salida-hora, abonados) — el firmware
es **el mismo archivo** en los 3.

## Contexto: el bug "la barrera se abre al iniciar"

El módulo de relé puede ser **active-LOW** (se activa con `LOW`) o **active-HIGH**
(se activa con `HIGH`). La mayoría de las placas azules con optoacoplador son
**active-LOW**. Si el firmware deja el pin en el nivel equivocado en reposo, el relé
queda energizado al encender → **la barrera se abre sola al iniciar** y el pulso de
apertura queda invertido.

El firmware ya trae el fix parametrizado. Por defecto asume **active-LOW**:

```c
#define RELAY_ACTIVE_LOW 1   // 1 = active-LOW (lo más común) | 0 = active-HIGH
```

Y fija el reposo **antes** de poner el pin como salida (sin glitch en el arranque).

> Este es un 2º motivo de "se abre al iniciar", distinto del reset por DTR (que se
> arregla del lado Python con `dtr=False` al abrir el puerto serial).

## Procedimiento (flashear UNO primero)

1. **Flashear** `pedestal_io.ino` en el Arduino del pedestal.
2. **Encender / resetear** el Arduino y mirar la barrera SIN mandar comandos:
   - ✅ Correcto: la barrera queda **CERRADA**.
   - ❌ Si la barrera **se abre sola** → el módulo es active-HIGH:
     cambiar a `#define RELAY_ACTIVE_LOW 0`, reflashear y repetir.
3. **Mandar una apertura** (desde el panel, o por monitor serial a 115200 enviando `R1`):
   - ✅ Correcto: la barrera **abre** (pulso ~0,5 s) y vuelve a reposo.
   - ❌ Si no abre / queda al revés → cambiar el `RELAY_ACTIVE_LOW` (1 ↔ 0) y reflashear.
4. Verificar respuestas por serial (monitor a 115200):
   - `PING` o `?` → responde `OK`
   - `R1` → responde `ACK:R1`
   - `VERSION` → responde el tag de firmware (cosmético, no es el device_id)
5. Una vez OK en uno, **flashear los otros dos** con el mismo valor de `RELAY_ACTIVE_LOW`
   (si los módulos son del mismo modelo, será el mismo).

## Importante

- La **identidad** del pedestal NO la da el firmware (su print es cosmético), sino el
  `device_id` de `exa_io_config.json` y los logs del script Python (`logs/`).
  El server publica a `barrier:command` con ese `device_id`; el script filtra por él.
- `device_id` por pedestal:
  - entrada-hora → `PEDESTAL_ENTRADA_HORA`
  - salida-hora  → `PEDESTAL_SALIDA_HORA`
  - abonados     → `PEDESTAL_ABONADOS`
- Pines: Relé 1 = Pin 2 (barrera principal), Relé 2 = Pin 3, Relé 3 = Pin 4.

## Checklist de montaje

- [ ] Flasheado `pedestal_io.ino`
- [ ] Al encender, la barrera queda CERRADA (si no → `RELAY_ACTIVE_LOW` a 0)
- [ ] `R1` abre la barrera correctamente
- [ ] `exa_io_config.json` con el `device_id` y `serial_port` (COM) correctos
- [ ] El script Python conecta y abre desde el panel
- [ ] Repetido en los 3 pedestales con el mismo `RELAY_ACTIVE_LOW`
