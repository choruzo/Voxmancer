# ADR 0011 — Extensiones de API para la interfaz web (M3)

- **Estado:** Propuesto
- **Fecha:** 2026-12-10
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/roadmap.md` (M3), `docs/architecture.md` §12,
  `docs/openapi.json`

## Contexto

M3 añade una interfaz web sobre la API existente. Tres capacidades de la interfaz no
se pueden construir solo con el contrato de M2:

1. **Reproducción del audio original.** El navegador necesita leer el audio del job,
   pero el modelo de M2 no expone su contenido y no se debe revelar la ruta local.
2. **Edición de transcripciones.** La base de datos ya separa `text_raw` de
   `text_edited`, pero no hay forma de escribir el texto editado.
3. **Dashboard operativo.** `/api/v1/system` devuelve cola y límites, pero no cifras
   agregadas reales de trabajos, audio procesado ni RTF.

Además, el despliegue debe poder ser *same-origin* y funcionar sin CDNs ni servicios
externos.

## Decisión

Se añaden al contrato público, con scope `read` o `write` según corresponda:

1. **`GET /api/v1/jobs/{id}/audio`** — sirve el audio original con `FileResponse`,
   soporte de `Range`, `Cache-Control: private, no-store` y autenticación. Si el
   audio expiró, fue borrado o falta en disco, responde `410 audio_expired`. Nunca
   incluye rutas locales en la respuesta.
2. **`PATCH /api/v1/jobs/{id}/result`** — recibe una lista de `{index, text}` y
   persiste `text_edited` por segmento. Mantiene `text_raw` inmutable. Enviar el
   texto original borra la edición (`text_edited = NULL`). Solo se permite en jobs
   `completed` y no expirados. Responde con el `ResultOut` actualizado, donde cada
   segmento lleva `text` (efectivo), `edited` (edición o `null`) y `original`
   (texto bruto solo cuando hay edición, para poder restaurarlo).
3. **`GET /api/v1/stats`** — agregados reales calculados desde SQLite: total y
   recuento por estado, segundos de audio completados, RTF medio de jobs con RTF,
   cola actual y completados/fallidos en las últimas 24 h. No hay estimaciones.
4. **`GET /api/v1/system`** se amplía con `limits` (incluido `max_body_bytes`) y
   `retention` para que la UI muestre los límites y la política reales.
5. **Servido opcional del frontend** con `VOXMANCER_WEB_DIR`: si el directorio
   contiene `index.html`, la API sirve los assets y hace fallback a `index.html`
   para rutas SPA, sin tapar `/api`, `/v1`, `/health`, `/ready`, `/metrics`,
   `/docs` ni `/openapi.json`.

## Alternativas consideradas

- **Servir el audio por un endpoint separado con URLs firmadas.** Añade estado y
  caducidad propios; el MVP ya autentica cada petición y la retención se aplica en
  la base de datos. Descartado por complejidad.
- **Editar un único texto global.** Pierde la relación con segmentos y timestamps.
  La edición por segmento conserva la estructura para exportaciones y navegación.
- **Calcular estadísticas en el navegador a partir de la lista de jobs.** Requiere
  descargar todos los jobs y no es fiable con paginación. El agregado en SQLite es
  barato y real.
- **Servir el frontend solo con un proxy externo.** Sigue siendo válido, pero
  `VOXMANCER_WEB_DIR` permite una instalación de un solo proceso y same-origin sin
  dependencias.

## Consecuencias

### Positivas

- La UI no necesita rutas locales ni un servicio adicional.
- El texto original y el editado quedan diferenciados y auditables.
- El dashboard solo muestra datos medidos.
- El despliegue same-origin evita CORS y recursos externos.

### Negativas

- El contrato público crece; se versiona en `docs/openapi.json` y requiere tests de
  compatibilidad.
- El streaming de audio y la edición necesitan pruebas de autorización y retención.
- El frontend servido por FastAPI comparte proceso con la API; sigue siendo un
  monolito modular y no introduce un servicio nuevo.

## Verificación

- Tests de API para audio (200/401/410), edición (200/409/410/422), stats y system.
- Test del servido SPA (assets, fallback y no interferencia con `/api`).
- La UI consume el cliente tipado generado desde `docs/openapi.json`.
