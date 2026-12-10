# Validación de M3 — Interfaz web

**Fecha:** 2026-12-10
**Base backend:** `90c7ebc` (M2 cerrado) + contrato M3 (`183014c`, `f185adb`).
**Estado:** validación local; **M3 no se publica sin revisión**.

## 1. Entorno

| Componente | Valor |
|---|---|
| CPU | AMD Ryzen 7 7730U, 8C/16T, AVX2 |
| RAM | 11 GiB |
| GPU | Radeon integrada; sin ROCm (no es el host objetivo) |
| SO | Ubuntu, Linux 7.0.0-48-generic |
| Python | 3.11.15 |
| Node | v22.23.2 |
| npm | 10.9.8 |
| Chrome | Google Chrome estable del sistema |
| CrispASR | v0.8.57 |
| Modelo | Cohere Transcribe 2.0 Nano GGUF Q8_0 |

## 2. Cliente API tipado

- `web/src/api/schema.d.ts` se genera con `npm run generate:api` desde
  `docs/openapi.json` (OpenAPI 3.1, 16 rutas).
- El cliente usa `openapi-fetch` para las operaciones JSON y `XMLHttpRequest` solo
  para la subida multipart, con progreso real.
- Los errores se normalizan en `ApiError` y se traducen en
  `web/src/lib/errors.ts`; ningún stack trace llega a la UI.
- Las fechas de la API se serializan en UTC con zona (`Z`/`+00:00`); así el
  navegador no interpreta una hora UTC como local.

## 3. Pruebas de componentes y cliente

Ejecutadas con `npm test` (Vitest + Testing Library + jsdom):

- Formato y errores del cliente.
- Página de nueva transcripción: capacidades, reset al cambiar de motor, rechazo
  por tamaño, campos enviados, progreso y aborto.
- Gestor de trabajos: carga, filtro, paginación, cancelación y borrado con
  confirmación.
- Visor: metadatos, palabras, advertencias, búsqueda por timestamp, edición,
  restauración del original, exportación y resultado caducado.
- Ajustes: límites/retención reales, creación de clave mostrada una vez y
  revocación.
- Panel: métricas, motores, límites y trabajos recientes (se actualiza aquí cuando
  M3.6 cierre).

Resultado de la última ejecución completa: **34 tests en 9 ficheros**, todos en
verde.

## 4. Recorrido E2E del navegador

Playwright arranca un backend desechable con motor falso, sirve `web/dist` en el
mismo origen y siembra una clave admin. Flujos:

1. Clave inválida → mensaje claro; clave correcta → navegación.
2. Subida de un WAV → job → visor con segmentos y palabras.
3. Carga del audio autenticado y reproducción.
4. Edición de un segmento, texto original visible y exportación TXT con el texto
   editado.
5. Borrado del job desde el gestor, con confirmación.
6. Cancelación de un job activo desde el gestor.
7. Escaneo axe WCAG 2.1 A/AA en Panel, Nueva transcripción, Trabajos, Ajustes y
   Visor: sin violaciones detectadas.
8. Recorrido opt-in con CrispASR real y audio de FLEURS: subida, visor, audio,
   edición, exportación SRT y restauración del original.

Comando: `cd web && npm run e2e`. El recorrido real se ejecuta con
`VOXMANCER_E2E_ENGINE=crispasr-cli` y las rutas de CrispASR/modelo/audio.

## 5. Validación con CrispASR real

Servicio `voxmancer serve` en `127.0.0.1:8101`, `test_mode` para inicializar el
esquema, auth desactivada en loopback, `web/dist` servido en el mismo origen, motor
`crispasr-cli` y Nano Q8_0.

| Paso | Resultado |
|---|---|
| `/ready` | 200; `crispasr-cli` v0.8.57, `ok: true` |
| UI Playwright + CrispASR real | ✅ subida, visor, audio, edición, SRT y restauración |
| Subida y job | 202; `completed` |
| Resultado | texto real, 1 segmento, 20 palabras |
| Audio completo | 200, 320 684 bytes |
| Audio con `Range: bytes=0-99` | 206, 100 bytes |
| Edición | 200; `text` editado y `original` conservado |
| `/api/v1/stats` | 200; 1 job, 10,02 s de audio, RTF medio 0,1593 |
| `/api/v1/system` | 200; `max_body_bytes` 1 001 048 576, retención de audio 86 400 s |
| `/` servido por la API | 200; contiene la app |
| Proceso `crispasr` tras cerrar | ninguno |

Nota: RTF 0,1593 en este clip y host, no en el hardware objetivo.

## 6. Capturas

Las capturas de las vistas principales se generan con:

```bash
cd web
VOXMANCER_SCREENSHOTS=1 npx playwright test e2e/screenshots.spec.ts
```

Se guardan en `docs/screenshots/`:

- `01-dashboard.png`
- `02-new-transcription.png`
- `03-transcript.png`
- `04-jobs.png`
- `05-settings.png`

Las capturas se tomaron con el motor falso y un trabajo completado; el motor se
identifica como `fake` en la propia interfaz. No son evidencia de rendimiento.

## 7. Resultados finales

| Comprobación | Resultado |
|---|---|
| `npm run typecheck` | ✅ |
| `npm test` | ✅ 34 tests en 9 ficheros |
| `npm run build` | ✅ |
| `npm run e2e` | ✅ 5 tests (login, flujo completo, cancelación, 2 de accesibilidad); +1 real con CrispASR y captura de pantallas opt-in |
| CrispASR real | ✅ §5 |
| `pytest` backend | ✅ 116 recogidos; 110 + 6 integración omitidos; 116/116 con artefactos reales |
| `ruff` / `mypy --strict` | ✅ |

## 8. Limitaciones declaradas

- El audio se descarga como blob autenticado al pulsar «Cargar audio»; el endpoint
  soporta `Range`, pero el reproductor de esta versión no hace streaming por
  segmentos. Para audios muy grandes se recomienda un proxy con soporte de rango o
  descargarlo desde la API.
- La edición es por segmento; no hay historial de versiones ni edición colaborativa.
- El texto editado se muestra sin resaltado por palabra porque los timestamps
  describen el texto original.
- La clave API vive en memoria por defecto; «Recordar en esta pestaña» la guarda en
  `sessionStorage`, nunca en `localStorage` ni en el bundle. El despliegue
  recomendado es same-origin con TLS en el proxy inverso. No hay gestor de sesiones
  ni OIDC.
- El dashboard muestra solo agregados de SQLite y salud de motores; hardware, VRAM y
  energía son M4.
- La UI está en español; el contrato y el código en inglés (Q-01).
- No se probó en Safari/Firefox ni con lectores de pantalla reales; axe cubre
  detección automática, no sustituye una auditoría manual.
