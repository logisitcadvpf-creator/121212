# Pendientes de PROD (para mañana)

> Contexto: el 2026-07-20/21 hubo un incendio en prod (`Uncaught SyntaxError` en
> `parking_dashboard.js`). Se resolvió, pero destapó **3 causas de fondo** que
> conviene arreglar para que no se repita. El incendio quedó apagado; esto es
> deuda técnica a atacar con calma.

## Cómo se resolvió el incendio (referencia)
1. **Build roto en prod:** el deploy corre `npm install` sin `package-lock.json`
   → npm trajo webpack 5.108 + terser más nuevo que minificó mal el bundle de
   echarts. **Arreglado**: `package.json` fija `webpack`/`webpack-cli` exactos +
   `overrides`/`pnpm.overrides` clavando `terser 5.44.1` y `terser-webpack-plugin
   5.3.14` (commit `d9e50d8`).
2. **El redeploy no se veía:** WhiteNoise en prod tiene `autorefresh` OFF →
   indexa estáticos al arrancar y no relee el disco. Hay que **reiniciar waitress**.
3. **El reinicio no tomaba:** una waitress vieja **elevada** (admin/SYSTEM)
   tenía :8000 tomado; `taskkill` desde sesión normal daba "Acceso denegado" en
   silencio. Se mató desde **PowerShell como Administrador** (PID 231004) → listo.

---

## Pendiente 1 — WhiteNoise `immutable` SIN nombres con hash (PRIORIDAD ALTA)
**Síntoma:** cada deploy, el bundle nuevo queda "pegado" (server y navegador
sirven el viejo). Es la causa raíz de que el fix no se viera.

**Diagnóstico:** en `core/settings.py` (~181), prod usa
`CompressedManifestStaticFilesStorage` + `WHITENOISE_IMMUTABLE_FILE_TEST = lambda: True`,
pero en `staticfiles/` **no hay archivos con hash** (`parking_dashboard.<hash>.js`)
→ el post-procesado del manifest no está generando versionado. Resultado:
`immutable` + mismo nombre = navegador nunca refetchea.

**A investigar/hacer:**
- Ver por qué `collectstatic` no genera los nombres con hash (¿post_process
  falla? ¿referencia a un archivo faltante en algún CSS/JS? ¿los `.map` gigantes?).
  Probar `collectstatic --noinput -v2` y mirar el paso "post-processing".
- Opción A (correcta): que ManifestStorage genere hash → el nombre cambia por
  deploy → `immutable` es seguro y el navegador toma el nuevo solo.
- Opción B (rápida): desactivar `WHITENOISE_IMMUTABLE_FILE_TEST` (o devolver
  `False`) para que el navegador revalide. Menos performante pero sin sorpresas.
- Confirmar que las plantillas usen `{% static %}` (no rutas hardcodeadas) para
  que el hash surta efecto.

## Pendiente 2 — Stack de parking DUPLICADO y ELEVADO
**Síntoma:** había 2 stacks corriendo (uno con `.venv\Scripts\python.exe`, otro
con `C:\Program Files\Python312\python.exe`), y uno **elevado** que no se podía
matar desde la sesión normal → :8000 tomado por instancia fantasma.

**A hacer:**
- Encontrar QUIÉN levanta el stack elevado (¿tarea programada como SYSTEM/admin?
  `Get-ScheduledTask` no matcheó `parking|waitress`, revisar por acción/PathName).
- Dejar **un solo launcher** y **un solo nivel de privilegio** (idealmente el
  `parking.ps1` del venv). Evitar que dos cosas arranquen waitress en :8000.
- Revisar `parking.ps1 Clear-OldServices`: hoy hace `taskkill` con `2>$null`, así
  que si el proceso viejo es elevado falla en silencio y no lo mata. Considerar
  detectar/avisar ese caso (o correr el launcher elevado de forma consistente).

## Pendiente 3 — Deploy reproducible (menor)
Los `overrides` de `package.json` ya blindan el minificador, pero lo más hermético
sería un **`package-lock.json`** commiteado (que npm respete) o migrar el deploy a
**pnpm** (`pnpm install --frozen-lockfile`), que ya usa el `pnpm-lock.yaml` testeado.

---

## Recordatorio operativo (para verificar un deploy de front en prod)
```powershell
# 1. build + collect
npm run build            # debe decir "webpack 5.102.1 compiled"
python manage.py collectstatic --noinput
# 2. REINICIAR waitress (si no, whitenoise sirve el viejo). Si :8000 no se libera
#    y el dueño es un proceso elevado -> PowerShell como Administrador, o reboot.
# 3. verificar el server (no el navegador):
(Invoke-WebRequest "http://127.0.0.1:8000/static/build/js/views/dashboard/parking_dashboard.js" -UseBasicParsing).Content.Length
# 4. navegador en INCÓGNITO (por el Cache-Control: immutable)
```
