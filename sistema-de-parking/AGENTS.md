# AGENTS.md

## Proposito
Este repositorio contiene un sistema de parking con Django + PostgreSQL, con integraciones operativas via Redis para OCR, impresoras termicas, pedestales y barreras.

El agente debe trabajar entendiendo que no es solo una app web: hay procesos externos y componentes de hardware que dependen de contratos ya establecidos.

## Arquitectura del proyecto

### Nucleo web
- Backend principal: Django monolitico.
- Base de datos: PostgreSQL.
- Cola/bus de integracion: Redis.
- Tareas async/programadas: Celery + django-celery-beat.
- UI: templates server-rendered de Django.
- Frontend: modulos JavaScript compilados con Webpack hacia `static/build/`.

### Apps Django principales
- `apps/ticket`: tickets, tarifas, clientes frecuentes, OCR images, reimpresion, API principal.
- `apps/cashier`: jornadas, turnos, arqueos, movimientos de caja.
- `apps/billing`: facturacion y AFIP.
- `apps/home`: login, vistas de pedestal, heartbeat, SSE y endpoints auxiliares.
- `apps/settings`: usuarios, dispositivos de hardware, configuraciones singleton.
- `apps/audit`: auditoria funcional.
- `apps/dashboard`: KPIs y metricas.

### Capa operativa externa
- `printer_client.py`: corre en PCs de caja, escucha Redis e imprime localmente.
- `pedestal_frecuentes.py`: proceso autonomo que escucha OCR en las entradas, valida clientes frecuentes y abre barrera.
- `IO/`: scripts del controlador de barrera y piezas asociadas al hardware.
- `apps/settings/management/commands/listen_hardware.py`: persiste estado de dispositivos y OCR desde Redis.

## Reglas de trabajo para el agente

### Antes de cambiar codigo
- Primero revisar el flujo existente y las integraciones afectadas.
- No asumir que un cambio local en Django impacta solo web; validar siempre si toca Redis, OCR, impresion, AFIP o barreras.
- Priorizar cambios puntuales y compatibles con la arquitectura actual.

### Lo que NO debe hacer el agente
- No correr `npm run build`.
- No correr `webpack`.
- No correr `python manage.py makemigrations`.
- No correr `python manage.py migrate`.
- No crear ni editar migraciones salvo pedido explicito del usuario.
- No ejecutar scripts operativos o de produccion de pedestales, impresoras, OCR o barreras salvo pedido explicito.
- No cambiar configuraciones sensibles de `.env`, AFIP, Redis, impresoras o hardware sin aprobacion explicita.
- **NO intentar acceder a logs de producción desde el entorno de desarrollo.** Este es el entorno de DESARROLLO, no hay logs de producción aquí. Si el usuario reporta un error de producción, pedir que comparta los logs relevantes.

### Migraciones y build
- Las migraciones las corre siempre el usuario.
- El build frontend (`npm run build`) solo se corre en el servidor de producción, NUNCA en desarrollo.
- En desarrollo, el código JavaScript se edita en `src/js/` pero NO se compila.
- Si un cambio requiere migraciones, el agente debe dejarlo indicado claramente en la respuesta final, pero no ejecutarlo.
- Si un cambio requiere recompilación frontend, el agente debe indicar que se compilará en el servidor, no en desarrollo.

## Convenciones practicas del repo
- La UI no es SPA; es Django templates + JS por vista.
- El frontend fuente vive en `src/js/` y `src/css/`.
- Los assets compilados salen a `static/build/`.
- Redis se usa como contrato entre Django y procesos externos. No renombrar canales ni payloads sin revisar consumidores y productores.
- Los flujos de hardware deben tratarse como integraciones estables: cambiar poco, documentar mucho.

## Criterios para cambios seguros
- Si el cambio toca tickets, revisar impacto en caja, impresion, pedestal y salida.
- Si toca OCR, revisar `ocr:detections`, cache temporal, SSE y vistas de pedestal.
- Si toca impresion, revisar tanto `apps/ticket/printer_redis_client.py` como `printer_client.py`.
- Si toca barreras, revisar endpoints API y scripts bajo `IO/`.
- Si toca facturacion, revisar persistencia local y comportamiento AFIP mock/real.

## Entorno y despliegue
- Este repo se usa para desarrollo y mantenimiento del codigo fuente.
- No asumir que esta maquina es la de produccion.
- El esquema operativo esperado es:
  - desarrollo: codigo, cambios, analisis;
  - servidor: Django + PostgreSQL + Redis + Celery;
  - clientes: `printer_client.py`;
  - pedestales/IO: scripts dedicados fuera del flujo web normal.

## Respuesta esperada del agente
- Explicar brevemente que area del sistema toca el cambio.
- Avisar explicitamente si quedan pasos manuales para el usuario.
- Si el cambio requiere migraciones o build, decirlo de forma concreta:
  - `pendiente correr migraciones por el usuario`
  - `pendiente compilar frontend por el usuario`
