# Plan de M6 — Funcionalidades avanzadas

- **Estado:** autorizado (2026-12-11); diseño y contratos en curso.
- **Hito:** M6, tras el cierre de ingeniería de M5 (excepción M5-AC11) y la
  integración de los PR #4 y #5 en `main` (`1d33c2c`).
- **Rama:** `feat/m6-advanced-features`.
- **Relacionado:** `docs/architecture.md`, `docs/requirements.md`, `docs/risks.md`,
  `docs/observability.md`, `docs/experimental_debt.md`, `docs/m5_review.md`,
  ADR 0001 (alcance), ADR 0007 (retención), ADR 0015 (motor persistente),
  ADR 0020–0025 (decisiones de M6).

> **Regla de honestidad.** M6 añade datos derivados (hablantes, resúmenes, actas,
> índices). Un dato derivado no es una medición ni una verdad: se guarda con su
> procedencia, se marca como derivado y nunca sustituye al texto original del ASR.
> Ningún resumen se presenta como correcto sin una referencia verificable. No se
> inventan responsables, fechas ni decisiones que no estén en la transcripción.

## 1. Objetivo y alcance

Ampliar Voxmancer, sin romper las garantías de M2–M5, con:

1. **Diarización local** como post-proceso opcional del audio completo, sin GPU
   obligatoria y sin convertir etiquetas de hablante en identidades personales.
2. **Análisis con LLM** mediante API compatible con OpenAI (LiteLLM, vLLM,
   llama.cpp, Ollama u otro servidor): resumen, actas, decisiones y tareas, con
   pipeline independiente del ASR.
3. **Lotes y prioridades**: agrupar jobs, ordenar por prioridad y cancelar un lote.
4. **Persistencia explícita de sesiones Live** finalizadas, nunca automática.
5. **Búsqueda en el historial** con SQLite FTS5.
6. **Plantillas y exportaciones avanzadas** con hablantes, resumen y trazabilidad.
7. **Validación integral** con referencias verificables y revisión humana separada.

### 1.1. No objetivos

- No se inicia M7 ni se publica M6 sin revisión.
- No se reabre M5 por optimizaciones experimentales no bloqueantes.
- No se ejecuta M4-B sin el hardware objetivo.
- No se introduce ningún servicio externo obligatorio: el LLM está desactivado por
  defecto y la diarización es un extra opcional.
- No se persiste audio ni texto de sesiones Live salvo petición explícita.
- No se identifican personas: `S1`, `S2` son etiquetas de clúster, no nombres.
- No se usa un LLM como juez único de la calidad de otro LLM.
- No se modifican drivers, kernel, frecuencias ni servicios del anfitrión.

## 2. Arquitectura

```
POST /api/v1/jobs (audio)                 POST /api/v1/live/tickets + WS
        |                                          |
   JobManager (ASR)                         LiveSessionManager
        |                                          |  persist=true (explícito)
   motor ASR (CLI/HTTP)                            v
        |                                  Job materializado (source=live,
        v                                   integridad, segmentos, config)
   jobs + segments + words                         |
        |                                          |
        +------------------+-----------------------+
                           |
                 POST /api/v1/jobs/{id}/analysis
                 (kind=diarization | llm, profile=…)
                           |
                    AnalysisManager  ← presupuesto propio, no toca el de ASR
                     /            \
         Diarizer (CPU, ONNX)   LlmClient (OpenAI-compatible, httpx)
                     \            /
                  analysis_jobs + artifacts (JSON derivado)
                           |
         búsqueda FTS5 · plantillas de exportación · UI
```

- **Los jobs derivados tienen su propio ciclo de vida.** Un trabajo LLM no ocupa un
  slot de ASR mientras espera la respuesta del proveedor.
- **La diarización tampoco ocupa un slot de ASR**: es post-proceso sobre el audio
  original y tiene su propio límite de concurrencia (1 por defecto).
- **El texto del ASR es inmutable como referencia.** Las ediciones se guardan en
  `text_edited`; los derivados se calculan sobre el texto efectivo y registran qué
  revisión usaron.
- **Toda salida derivada es un artefacto retenido y borrable** con las mismas
  garantías que el resto de artefactos (ADR 0007).

### 2.1. Módulos nuevos

| Módulo | Responsabilidad |
|---|---|
| `voxmancer.analysis` | Protocolos `Diarizer` y `AnalysisRunner`, modelos de resultado, validación de esquemas y groundings |
| `voxmancer.analysis.manager` | Cola y ciclo de vida de `analysis_jobs`, presupuestos y cancelación |
| `voxmancer.analysis.diarization` | Adaptador opcional `sherpa-onnx`, adaptador sintético y mapeo hablante↔segmento |
| `voxmancer.analysis.llm` | Cliente OpenAI-compatible, segmentación semántica, consolidación jerárquica y perfiles |
| `voxmancer.batches` | Modelo y servicio de lotes y prioridades |
| `voxmancer.search` | Índice FTS5, consultas, snippets y degradación a `LIKE` |
| `voxmancer.export.templates` | Plantillas declarativas y render de informes |

## 3. Diarización (M6.1)

### 3.1. Decisión

- Primera modalidad: **post-proceso del audio completo** de un job terminado. No se
  diariza en vivo en M6.
- Interfaz `Diarizer` con adaptadores intercambiables; el pipeline no depende de un
  motor concreto.
- **CPU primero.** La GPU no es requisito. Se comparan alternativas ligeras antes de
  incorporar dependencias pesadas (ADR 0020):
  - `sherpa-onnx` (ONNX Runtime, segmentación + embeddings, Apache-2.0) como
    adaptador opcional recomendado para evaluar; modelos locales, sin descarga
    automática.
  - `pyannote.audio` (MIT en código, modelos con acceso condicional, PyTorch) se
    documenta como alternativa pesada, no se adopta por defecto.
  - Un agrupador de energía/VAD no es diarización: no distingue hablantes. Se usa
    solo como adaptador sintético de tests, nunca como resultado de producto.
- Extra de instalación `voxmancer[diarization]`. Sin el extra, el endpoint devuelve
  `diarization_unavailable` con la lista de backends válidos; no se finge un
  resultado.

### 3.2. Resultado

```json
{
  "schema_version": "1",
  "speaker_count": 2,
  "turns": [{"start": 0.0, "end": 3.24, "speaker": "S1", "confidence": null}],
  "backend": {"id": "sherpa-onnx", "version": "1.10.0", "model": "local"},
  "source": {"job_id": "…", "revision": "sha256:…", "complete": true},
  "warnings": []
}
```

- `S1..Sn` son etiquetas de clúster. No hay nombres, identidades ni biometría
  persistida. El orden no implica importancia.
- El mapeo a segmentos se calcula por **mayor solapamiento temporal**; un segmento
  sin solapamiento queda con `speaker: null` y se avisa. No se parte el texto del
  ASR.
- Los turnos se guardan como artefacto `diarization.json`; la respuesta del job
  incluye un bloque derivado con el hablante por segmento.
- Si el job de origen es Live materializado e incompleto, `source.complete=false` y
  los consumidores deben reflejarlo.

### 3.3. Límites y privacidad

- Duración máxima: la del job de origen (ya validada por M2).
- Número máximo de hablantes configurable (`1..8`). `num_speakers` es un número
  exacto; sin él, el adaptador auto-detecta. `max_speakers` no se mapea a
  `num_clusters` (semántica distinta) y el resultado avisa si no se pudo imponer.
- Sin audio en logs. El WAV del motor es el ya almacenado; no se copia.
- Los resultados de diarización son datos derivados sensibles: misma retención,
  borrado y auth que el resto (ADR 0007/0020).

## 4. Integración LLM (M6.2)

### 4.1. Transporte y configuración

- Cliente HTTP sobre `POST {base_url}/chat/completions`, compatible con OpenAI.
  Funciona con LiteLLM, vLLM, llama.cpp server, Ollama y proveedores compatibles.
- Variables (todas `VOXMANCER_LLM_*`):
  - `LLM_BASE_URL` (vacío ⇒ integración desactivada),
  - `LLM_MODEL`, `LLM_API_KEY_ENV` (nombre de la variable que contiene la clave;
    la clave nunca se guarda en la base de datos ni en los logs),
  - `LLM_TIMEOUT_S`, `LLM_MAX_CONTEXT_TOKENS`, `LLM_MAX_OUTPUT_TOKENS`,
  - `LLM_TEMPERATURE` (0 por defecto),
  - `LLM_CONCURRENCY` (1 por defecto), `LLM_ALLOW_REMOTE` (false por defecto),
  - `LLM_PROXY_URL` (vacío por defecto; cualquier proxy es explícito),
  - `LLM_JSON_MODE` (true por defecto).
- El cliente usa `trust_env=False` y no sigue redirecciones: un `HTTP(S)_PROXY`
  del entorno no puede reenviar transcripciones de forma implícita. Un proxy solo
  se usa si `LLM_PROXY_URL` se configura; un LiteLLM local puede a su vez reenviar
  a terceros según su propia configuración, y eso no se puede garantizar desde
  Voxmancer.
- Una URL no loopback requiere `LLM_ALLOW_REMOTE=true` explícito y se registra en el
  artefacto como «salida de red autorizada». Sin esa marca, se rechaza con
  `llm_remote_not_allowed` antes de enviar nada.
- La autenticación con el endpoint se resuelve solo por entorno. Una clave pasada
  en la petición se rechaza (`unsupported_parameter`).

### 4.2. Pipeline

1. **Selección de fuente**: segmentos efectivos (editados si existen), con
   timestamps y hablantes si hay diarización.
2. **Segmentación semántica**: cortes en pausas, cambios de hablante y límites de
   longitud; presupuesto de caracteres derivado de `max_context_tokens` con un
   margen documentado (estimación, no tokenizer exacto). Nunca se pierde texto:
   si no hay espacios (URLs, comandos) se corta en un punto de código.
3. **Mapa**: una llamada por bloque con un prompt versionado y esquema JSON.
4. **Consolidación jerárquica**: si hay más bloques que el fan-in configurado, se
   consolidan por niveles hasta un resultado final; se eliminan duplicados exactos
   de temas/decisiones y se conservan las citas.
5. **Validación**: Pydantic sobre el esquema del perfil; toda cita `segment_ids` debe
   referenciar segmentos existentes del job. Una cita inexistente invalida el campo
   (se descarta con aviso), no se «arregla» inventando.
6. **Artefacto**: JSON con resultado, procedencia (modelo, host del endpoint
   redactado, prompt, versión, número de bloques, profundidad), revisión de origen y
   advertencias.

### 4.3. Perfiles y esquema

| Perfil | Contenido |
|---|---|
| `summary` | resumen, temas, decisiones, tareas, preguntas abiertas |
| `minutes` | acta: metadatos, asistentes **solo si aparecen**, decisiones, tareas, temas |
| `actions` | solo tareas y decisiones, con citas |
| `custom` | instrucción acotada por el usuario, mismo esquema de salida |

Esquema común (`schema_version=1`):

```json
{
  "title": "string|null",
  "overview": "string",
  "topics": [{"title": "string", "summary": "string", "segment_ids": [0, 1]}],
  "decisions": [{"text": "string", "segment_ids": [3]}],
  "action_items": [{"task": "string", "owner": "string|null",
                     "due_date": "YYYY-MM-DD|null", "segment_ids": [4]}],
  "open_questions": [{"text": "string", "segment_ids": [5]}],
  "warnings": ["string"]
}
```

- `owner` y `due_date` son `null` si no se dicen explícitamente. El validador
  comprueba que las citas existen y que una fecha declarada tiene formato válido;
  además marca `owner_unverified`/`date_unverified` si el segmento citado no contiene
  el nombre o la fecha. No se corrige el contenido en silencio.
- El prompt prohíbe inferir asistentes, responsables o fechas y exige responder
  `null`/lista vacía. Se registra el hash del prompt para reproducibilidad.
- La temperatura por defecto es 0. Aun así, dos ejecuciones pueden diferir; se
  documenta y se mide, no se promete determinismo del proveedor.

### 4.4. Ciclo de vida y presupuesto

- `analysis_jobs` es una tabla propia; estados `queued`, `running`, `succeeded`,
  `failed`, `cancelled`.
- `AnalysisManager` tiene su cola, su semáforo LLM (`LLM_CONCURRENCY`) y su
  semáforo de diarización. **No usa** `JobManager.inference_slot`.
- Cancelación: se marca la petición, se cancela la tarea HTTP o se espera al hilo de
  diarización, y no se persiste un resultado parcial como completo.
- Timeout propio (`LLM_TIMEOUT_S`, `ANALYSIS_TIMEOUT_S`) con error estable.
- Reintentos: solo errores de transporte/5xx y un máximo configurable; nunca se
  reintenta un 4xx de configuración ni un resultado que falla el esquema.

## 5. Lotes y prioridades (M6.3)

- Tabla `batches`: `id`, `name`, `status`, `priority`, `total_jobs`, contadores,
  timestamps. `jobs.batch_id` nullable y `jobs.priority` (ya existente) ordena la
  cola.
- `POST /api/v1/batches` con `job_ids` activos (en cola o en ejecución), nombre y
  prioridad. La prioridad solo reordena los que siguen en cola; los que ya corren
  se agrupan y cuentan.
  `POST /api/v1/batches/{id}/cancel` cancela los jobs no terminados del lote.
  `GET /api/v1/batches` y `GET /api/v1/batches/{id}` con progreso agregado.
- La cola del scheduler pasa a **prioridad + FIFO**: mayor prioridad primero; dentro
  de la misma prioridad, `queued_at`/secuencia. Los jobs Live no entran en esa cola:
  conservan su camino interactivo.
- Prioridades válidas: `-10..10` (por defecto 0). No hay preempción ni starvation
  silenciosa: un job de baja prioridad avanza cuando no hay más alta pendiente, y la
  UI muestra la prioridad efectiva. El límite global de motor se mantiene.
- Un lote no altera la semántica de un job: mismo contrato, mismos errores, mismo
  resultado. Solo agrupa y ordena.

## 6. Sesiones Live persistentes (M6.3)

- La persistencia es **explícita**: `hello.config.persist=false` por defecto y una
  casilla desactivada en `/live`.
- Al detener una sesión marcada, el servidor **materializa un job** con
  `source="live"`, estado terminal, `audio_id=null` (el audio no se sube), la
  configuración efectiva, el motor/modelo/idioma y los segmentos finales con sus
  timestamps. El texto original del ASR se conserva; las ediciones posteriores usan
  el mismo mecanismo de M3.
- La integridad se conserva en `integrity_json` y en el resultado materializado:
  intervalos `sequence_gap`, `paused`, `lost` y estado `complete`/
  `completed_incomplete`. Un consumidor no puede confundir una sesión incompleta con
  una completa.
- La retención del texto materializado es la de transcripciones; los artefactos
  derivados, la de artefactos. No se persiste audio de Live salvo la grabación local
  opt-in del navegador.
- No se persisten automáticamente todas las sesiones: sin `persist=true` no queda
  nada en el servidor.

## 7. Búsqueda con FTS5 (M6.4)

- Índice FTS5 sobre `segments` (texto original y editado), mantenido por triggers.
  Tokenizer `unicode61` con `remove_diacritics 2` para español.
- `GET /api/v1/search?q=…` con filtros (`status`, `model`, `language`, `from`, `to`),
  paginación por `limit`/`offset`, `bm25` y snippets. Devuelve job, índice de
  segmento, tiempos y fragmento; nunca devuelve jobs borrados.
- Consultas con sintaxis FTS5 inválida devuelven `invalid_query` (400), no un 500.
- Si el binario SQLite no compila FTS5, la app arranca en modo degradado `LIKE` y lo
  declara en `/api/v1/system` y en la documentación. No se simula búsqueda
  semántica.
- La búsqueda indexa texto efectivo (editado si existe) y mantiene el original como
  columna separada, de modo que una edición no destruye el texto del ASR.

## 8. Plantillas y exportaciones (M6.5)

- Plantillas **declarativas** en JSON (secciones permitidas), sin ejecución de código
  ni Jinja arbitrario. Secciónes: `metadata`, `integrity`, `diarization`, `summary`,
  `decisions`, `actions`, `transcript`, `warnings`, `provenance`.
- Plantillas incorporadas: `default`, `meeting_minutes`, `interview`,
  `diarized_report`. El usuario puede crear plantillas propias por API.
- Formatos: los existentes (TXT, JSON, SRT, VTT, Markdown) más `html` para informes
  autocontenidos. SRT/VTT pueden incluir prefijo de hablante (`[S1]`) cuando exista
  diarización; es opt-in.
- El JSON exportado incluye un bloque `derived` con diarización y análisis, y
  `provenance`. Sin derivados, el bloque es `null`.
- Nunca se exporta audio ni se incluyen claves. Todo texto se escapa en HTML.
- Rangos y selección de segmentos de FR-26 se aplican también a las plantillas.

## 9. Evaluación (M6.6)

Criterios verificables, separados de la revisión humana:

| Dimensión | Cómo se mide |
|---|---|
| Fidelidad factual | proporción de afirmaciones del resumen respaldadas por el texto citado (revisión humana + comprobación de citas) |
| Cobertura de decisiones | decisiones de referencia presentes / total de referencia |
| Exactitud de responsables | aciertos / responsables mencionados, contando falsos positivos |
| Exactitud de fechas | aciertos / fechas de referencia; una fecha inventada cuenta como error |
| Tareas omitidas | tareas de referencia no listadas |
| Afirmaciones no sustentadas | afirmaciones sin cita válida o con cita que no las contiene |
| Trazabilidad | porcentaje de elementos con `segment_ids` válidos |

- Se preparan referencias humanas para un conjunto pequeño de reuniones propias con
  licencia y consentimiento; no se publican audios privados.
- Los resultados automáticos (esquema, citas válidas, formato de fecha, solapamiento
  léxico) no se presentan como calidad semántica. Un LLM puede usarse como
  herramienta auxiliar, nunca como única fuente de verdad.
- Arneses: `tools/bench/m6_summary_eval.py` y
  `tools/bench/m6_diarization_eval.py`; uso y límites en
  [benchmarks/m6.md](benchmarks/m6.md). Sin resultados medidos todavía.
- La evaluación de diarización usa DER y confusión de hablantes sobre un conjunto
  sintético y, si existe, uno real consentido. Se reporta también el caso peor.
- Los números que no se hayan medido no se publican.

## 10. API nueva (resumen)

| Método | Ruta | Scope | Descripción |
|---|---|---|---|
| POST | `/api/v1/jobs/{id}/analysis` | write | crea job derivado (`diarization`, `llm`) |
| GET | `/api/v1/jobs/{id}/analysis` | read | lista derivados del job |
| GET | `/api/v1/analysis/{id}` | read | estado/resultado de un derivado |
| POST | `/api/v1/analysis/{id}/cancel` | write | cancelación |
| GET | `/api/v1/jobs/{id}/diarization` | read | turnos y hablante por segmento |
| POST | `/api/v1/batches` | write | crea lote a partir de jobs en cola |
| GET | `/api/v1/batches` | read | lista lotes |
| GET | `/api/v1/batches/{id}` | read | detalle y progreso |
| POST | `/api/v1/batches/{id}/cancel` | write | cancela el lote |
| GET | `/api/v1/search` | read | búsqueda FTS5 |
| GET | `/api/v1/export-templates` | read | plantillas disponibles |
| POST | `/api/v1/export-templates` | admin | crea plantilla |
| DELETE | `/api/v1/export-templates/{id}` | admin | borra plantilla |
| GET | `/api/v1/jobs/{id}/export/{fmt}` | read | exportación con `template=` |

Errores nuevos y estables: `diarization_unavailable`, `diarization_error`,
`llm_disabled`, `llm_remote_not_allowed`, `llm_timeout`, `llm_error`,
`llm_invalid_response`, `analysis_not_supported`, `analysis_cancelled`,
`batch_invalid_job`, `batch_limit`, `invalid_query`, `template_invalid`,
`template_not_found`.

## 11. Persistencia

- `analysis_jobs`, `batches`, `export_templates`, `jobs.source`,
  `jobs.batch_id`, `jobs.integrity_json`, `jobs.audio_id` nullable y el índice FTS5.
  Todo entra por migración Alembic; la app no migra sola.
- Los resultados derivados pequeños viven en `analysis_jobs.result_json`; los
  grandes, como artefacto con `kind` (`diarization`, `llm_summary`, …) y la misma
  tabla `artifacts`.
- El borrado de un job elimina por cascada sus derivados y el índice; la retención
  borra los artefactos derivados con su TTL sin tocar el texto original mientras
  siga vigente.

## 12. Observabilidad

Métricas nuevas de cardinalidad acotada (`kind`, `status`, `outcome`; nunca texto):

- `voxmancer_analysis_jobs_total{kind,status}`
- `voxmancer_analysis_jobs_active{kind}`
- `voxmancer_analysis_duration_seconds{kind}`
- `voxmancer_llm_requests_total{outcome}`
- `voxmancer_llm_tokens_total{direction}` (si el proveedor informa `usage`)
- `voxmancer_llm_chunks_total`
- `voxmancer_diarization_speakers` (histograma)
- `voxmancer_batches_total{status}`
- `voxmancer_batch_jobs_total{status}`
- `voxmancer_search_queries_total{outcome}`

Los logs no incluyen prompts, respuestas, textos, rutas ni claves. Se registran
códigos, duraciones, contadores y el host del endpoint redactado.

## 13. Criterios de aceptación

| ID | Criterio | Evidencia |
|---|---|---|
| M6-AC01 | Contratos y ADR de M6 revisados; requisitos con IDs | `m6_plan.md`, ADR 0020–0025 |
| M6-AC02 | Diarización opcional como post-proceso, CPU-capable, sin GPU obligatoria, sin identidades | tests + informe |
| M6-AC03 | Texto original y timestamps preservados; hablante derivado por solapamiento | tests de contrato |
| M6-AC04 | LLM con endpoint/modelo/auth/timeout/contexto configurables y proveedor intercambiable | test contra servidor falso |
| M6-AC05 | Trabajos LLM con ciclo de vida, presupuesto y cancelación propios; no ocupan slot ASR | test de concurrencia |
| M6-AC06 | Transcripciones largas: segmentación semántica y consolidación jerárquica | test con transcripción > contexto |
| M6-AC07 | Salida estructurada validada por esquema y citas; no se inventan responsables/fechas | tests negativos |
| M6-AC08 | Lotes con prioridad, progreso y cancelación; FIFO dentro de prioridad | tests de scheduler |
| M6-AC09 | Persistencia Live explícita que conserva texto, timestamps, integridad, configuración y modelo | test WS + API |
| M6-AC10 | Búsqueda FTS5 con filtros, snippets y sin jobs borrados; degradación declarada | tests + migración |
| M6-AC11 | Plantillas/exportaciones con hablantes, resumen y trazabilidad; HTML escapado | tests de export |
| M6-AC12 | Privacidad: derivados con retención, auth, borrado y sin fuga a logs | revisión + tests |
| M6-AC13 | Validación con referencias verificables, automática y humana separadas | informe |
| M6-AC14 | Documentación, riesgos y estado actualizados | docs |

## 14. Validación

- Tests unitarios y de API contra servidores falsos (LLM y diarizador), sin GPU,
  modelos ni red externa.
- Fixtures de audio sintéticos ya existentes; la diarización real se valida con un
  conjunto propio consentido y se etiqueta con el backend y la versión.
- Servidor LLM falso que implementa `/chat/completions`, incluyendo respuestas
  malformadas, citas inexistentes, timeouts, 429/500 y cancelación.
- Pruebas de migración: base vacía, base M5 y downgrade; FTS5 presente y ausente.
- Benchmarks controlados de latencia/coste de diarización y LLM, con el protocolo de
  `docs/benchmark_protocol.md`; los resultados se publican con hardware y versión.
- Revisión final del propietario antes de cualquier merge.

## 15. Riesgos y preguntas

| ID | Riesgo | Mitigación |
|---|---|---|
| R-33 | La diarización atribuye mal hablantes y se lee como identidad | etiquetas `S1..Sn`, confianza/`null`, DER medido, aviso en UI, nunca nombres |
| R-34 | El LLM inventa responsables, fechas o decisiones | esquema, citas validadas, `null` explícito, comprobación de soporte, revisión humana |
| R-35 | Salida de datos a un endpoint remoto | desactivado por defecto, loopback por defecto, `LLM_ALLOW_REMOTE` explícito y registrado |
| R-36 | El contexto del LLM se desborda o el troceo pierde información | segmentación semántica, consolidación jerárquica, límites medidos y avisos |
| R-37 | Prioridades provocan starvation o invierten el orden | prioridad acotada, FIFO por prioridad, métricas de espera, sin preempción oculta |
| R-38 | FTS5 no disponible o índice desincronizado | detección al arrancar, degradación `LIKE` declarada, triggers y test de reconstrucción |
| R-39 | Plantillas malformadas o inyección en HTML | esquema cerrado de secciones, escape estricto, sin ejecución de plantillas |

Preguntas abiertas: Q-29 (backend de diarización), Q-30 (perfil LLM por defecto y
proveedor de referencia), Q-31 (persistencia Live por defecto), Q-32 (formato de
plantillas), Q-33 (conjunto de referencia para actas).

## 16. Orden de implementación

1. **M6.0** Diseño y contratos (este documento, ADR 0020–0025, requisitos, riesgos).
2. **M6.1** Diarización local y contrato de derivados.
3. **M6.2** Integración LLM y pipeline de análisis.
4. **M6.3** Lotes, prioridades y persistencia Live explícita.
5. **M6.4** Búsqueda FTS5.
6. **M6.5** Plantillas y exportaciones avanzadas.
7. **M6.6** Validación integral y revisión.

## 16. Estado de implementación (2026-12-12)

- **M6.0–M6.8 implementados y cerrados en ingeniería el 2026-12-12 con
  M6-AC13 parcial.** M6.6 conserva pendientes de calidad humana (D-09/D-10);
  M6.7 completa el hardening y la validación con motores reales; M6.8 resuelve
  M6-R23/R24/R25. Cierre: `docs/m6_closure.md`; informe: `docs/m6_review.md`.
- Backend:
  - `voxmancer.analysis` (diarización con adaptador sintético restringido a
    desarrollo y `sherpa-onnx` opcional; LLM con segmentación semántica,
    consolidación por presupuesto, esquema y citas validadas, detección de
    inyección; pools de workers separados por tipo, admisión, aging y
    cancelación).
  - `voxmancer.batches` y cola prioridad+FIFO deduplicada en `voxmancer.jobs`.
  - Persistencia Live opt-in idempotente en `voxmancer.live.persist`.
  - `voxmancer.search` (FTS5 con triggers, `matched_field`, backfill y modo
    `LIKE` declarado).
  - `voxmancer.export.templates` (plantillas declarativas, MD/TXT/HTML, hablantes
    y derivados con citas).
- API y UI: endpoints de §10 con saturación, paginación y `stale`; página
  `/search`; panel de análisis con marca de resultado sintético; selección de
  lote y prioridad en `/jobs`; casilla de persistencia en `/live`; selector de
  plantilla y exportación HTML.
- Migraciones `a1c9e5b7d2f4` (M6) y `c4d8f1a2b3e5` (M6.7): tablas nuevas,
  columnas, índices únicos parciales e índice FTS5; upgrade y downgrade probados.
- Gates finales: **587 backend passed / 10 skipped**, **63 web passed**,
  Playwright (10 pasan, 2 skipped por diseño), `ruff check`,
  `ruff format --check`, `mypy`, typecheck, build, `uv lock --check` y Alembic
  limpios; integridad SQLite correcta.
- Validación real: diarización `sherpa-onnx` con 1/2/3/5 voces, LLM local con
  Qwen3-1.7B, Map/Reduce, E2E ASR real → derivados → búsqueda → exportación →
  expiración/borrado y Live persistido → LLM. Resultados en
  `docs/benchmarks/m6.md`.
- Pendiente: D-09 (reuniones reales consentidas con referencia humana), D-10
  (revisión humana de actas) y D-13 (falsos positivos de la heurística de
  inyección). D-12 queda resuelta en ingeniería mediante terminación del proceso
  hijo.
- Integración: un único PR `feat/m6-7-hardening-review` → `main` con merge que
  conserva la historia; el SHA queda en `docs/project_status.md`.

## 17. Entregables

- Migración Alembic con las tablas/columnas/índice FTS5 de §11.
- `voxmancer.analysis`, `voxmancer.batches`, `voxmancer.search`,
  `voxmancer.export.templates` y sus tests.
- Endpoints de §10 y esquemas OpenAPI actualizados.
- UI: búsqueda, panel de análisis (diarización/LLM), lotes y selector de plantilla.
- ADR 0020–0025, requisitos, riesgos, observabilidad y `project_status.md`.
- Informe de validación con resultados medidos o `null` explícito.
