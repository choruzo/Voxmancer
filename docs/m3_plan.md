# Plan de M3 — Interfaz web

**Estado:** implementado y validado localmente (2026-12-10); pendiente de revisión.
**Base:** API de M2 cerrada en `90c7ebc`; contrato ampliado por ADR 0011.
**Restricción:** M3 no se publica sin revisión. Se permiten commits locales.

## 1. Objetivo

Construir una interfaz web funcional sobre la API existente, sin duplicar la lógica
de negocio del backend y sin introducir servicios nuevos. Monolito modular: React +
TypeScript + Vite consumen el contrato OpenAPI; el backend sigue siendo la única
fuente de verdad.

Stack aprobado:

- React + TypeScript + Vite.
- Cliente API tipado generado desde `docs/openapi.json`.
- CSS propio con tokens, sin framework de UI ni fuentes/scripts externos.
- Vitest + Testing Library para componentes y cliente.
- Playwright para el recorrido end-to-end del navegador.
- Despliegue same-origin con `VOXMANCER_WEB_DIR` o proxy inverso.

## 2. Estructura

```text
web/
  src/
    api/          cliente tipado y manejo de errores
    app/          layout, rutas, tema, auth, salud
    components/   piezas accesibles reutilizables
    pages/        NewTranscription, Jobs, Transcript, Dashboard, Settings
    styles/       tokens y CSS
    test/         setup de Vitest
  e2e/            recorridos Playwright
```

## 3. Subtareas y criterios de aceptación

| ID | Subtarea | Criterios de aceptación |
|---|---|---|
| M3.1 | Estructura, navegación, tema, conexión, auth, errores y salud | Layout con navegación; tema oscuro/claro persistido; URL de backend configurable (same-origin por defecto); API key solo en memoria por defecto, con `sessionStorage` únicamente mediante la opción explícita «Recordar en esta pestaña», y nunca en el bundle; errores centralizados con `aria-live`; indicador de `/health` y `/ready` con polling acotado; rutas desconocidas muestran 404. |
| M3.2 | Nueva transcripción | Drag and drop y selector de fichero; nombre, tamaño y formato; motor/modelo/idioma/modo/timestamps desde `/api/v1/engines`; no se muestran capacidades no declaradas; límites de subida visibles desde `/api/v1/system`; validación previa y mensajes de error del backend; subida con progreso real o indeterminado (nunca un porcentaje inventado). |
| M3.3 | Gestor de trabajos | Listado paginado; filtro por estado; estado, tiempo transcurrido, motor y modelo; cancelar y eliminar con confirmación; trabajos fallidos con error legible; polling controlado que se detiene cuando no hay jobs activos y no se solapa; sin porcentajes simulados. |
| M3.4 | Visor de transcripciones | Texto completo; segmentos con timestamps; palabras cuando el backend las ofrece; motor, modelo, versión, dispositivo, duración, RTF y advertencias; exportación TXT/JSON/SRT/VTT/Markdown; copia al portapapeles; texto renderizado como texto, nunca como HTML. |
| M3.5 | Reproductor y edición | Reproducción del audio vía `/audio` con auth y retención; sincronización audio-segmento; salto por timestamp; edición por segmento con `PATCH /result`; texto original y editado diferenciados; el audio expirado muestra un estado claro, no un enlace roto. ADR 0011. |
| M3.6 | Dashboard operativo | Estado del backend y motores; cola y jobs activos; completados/fallidos; segundos de audio y RTF desde `/api/v1/stats`; límites y retención desde `/api/v1/system`; sin métricas inventadas; monitorización de hardware fuera de M3 (M4). |

## 4. Seguridad del frontend

- Sin claves en el código distribuido; la clave se introduce en tiempo de ejecución.
- La clave vive en memoria por defecto; `sessionStorage` solo si el usuario activa
  «Recordar en esta pestaña». No se usa `localStorage` para secretos.
- Sin telemetría, CDNs, fuentes externas ni recursos de terceros.
- Transcripciones y advertencias se insertan como texto; no se usa `dangerouslySetInnerHTML`.
- El cliente respeta 401/403/409/410/413/422/429/504 con mensajes comprensibles.
- Mismo origen por defecto; CORS solo si el operador despliega el frontend aparte.
- El audio se pide con la cabecera de autenticación, nunca por URL pública.

## 5. Identidad visual

Herramienta técnica self-hosted, no landing comercial:

- Tema oscuro por defecto y claro opcional.
- Tipografía del sistema, alta legibilidad, densidad de información media.
- Navegación lateral sencilla; estados con color y texto (no solo color).
- Foco visible, contraste AA, objetivos táctiles ≥ 40 px.
- Movimiento mínimo; sin animaciones decorativas.
- Identidad: **Voxmancer — Summon words from sound.**

## 6. Validación

- `npm run typecheck`, `npm run lint` (si se configura) y `npm test`.
- Pruebas de cliente API: errores, auth, timeouts y respuestas 410/413.
- Pruebas de componentes: formulario, lista, visor, dashboard y tema.
- E2E Playwright contra backend real con motor falso: crear job, verlo completar,
  abrir transcripción, editar, exportar y borrar.
- Verificación de accesibilidad básica con Playwright + axe o comprobaciones
  manuales documentadas (roles, nombres, foco, contraste, zoom 200 %).
- Capturas de las vistas principales en `docs/screenshots/`.
- Validación final con CrispASR real y audio de FLEURS.
- Documentación de instalación/desarrollo en `web/README.md` y README raíz.

## 7. Fuera de M3

- M4: métricas de hardware, VRAM, energía, GPU/2B.
- OIDC, multiusuario, RBAC por recurso.
- Streaming en vivo, VAD, diarización.
- Edición colaborativa o historial de versiones.
- Nuevos servicios, Redis, contenedores o CDNs.

## 8. Riesgos

- **Polling agresivo:** intervalos mínimos, cancelación al desmontar y pausa en
  pestaña oculta.
- **Claves en el navegador:** la opción `sessionStorage` es un compromiso explícito;
  el valor por defecto es solo memoria. El despliegue recomendado es same-origin con
  HTTPS en el proxy inverso.
- **Audio grande:** `Range` evita descargar todo; el visor no bloquea la UI.
- **CrispASR lento en CPU:** el E2E usa motor falso para la UI y una prueba real
  separada para el adaptador.
- **Deriva del contrato:** los tipos se regeneran desde `docs/openapi.json` y un test
  comprueba que el fichero está actualizado.

## 9. Criterio de salida

Todas las subtareas en verde con tests, typecheck y build; E2E con motor falso;
capturas; documentación; validación real con CrispASR; `docs/project_status.md`
actualizado. **Sin push de M3 sin revisión del propietario.**

**Cierre (2026-12-10):** M3 aprobado y publicado en `2ef4a80`. Hallazgos
residuales en [m3_review.md](m3_review.md).
