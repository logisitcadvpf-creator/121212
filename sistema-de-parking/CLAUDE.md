# parking-rottec

## Frontend / build (webpack)

- **Gestor de paquetes: `pnpm`, no `npm`.** Usar `pnpm install`, `pnpm run <script>`, etc.
- **NO ejecutar `pnpm run build` / `npm run build` para ver cambios de JS/CSS.** El desarrollo se hace con `pnpm run watch` (webpack en modo `--watch`), que ya recompila automáticamente al guardar. Correr un build encima es innecesario y puede pisar el output del watch.
- Scripts disponibles (`package.json`): `watch` (desarrollo, con recompilación automática), `dev`, `build` (solo para producción), `clean`.
