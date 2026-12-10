# Voxmancer web

Interfaz web de Voxmancer: React + TypeScript + Vite sobre la API de M2/M3.
No hay telemetría, CDNs, fuentes externas ni servicios adicionales.

## Requisitos

- Node LTS (probado con Node 22).
- Backend Voxmancer arrancado en `127.0.0.1:8080` (o la URL que configures).

## Desarrollo

```bash
cd web
npm ci
npm run dev
```

Vite escucha en `http://127.0.0.1:5173` y hace proxy de `/api`, `/v1`, `/health`,
`/ready` y `/metrics` a `http://127.0.0.1:8080`. Para otro backend:

```bash
VOXMANCER_WEB_PROXY=http://127.0.0.1:9000 npm run dev
```

El backend con motor falso para desarrollo:

```bash
VOXMANCER_ENGINE=fake VOXMANCER_ALLOW_FAKE_ENGINE=true \
VOXMANCER_AUTH_REQUIRED=false \
.venv/bin/python -m voxmancer serve --host 127.0.0.1 --port 8080
```

Crea una clave si activas auth:

```bash
.venv/bin/python -m voxmancer keys create --name ui --scopes read,write
```

## Panel y métricas

El panel (`/`) muestra métricas reales del backend: trabajos por estado, RTF medio
(media aritmética) y **RTF ponderado** (`Σ inferencia / Σ audio`, no la media), los
segundos de motor (`inference_seconds`), y un bloque de **Recursos** con CPU, RAM,
disco, GPU y temperaturas tomados de `resources` en `GET /api/v1/system`.

- Un valor desconocido se muestra como «No disponible»; nunca como `0`. Para GPU sin
  colector validado se muestra el motivo (`No disponible: not_configured`).
- Las cifras de `/api/v1/stats` dependen de los trabajos **conservados** por la
  retención, no del histórico completo, hasta que se separen los agregados históricos
  (M3-R04). El panel lo indica.
- `GET /metrics` (Prometheus) y el dashboard de Grafana en `deploy/grafana/` son
  **opcionales**; no son dependencias de despliegue. El JSON es estático y la fuente
  `DS_PROMETHEUS` se elige al importarlo.

Limitaciones conocidas (documentadas en `docs/m4_plan.md` §10 y `docs/m3_*`):

- **M3-R01:** el audio grande se sigue descargando como blob completo para la
  reproducción autenticada; no se usa todavía `Range`/reproducción progresiva.
- **M3-R03:** la carrera acceso/borrado devuelve `410` de forma consistente, pero no
  se ha eliminado por completo.

## Build y despliegue same-origin

```bash
npm run build
VOXMANCER_WEB_DIR="$PWD/web/dist" .venv/bin/python -m voxmancer serve
```

La API sirve `index.html` para las rutas SPA y no tapa `/api`, `/v1`, `/health`,
`/ready`, `/metrics`, `/docs` ni `/openapi.json`. También puedes servir `dist/`
con un proxy inverso; en ese caso configura la URL del backend en Ajustes.

## Tipos desde OpenAPI

```bash
npm run generate:api
```

Genera `src/api/schema.d.ts` desde `../docs/openapi.json`. Si cambia el contrato
del backend, regenera y ejecuta `npm run typecheck`.

## Pruebas

```bash
npm run typecheck
npm test
npm run e2e   # backend falso + Chrome del sistema
```

Recorrido con CrispASR real (audio de FLEURS):

```bash
VOXMANCER_E2E_ENGINE=crispasr-cli \
VOXMANCER_CRISPASR_BIN=/path/to/crispasr \
VOXMANCER_CRISPASR_MODEL=/path/to/nano-q8_0.gguf \
VOXMANCER_TEST_AUDIO=/path/to/spanish.wav \
npx playwright test e2e/real-engine.spec.ts
```

## Seguridad

- La clave API vive **solo en memoria** por defecto; se pierde al recargar. La
  opción «Recordar en esta pestaña» usa `sessionStorage` (se borra al cerrar la
  pestaña). Nunca se incluye en el bundle ni en `localStorage`.
- Las transcripciones se renderizan como texto, no como HTML.
- El audio se descarga con la cabecera `Authorization`; no se generan URLs
  públicas.
- El tema se guarda en `localStorage`; no es un secreto.
- No se cargan recursos de terceros.

## Estructura

```text
src/api/        cliente tipado y tipos generados
src/app/        providers, layout y estado de conexión/auth
src/components/ piezas accesibles reutilizables
src/pages/      vistas
src/lib/        formato, errores y polling
src/styles/     tokens y CSS
e2e/            Playwright
```
