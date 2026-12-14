# Arquitectura

Estado: `M0` — propuesta para revisión. Este documento describe la arquitectura
**recomendada** para el MVP y su evolución. Las decisiones aquí recogidas se
formalizan en ADRs; la primera es
[`adr/0001-project-scope.md`](adr/0001-project-scope.md).

## 1. Conductores y restricciones

| Conductor | Implicación arquitectónica |
|---|---|
| Inferencia local, privacidad por defecto | Ningún componente del camino crítico llama a Internet. Los motores son procesos locales. |
| GPUs compartidas con otros servicios | La VRAM se reserva de forma explícita y limitada; nunca `--gpu-memory-utilization 0.9` por defecto. |
| Servicio CPU permanente de bajo consumo | Un motor CPU (GGUF) puede quedarse residente; el motor GPU se levanta solo si se usa. |
| Motores y hardware heterogéneos | Capa de abstracción de inferencia con capacidades declaradas y adaptadores HTTP. |
| Reproducibilidad y benchmarking | Versiones fijadas por digest/SHA, configuración registrada por job, métricas Prometheus. |
| MVP rápido sin deuda estructural | Monolito modular; sin microservicios, sin cola distribuida, sin base de datos externa. |
| Modelo sin streaming nativo | El "directo" se diseña como segmentación + re-decodificación, nunca como streaming del modelo. |

## 2. Vista de contexto

```mermaid
flowchart LR
    U[Usuario] -->|navegador| WEB[UI web]
    U -->|API key| CLIENT[Clientes / LiteLLM]
    WEB --> API[Voxmancer API]
    CLIENT --> API
    API -->|CLI o HTTP local| ASR1[CrispASR<br/>CPU / GGUF]
    API -->|HTTP local| ASR2[vLLM<br/>GPU]
    API -->|HTTP local| REF[Servidor de referencia<br/>transformers]
    API --> FS[(SQLite +<br/>almacenamiento local)]
    API --> FF[ffmpeg / ffprobe]
    PROM[Prometheus] -->|scrape| API
```

Todos los motores son procesos **fuera** del proceso de la aplicación. La aplicación
nunca importa `torch`, `vllm` ni `transformers`.

## 3. Decisión clave: motores fuera de proceso

El adaptador predeterminado ejecuta CrispASR por CLI y lee su JSON. El
modo residente opcional usa HTTP local y el subconjunto de la API de
transcripción de OpenAI descrito en la sección 13.1.

Motivos:

1. **Aislamiento de dependencias.** vLLM en ROCm exige versiones de Python y PyTorch
   distintas de las de la aplicación; importarlo en el mismo proceso obliga a fijar
   todo el stack a la versión más restrictiva.
2. **Aislamiento de fallos.** Un fallo del driver o un OOM del motor no tumba la API,
   la cola ni la base de datos.
3. **Coexistencia de GPUs.** El operador decide qué motor ocupa qué GPU mediante
   variables de entorno del propio motor (`HIP_VISIBLE_DEVICES`,
   `ZE_AFFINITY_MASK`, `CUDA_VISIBLE_DEVICES`), sin que Voxmancer toque el sistema.
4. **Intercambiabilidad real.** CrispASR, vLLM y el servidor de referencia exponen
   formas compatibles; el adaptador normaliza diferencias.
5. **Presupuesto de dependencias.** La API queda con FastAPI, SQLAlchemy, httpx,
   Pydantic y `prometheus-client`, sin CUDA.

Coste asumido: serialización de resultados por HTTP (despreciable frente a la
inferencia), gestión del ciclo de vida de los procesos (M7) y necesidad de probar
contratos entre versiones de motores.

## 4. Vista de contenedores y componentes

```mermaid
flowchart TB
    subgraph Voxmancer
        direction TB
        API[api<br/>FastAPI]
        JOBS[jobs<br/>cola + worker]
        AUDIO[audio<br/>ffmpeg + validación]
        ENG[engines<br/>registry + adapters]
        STORE[storage<br/>SQLite + ficheros]
        EXPORT[export<br/>txt/json/srt/vtt/md]
        OBS[observability<br/>métricas + logs]
    end
    WEB[ui web] --> API
    API --> JOBS
    API --> STORE
    API --> ENG
    JOBS --> AUDIO
    JOBS --> ENG
    JOBS --> STORE
    API --> EXPORT
    EXPORT --> STORE
    ENG -->|CLI o HTTP local| CRISP[CrispASR]
    ENG -->|HTTP| VLLM[vLLM]
    ENG -->|HTTP| REFS[reference server]
```

### 4.1. Módulos

| Módulo | Responsabilidad | No debe hacer |
|---|---|---|
| `api` | Validación de peticiones, autenticación, serialización, SSE, OpenAPI. | Inferencia, ffmpeg, SQL directo. |
| `jobs` | Máquina de estados, cola persistente, workers, cancelación, reintentos. | Conocer detalles de motores concretos. |
| `live` | Sesiones WebSocket, VAD, segmentación, buffers, parciales y tickets efímeros. | Persistir audio/texto o saltarse el presupuesto de `jobs`. |
| `analysis` | Diarización y análisis LLM como trabajos derivados, con presupuesto y cancelación propios. | Sustituir el texto del ASR o compartir el semáforo de motores. |
| `batches` | Agrupación de jobs, prioridad y estado agregado. | Cambiar el contrato de un job. |
| `search` | Índice FTS5, consultas, snippets y degradación declarada. | Ser la fuente de verdad del texto. |
| `audio` | Validación real, `ffprobe`, extracción/normalización, duración, hash. | Decidir modelo o idioma. |
| `engines` | Registro de motores, capacidades, adaptadores, mapeo de errores. | Lógica de negocio de jobs. |
| `transcripts` | Modelo interno de segmentos/palabras, edición, validación temporal. | Formatear SRT. |
| `export` | TXT, JSON, SRT, VTT, Markdown desde el modelo interno. | Recalcular timestamps. |
| `storage` | Repositorios SQLite, rutas de artefactos, retención, limpieza. | Reglas de negocio. |
| `observability` | Métricas, logging estructurado, salud de motores. | Datos de usuario. |
| `config` | Settings validados al arranque, secretos por entorno. | Valores por defecto inseguros. |

Regla de dependencia: `api → jobs → engines/audio/transcripts → storage`. `engines` no
importa `jobs`. `export` solo depende de `transcripts`.

### 4.2. Estructura de repositorio propuesta (M1)

```text
src/voxmancer/
  api/            # routers, schemas, auth, SSE
  jobs/           # queue, worker, state machine
  live/           # protocol, vad, segmenter, session, tickets, manager
  analysis/       # derived jobs: diarization, llm, schemas, manager
  batches/        # batch model, priority scheduling helpers
  search/         # FTS5 index and queries
  audio/          # probe, extract, normalize
  engines/        # base.py, registry.py, crispasr.py, vllm.py, reference.py
  transcripts/    # models, edit, validation
  export/         # writers and declarative templates
  storage/        # db, repositories, artifacts
  observability/  # metrics, logging, health
  config.py
tests/
  unit/ contract/ integration/ fixtures/
tools/
  reference_server/   # servidor mínimo con transformers (solo validación)
  bench/              # arnés del protocolo de benchmark
docs/
```

## 5. Abstracción de inferencia

### 5.1. Protocolo

```python
class Transcriber(Protocol):
    id: str                     # "crispasr-cpu", "vllm-rocm", "reference"
    capabilities: Capabilities

    async def health(self) -> EngineHealth: ...
    async def transcribe(self, req: TranscriptionRequest, ctx: JobContext) -> TranscriptionResult: ...
    async def cancel(self, request_id: str) -> None: ...
```

`JobContext` transporta el `job_id`, un callback de progreso y un `asyncio.Event` de
cancelación. Ningún adaptador escribe en la base de datos.

### 5.2. Capacidades declaradas

Cada motor declara, en configuración versionada y verificada al arrancar:

| Campo | Ejemplo | Uso |
|---|---|---|
| `models` | `["cohere-transcribe-2.0-nano"]` | Validar `model` antes de encolar. |
| `languages` | los 14 códigos + `auto` | Rechazar idiomas no soportados. |
| `transcript_modes` | `["verbatim","clean"]` | Validar opciones. |
| `segment_timestamps` | `true` | FR-20. |
| `word_timestamps` | `{"supported": true, "resolution_ms": 10, "source": "boundary_head"}` | FR-21/22. |
| `max_audio_seconds` | `null` (chunking interno) | Preflight. |
| `native_streaming` | `false` | Honestidad en la UI y API. |
| `max_concurrency` | `1` (CrispASR), `N` (vLLM) | Control de admisión. |
| `batch` | `false` / `true` | Planificación. |
| `device` | `cpu`, `rocm`, `vulkan`, `xpu`, `cuda` | Enrutado y métricas. |

No se descubre capacidad por introspección del motor: se declara y se comprueba con un
`health` que valide modelo cargado y backend. Una capacidad declarada y no disponible
es un error de configuración visible en `/ready`, no un fallo silencioso.

### 5.3. Normalización de resultados

```json
{
  "schema_version": "1",
  "language": {"requested": "es", "detected": null},
  "duration_s": 123.45,
  "segments": [
    {"index": 0, "start": 0.0, "end": 4.2, "text": "…",
     "words": [{"text": "…", "start": 0.12, "end": 0.44}]}
  ],
  "word_timestamps": {"supported": true, "resolution_ms": 10, "source": "boundary_head"},
  "engine": {"id": "crispasr-cpu", "model": "cohere-transcribe-2.0-nano", "version": "v0.8.57"},
  "warnings": []
}
```

Reglas:

- Los segmentos se construyen a partir de las palabras cuando el motor las da; si no,
  se usan los segmentos del motor. No se inventan palabras.
- `detected` solo se rellena si el motor devuelve la etiqueta. Cohere Transcribe 2.0
  **no la devuelve**: con `language=auto` queda `null` y se advierte.
- Se validan monotonía, solapes y límites antes de persistir.
- Los textos se guardan tal cual llegan (`text_raw`) y las ediciones aparte.

### 5.4. Mapeo de errores

| Condición | Código Voxmancer | HTTP |
|---|---|---|
| Motor no alcanzable / no listo | `engine_unavailable` | 503 |
| Timeout de inferencia | `engine_timeout` | 504 |
| El motor rechaza la petición por formato | `invalid_audio` | 422 |
| Idioma no soportado por el modelo | `unsupported_language` | 422 |
| Parámetro no soportado por el motor | `unsupported_parameter` | 422 |
| Timestamps de palabra no soportados | `unsupported_timestamp_granularity` | 400 |
| Job cancelado | `cancelled` | 409 (si se consulta) |
| Fallo interno inesperado | `internal_error` | 500 |

Los cuerpos de error llevan `code`, `message` y `request_id`. En `/v1/*` se usa la
forma de error de OpenAI; en `/api/v1/*` se usa `application/problem+json` (RFC 9457).

## 6. Selección de motor y enrutado

El MVP registra motores por configuración, no por autodescubrimiento. El registro vive
en `voxmancer.yaml` (ruta configurable con `VOXMANCER_CONFIG`) y las variables de
entorno `VOXMANCER_*` lo sobrescriben para despliegues:

```yaml
engines:
  - id: crispasr-cpu
    type: crispasr
    base_url: http://127.0.0.1:8081
    models: [cohere-transcribe-2.0-nano, cohere-transcribe-2.0]
    device: cpu
  - id: vllm-rocm
    type: vllm
    base_url: http://127.0.0.1:8000
    models: [cohere-transcribe-2.0, cohere-transcribe-2.0-nano]
    device: rocm
```

Reglas:

1. Si la petición nombra `engine`, se usa ese o se falla con `engine_unavailable`.
2. Si no, se aplica la política `routing` (`cpu-first`, `gpu-first`, `quality-first`).
3. `quality-first` prefiere el motor GPU con el modelo de mayor calidad disponible.
4. Si el motor preferido está saturado y otro compatible está libre, se puede
   desbordar **solo** si `allow_fallback=true` y el modelo es equivalente; nunca se
   cambia de modelo ni de cuantización en silencio.
5. El motor y la versión usados se registran en el job y en las métricas.

## 7. Flujo de una transcripción de fichero

```mermaid
sequenceDiagram
    participant C as Cliente
    participant A as API
    participant S as Storage
    participant J as Worker
    participant F as ffmpeg
    participant E as Motor
    C->>A: POST /api/v1/jobs (multipart)
    A->>A: validar tamaño/MIME/duración
    A->>S: guardar audio (nombre generado) + sha256
    A->>S: crear job queued
    A-->>C: 202 {job_id}
    J->>S: reclamar job (atómico)
    J->>F: extraer 16 kHz mono
    J->>E: POST /v1/audio/transcriptions
    E-->>J: texto + segmentos (+palabras)
    J->>S: normalizar, validar, persistir
    J->>S: job succeeded + métricas
    C->>A: GET /api/v1/jobs/{id}
    A-->>C: resultado + estado
```

Puntos de diseño:

- La subida y el job son la misma transacción lógica: si falla el guardado, no queda
  job huérfano.
- El worker reclama con `UPDATE ... WHERE status='queued' ... RETURNING` para evitar
  dobles ejecuciones.
- El audio normalizado se guarda como artefacto temporal y se borra al terminar salvo
  `keep_normalized=true`.
- El resultado se persiste una sola vez y los exports se generan bajo demanda (con
  caché por hash de contenido).

## 8. Máquina de estados del job

```text
queued ──▶ running ──▶ succeeded
   │          │
   │          ├──▶ failed
   │          └──▶ cancelled
   └──▶ cancelled
```

- `queued → running` solo por un worker que ha reclamado el job.
- `running → succeeded` exige resultado persistido y validado.
- Cualquier transición es idempotente; el estado final nunca se reescribe.
- Al arrancar, los jobs `running` se marcan `failed` con `error_code=worker_restart`
  (no se reintentan solos para no duplicar trabajo facturable en GPU).
- `progress` es monótono dentro de un job.

## 9. Persistencia

SQLite en modo WAL, con `busy_timeout`, `foreign_keys=ON` y un único escritor lógico
(la cola de escritura del proceso). Los blobs viven en el sistema de ficheros.

| Tabla | Campos principales |
|---|---|
| `audio_assets` | `id`, `sha256`, `path`, `display_name`, `mime`, `size_bytes`, `duration_s`, `sample_rate`, `channels`, `created_at`, `expires_at` |
| `jobs` | `id`, `audio_id`, `status`, `engine_id`, `model_id`, `language`, `transcript_mode`, `options_json`, `priority`, `progress`, `queued_at`, `started_at`, `finished_at`, `error_code`, `error_message`, `engine_request_id`, `rtf`, `audio_duration_s` |
| `segments` | `job_id`, `idx`, `start_s`, `end_s`, `text_raw`, `text_edited` |
| `words` | `job_id`, `segment_idx`, `idx`, `start_s`, `end_s`, `text`, `confidence` |
| `artifacts` | `job_id`, `kind`, `path`, `size_bytes`, `sha256`, `created_at` |
| `job_events` | `job_id`, `seq`, `ts`, `type`, `payload_json` (retención acotada) |
| `api_keys` | `id`, `name`, `hash`, `scopes`, `created_at`, `last_used_at`, `revoked_at` |
| `analysis_jobs` | `id`, `job_id`, `kind`, `profile`, `status`, `priority`, `progress`, `cancel_requested`, `config_json`, `result_json`, `error_code`, timestamps (M6) |
| `batches` | `id`, `name`, `status`, `priority`, `total_jobs`, contadores, timestamps (M6) |
| `export_templates` | `id`, `name`, `format`, `definition_json`, `created_at` (M6) |
| `segments_fts` | índice FTS5 con contenido externo de `segments` (M6) |
| `schema_migrations` | versión aplicada |

Decisiones:

- No se guardan blobs en SQLite (fragmentación y backups).
- Los nombres de fichero en disco son ULID/hash; `display_name` es solo para la UI y
  se sanea.
- `sha256` permite deduplicar subidas (FR-57) y cachear exports.
- SQLite es suficiente para un host y decenas de miles de jobs. M6 añade lotes,
  índice FTS5 y derivados; si la escritura concurrente o el tamaño lo exigen, se
  reevalúa PostgreSQL con evidencia (R-18).
- `jobs.audio_id` es nullable desde M6: una sesión Live persistida no tiene audio en
  el servidor. `jobs.source` distingue `file`/`live` y `integrity_json` conserva
  huecos, pausas y segmentos perdidos.

## 10. API

### 10.1. Superficie nativa

| Método | Ruta | Propósito |
|---|---|---|
| `POST` | `/api/v1/jobs` | Crear job (multipart o `audio_id`) |
| `GET` | `/api/v1/jobs` | Listar con filtros y cursor |
| `GET` | `/api/v1/jobs/{id}` | Estado + metadatos |
| `GET` | `/api/v1/jobs/{id}/result` | Resultado normalizado |
| `GET` | `/api/v1/jobs/{id}/events` | SSE de progreso/estado |
| `POST` | `/api/v1/jobs/{id}/cancel` | Cancelar |
| `POST` | `/api/v1/jobs/{id}/retry` | Reintentar |
| `PATCH` | `/api/v1/jobs/{id}/segments/{idx}` | Editar texto de un segmento |
| `GET` | `/api/v1/jobs/{id}/export/{fmt}` | TXT/JSON/SRT/VTT/MD |
| `DELETE` | `/api/v1/jobs/{id}` | Borrar job y artefactos |
| `GET` | `/api/v1/engines` | Motores y capacidades |
| `GET` | `/api/v1/models` | Modelos disponibles |
| `GET` | `/api/v1/system` | Versión, recursos, estado |
| `PUT` | `/api/v1/settings/resident` | Administración del plazo de descarga por inactividad (§13.1) |
| `GET` | `/health` | Liveness |
| `GET` | `/ready` | Readiness (motores) |
| `GET` | `/metrics` | Prometheus |

### 10.2. Superficie OpenAI-compatible

`POST /v1/audio/transcriptions` con `multipart/form-data`. El contrato exacto se
normativiza en [ADR 0005](adr/0005-openai-compatibility.md); resumen:

| Parámetro | Comportamiento |
|---|---|
| `file`, `model` | Requeridos |
| `language` | 14 códigos o `auto`; otro valor → 422 `unsupported_language` |
| `prompt` vacío / `hotwords` vacío | Aceptado, no-op |
| `prompt` no vacío / `hotwords` no vacío | **422** `unsupported_parameter` |
| `temperature=0` | Aceptado si equivale al greedy efectivo |
| `temperature>0` | **422** salvo que el motor declare sampling real |
| `response_format` | `json`, `text`, `verbose_json`, `srt`, `vtt`; `diarized_json` → 422 |
| `timestamp_granularities[]=word` | Solo con `verbose_json` y motor con palabras; si no, 422 |
| `timestamp_granularities[]=segment` | Aceptado (comportamiento por defecto) |
| `stream=true` | **422**: el modelo no tiene streaming nativo |
| Desconocidos | 422 o extensión documentada; nunca se ignoran en silencio |

`verbose_json` devuelve `task`, `language`, `duration`, `text`, `segments`, `words`
cuando el motor las produce y un array `warnings` con `{code, message, parameter?}`.
Las advertencias no sustituyen a un 422 cuando la petición pide algo imposible.

Limitaciones conocidas y documentadas:

- El modelo no acepta prompts de vocabulario; no se simula.
- `language=auto` no devuelve etiqueta de idioma detectado.
- La resolución de palabras depende del motor (10 ms con CrispASR y transformers,
  80 ms con vLLM) y se declara en la respuesta.
- En este endpoint la petición es síncrona: el trabajo se ejecuta dentro de la
  petición HTTP, con timeout y tamaño máximos. Para ficheros largos se recomienda la
  API nativa de jobs.
- El código de error es **422** (no 400) para parámetros no soportados; se documenta
  como diferencia deliberada con OpenAI.

### 10.3. Compatibilidad

- OpenAPI 3.1 generado y versionado en `docs/openapi.json` (a partir de M2).
- Versionado por prefijo (`/api/v1`) y `schema_version` en el JSON de resultado.
- Cambios incompatibles: nuevo prefijo o nueva `schema_version`, nunca silenciosos.
- **LiteLLM:** provider `openai` con `api_base` apuntando a Voxmancer. Los tests de
  contrato de M2 cubren transcripción, formatos y propagación del 422; no se convierte
  un error en 200 para complacer al cliente.
- Las diferencias con OpenAI están documentadas en
  [ADR 0005](adr/0005-openai-compatibility.md) y en la guía de integración.

### 10.4. Live WebSocket (M5)

| Método | Ruta | Propósito |
|---|---|---|
| `POST` | `/api/v1/live/tickets` | Ticket efímero, un solo uso, scope `write` |
| `GET` | `/api/v1/live/config` | Protocolo, límites, VAD y motores |
| `GET` | `/api/v1/live` (upgrade) | Sesión en directo; `hello` en el primer mensaje |

- El primer mensaje es un `hello` JSON con el ticket; **la clave API nunca va en la
  URL**. El audio se envía en binario con una cabecera `<uint32 sequence, uint32
  flags>` y PCM s16le mono a 16 kHz.
- El servidor responde `ready`, `state`, `partial`, `final`, `warning`, `error`,
  `stats`, `pong` y `completed`. Los parciales se reemplazan por
  `(segment_id, revision)`; los finales son inmutables para su segmento.
- Cohere no tiene streaming nativo: el VAD cierra segmentos y cada segmento se
  transcribe con el mismo motor fuera de proceso que un job. La sesión comparte el
  semáforo de motor de `jobs` (ADR 0018).
- Live entrega solo definitivos por defecto. Con parciales, espera un segundo de
  audio y respeta el intervalo y la capacidad de la cola antes de copiar el PCM.
  Calcula la espera desde la copia. Comprueba el cierre del segmento antes y
  después de adquirir el semáforo para omitir parciales pendientes obsoletos.
  Un parcial ya en ejecución puede terminar mientras espera el definitivo.
- En parciales de hasta 5 s, `VOXMANCER_CRISPASR_FAST_PARTIALS=true` (por defecto)
  permite omitir la reorganización de pesos mediante `CRISPASR_GGUF_REPACK=0`
  solo en el proceso hijo. Se respeta un valor explícito del operador.
  El texto o los tiempos provisionales pueden variar. Los definitivos y archivos
  mantienen la configuración habitual. [Medición local](benchmarks/short_latency.md).
- Al desconectar, una única tarea cancela y recoge el envío y la recepción,
  cierra la sesión y libera la conexión incluso si se cancela el manejador WebSocket.
  La persistencia del resultado sigue siendo opcional (ADR 0024).

### 10.5. Funcionalidades avanzadas (M6)

| Método | Ruta | Propósito |
|---|---|---|
| `POST` | `/api/v1/jobs/{id}/analysis` | crea derivado (`diarization`/`llm`) |
| `GET` | `/api/v1/jobs/{id}/analysis` | derivados del job |
| `GET` | `/api/v1/analysis/{id}` | estado/resultado derivado |
| `POST` | `/api/v1/analysis/{id}/cancel` | cancelación del derivado |
| `GET` | `/api/v1/jobs/{id}/diarization` | turnos y hablante por segmento |
| `POST/GET` | `/api/v1/batches` | crear/listar lotes |
| `GET` | `/api/v1/batches/{id}` | detalle y progreso |
| `POST` | `/api/v1/batches/{id}/cancel` | cancelar el lote |
| `GET` | `/api/v1/search` | búsqueda FTS5 |
| `GET/POST/DELETE` | `/api/v1/export-templates` | plantillas declarativas |
| `GET` | `/api/v1/jobs/{id}/export/{fmt}?template=` | exportación avanzada |

- Los derivados usan `analysis_jobs` y `AnalysisManager`, con presupuesto y
  cancelación independientes del ASR (ADR 0022). No bloquean el semáforo de motor ni
  el de Live.
- La diarización es post-proceso opcional, CPU-capable, con etiquetas `S1..Sn`; no
  representa identidades (ADR 0020).
- El LLM habla `POST {base_url}/chat/completions`, está desactivado por defecto y
  pasa por loopback salvo autorización explícita. M8 añade selección por grabación,
  catálogo mediante `GET {base_url}/models`, consentimiento por petición remota
  y credenciales de administración en un fichero de secretos separado. Véanse
  el [contrato M8](m8.md) y el [ADR 0030](adr/0030-ai-providers.md).
- La búsqueda usa FTS5 con degradación `LIKE` declarada (ADR 0025); las plantillas
  son JSON cerrado sin ejecución.
- La persistencia Live es opt-in y materializa un job `source=live` con integridad
  (ADR 0024).

## 11. Observabilidad

- `prometheus-client` en la API; los motores exponen sus propias métricas cuando las
  tienen (vLLM en `/metrics`) y se recolectan por separado.
- Logging JSON con `request_id`, `job_id`, `engine_id`, `model_id`, `duration_ms`,
  `status`. Nunca texto transcrito, nombres de fichero de usuario ni audio.
- Métricas de proceso: RSS, CPU, VRAM y utilización GPU leídas de fuentes reales
  (`/proc`, `rocm-smi --json`, `xpu-smi stats`, `nvidia-smi`), con etiqueta de fuente.
- Si una métrica no está disponible, se omite (`null` en la API); nunca se emite 0
  como si fuera una medida.
- Latencia hasta el primer segmento: en motores no streaming se define como el tiempo
  hasta el primer segmento del primer chunk completado; se documenta la definición en
  cada resultado.

## 12. Seguridad y privacidad

Modelo de amenazas del MVP:

| Amenaza | Mitigación |
|---|---|
| Exposición accidental en LAN | Bind a `127.0.0.1` por defecto; API key obligatoria si `host != loopback`. |
| Fichero malicioso | Validación MIME real, `ffprobe`, límites de tamaño/duración, nombres generados, sin shell. |
| Agotamiento de recursos | Cuotas de subida, límite de jobs en cola, concurrencia por motor, timeouts, presupuesto de VRAM. |
| Fuga en logs | Política de logging sin contenido; tests que inspeccionan los logs de un job. |
| Robo de API key | Hash en reposo, comparación en tiempo constante, `last_used_at`, revocación. |
| Descarga de modelos no verificada | Descarga explícita, revisión de origen y hash documentado (M1/M7). |

No hay multiusuario en el MVP: una instalación = un operador. Los jobs no se aíslan
entre usuarios porque no hay usuarios.

En despliegues en red, TLS se termina en un proxy inverso (Caddy/nginx); la API no
implementa TLS en proceso. `/metrics` requiere scope `read` cuando la auth está activa.

## 13. Despliegue

### 13.1. Topología A — solo CPU (servicio permanente)

```text
voxmancer-api  ──CLI local──▶  crispasr -m modelo.gguf -f audio.wav -ojf …
(127.0.0.1:8080)               (un proceso por inferencia)
```

- La API permanece activa. Con el adaptador predeterminado `crispasr-cli`
  cada llamada carga el GGUF y libera su proceso al terminar.
- Las subidas y las entradas directas de la CLI pasan por `ffprobe`. Solo para
  los WAV generados por FFmpeg tras la ingesta o por el escritor de Live se usa
  `wave` para comprobar 16 kHz, mono, 16 bits, presencia de la última muestra y
  duración. La marca interna `normalized_pcm` nunca procede del cliente.
- En Linux se espera la salida de FFmpeg o del motor mediante `pidfd` y `poll`.
  Si el sistema impide abrir el descriptor se mantiene el sondeo periódico.
  En ambos casos se comprueba la cancelación cada 50 ms como máximo durante la espera.

#### Opción residente en Linux

Para activarla se selecciona `VOXMANCER_ENGINE=crispasr-server` antes de
arrancar la API. Conviene vaciar la cola antes de cambiar de motor. Los
trabajos conservan el identificador de motor con el que se crearon. El
comando de transcripción de un fichero desde la terminal sigue usando el CLI.

El [ADR 0028](adr/0028-resident-workers.md) describe la supervisión y las
garantías. Se carga una copia por proceso bajo demanda. Live y archivos
comparten el menor de `VOXMANCER_CRISPASR_MAX_CONCURRENCY` y el presupuesto
global de inferencia. Este último usa `VOXMANCER_MAX_CONCURRENT_INFERENCE`
o, si vale cero, `VOXMANCER_MAX_CONCURRENT_JOBS`. Los valores de despliegue
permiten una inferencia. Para dos copias en paralelo se pueden fijar ambos
límites a 2. Para que dos archivos puedan procesarse a la vez también se
requieren al menos dos trabajadores de archivos.

Cada proceso HTTP usa una clave efímera en su entorno y solo escucha en
`127.0.0.1`. No se publica un puerto adicional. El servidor recibe el mismo
`--threads` y hereda `OMP_NUM_THREADS` igual que el CLI. Cambiar solo el
entorno de uno puede modificar los tiempos de palabra. Las peticiones `clean`
se ejecutan por CLI tras liberar la copia asignada. La optimización
`VOXMANCER_CRISPASR_FAST_PARTIALS` del CLI no se aplica a los pesos residentes.
El límite de RSS por proceso es `VOXMANCER_CRISPASR_WORKER_MEMORY_MIB`
(1536 MiB). El mínimo de RAM libre es `VOXMANCER_CRISPASR_MIN_AVAILABLE_MIB`
(1024 MiB). Ambos son límites supervisados por muestreo. El operador debe
dimensionarlos para su GGUF y el número de copias.

**Tiempo de inactividad.** `VOXMANCER_CRISPASR_IDLE_TIMEOUT_S` admite
enteros de 1 a 86400 y vale 300 por defecto. El reloj comienza al terminar
la última inferencia de cada copia. El supervisor comprueba las copias libres
cada 500 ms y antes de reutilizarlas. También libera copias si falta RAM.
Una petición posterior vuelve a cargar el modelo. El vencimiento por
inactividad nunca cancela una inferencia activa.

`GET /api/v1/system` devuelve `resident: null` en los demás modos. En el
modo residente devuelve el plazo efectivo, el del entorno, el indicador de
personalización, el número de copias cargadas y permitidas y si el usuario
puede editar. `PUT /api/v1/settings/resident` requiere `admin`. El cuerpo
`{"idle_timeout_s":90}` modifica el plazo de toda la instalación en vivo,
incluidas copias ya inactivas. Con `{"idle_timeout_s":null}` se restaura el
valor del entorno. El fichero privado `preferences/resident.json` del
directorio de datos se reemplaza de forma atómica y se incluye en el backup.
El valor personalizado prevalece al reiniciar hasta que se restaure.

La API devuelve 422 por formato o rango incorrectos, 401/403 por credenciales
o alcance insuficientes, 409 `resident_unavailable` si el modo está inactivo
y 503 `settings_write_failed` si no puede guardar el cambio. Ante fallo de
escritura se mantiene el plazo anterior.

### 13.2. Topología B — GPU para alta calidad (hardware futuro)

> La R9700 es hardware futuro. Esta topología está diseñada y documentada, pero no se
> despliega en M1.

```text
voxmancer-api ──HTTP──▶ vllm serve --model cohere-transcribe-2.0-vllm
```

- El operador fija la VRAM máxima del motor; Voxmancer solo valida y mide.
- El motor puede ser compartido con otros servicios; no se asume exclusividad.

### 13.3. Topología C — híbrida

- `crispasr-cpu` como motor por defecto para jobs pequeños/continuos.
- `vllm-rocm` para `quality-first`, ficheros largos o lotes.
- Un solo registro de motores y una política de enrutado; sin duplicar API.

M7 añadirá Docker/Compose, pero el diseño no depende de contenedores: los motores se
pueden ejecutar como procesos locales o como contenedores accesibles por HTTP.

## 14. Concurrencia y gestión de recursos

- Cola FIFO persistente; `max_concurrency` global y por motor.
- Motor CPU: concurrencia 1 por instancia (el servidor de CrispASR serializa por
  mutex). `--server-workers N` da concurrencia pero carga N copias del modelo en
  RAM/VRAM y solo para peticiones con idioma explícito y sin posprocesado compartido;
  en CPU suele no aportar. Varios jobs CPU requieren réplicas con memoria dimensionada
  o un motor que soporte paralelismo real.
- La concurrencia del adaptador CLI es explícita: `VOXMANCER_CRISPASR_MAX_CONCURRENCY`
  (por defecto 1) declara cuántos jobs puede ejecutar el motor a la vez. Cada job
  concurrente es un proceso `crispasr` independiente con su propia copia de los pesos,
  así que la RAM escala con el nivel y no interviene GPU; solo se sube con un
  presupuesto de memoria medido (M4.4, `tools/bench/concurrency.py`).
- Motor GPU (cuando la R9700 esté disponible): concurrencia la que declare el
  operador; vLLM hace batching continuo, pero cada petición larga ocupa el encoder. Se
  limita por `max_num_seqs` y por presupuesto de VRAM.
- Admisión: si la cola supera `max_queue_depth`, se devuelve 429 con `Retry-After`.
- Presupuesto de VRAM: `VOXMANCER_ENGINE_GPU_MEMORY_FRACTION` documenta y verifica el
  límite; no se cambia la configuración del motor en caliente.
- Cancelación: el scheduler activa un `threading.Event`; el adaptador termina el
  grupo de proceso (SIGTERM, 2 s de gracia, SIGKILL) y espera su reaping antes de
  devolver. El semáforo del motor no se libera hasta que el proceso ha terminado.
  Cancelar una tarea asyncio no detiene el hilo: por eso el scheduler registra los
  hilos y `stop()` espera a que terminen.
- **Live (M5):** cada segmento adquiere el **mismo** semáforo de motor que un job por
  archivo; no hay un presupuesto paralelo. Las colas de audio, segmentos y eventos son
  acotadas. Si el motor no sigue el ritmo, el servidor rechaza frames con
  `buffer_overflow`, avisa y termina con `overloaded` si persiste; no descarta audio en
  silencio. No hay prioridad estricta ni preempción en v1 (ADR 0018).

### 14.1. Garantías del scheduler en M2.13

- Una sola instancia del scheduler por directorio de datos; `flock` sobre
  `data/.scheduler.lock` impide arrancar una segunda.
- Reclamación CAS (`UPDATE ... WHERE status='queued'`); un job se ejecuta una vez.
- Estado y evento se escriben en la misma transacción; `UNIQUE(job_id, seq)`.
- El contrato de motor exige `transcribe_controlled(cancel_event, timeout_s)`: no se
  libera el semáforo hasta que el proceso hijo termina.
- La extracción FFmpeg usa el mismo contrato de cancelación y grupo de proceso.
- `stop()` espera a los hilos registrados; el lock de instancia solo se libera si
  no queda ningún proceso controlado por Voxmancer. Un SIGKILL no ejecuta este
  apagado: el siguiente arranque recupera los jobs como `worker_restart`.
- El cuerpo HTTP se limita contando bytes reales en ASGI, con presupuesto separado
  para el overhead multipart; el límite del fichero se valida sobre el contenido.
- La revisión Alembic se compara con los heads del código; nunca se migra sola.
- Las verificaciones Argon2 se acotan con un semáforo y siguen fuera del event loop.
- Los eventos terminales de espera se eliminan al terminar; no crecen sin límite.
- El arranque elimina audio y temporales huérfanos antes de aceptar peticiones.
- SQLite serializa escritores; es suficiente para este MVP de una instancia.

## 15. Modos de fallo y degradación

| Fallo | Comportamiento |
|---|---|
| Motor GPU no disponible | Jobs GPU fallan con `engine_unavailable`; `/ready` 503; motor CPU sigue operativo. |
| VRAM insuficiente al cargar | El motor no arranca; Voxmancer lo reporta y no enruta. |
| Motor tarda demasiado | Timeout por job, estado `failed`, worker liberado. |
| ffmpeg no puede decodificar | `invalid_audio`, sin job persistido o job `failed` con código. |
| Reinicio de la API | Jobs `running` → `failed(worker_restart)`; `queued` se reanudan. |
| Disco lleno | Subidas rechazadas con 507; limpieza de temporales prioritaria. |
| SQLite bloqueada | Reintento con backoff acotado; error 503 si persiste. |

## 16. Alternativas descartadas

| Alternativa | Motivo del descarte (en MVP) |
|---|---|
| Microservicios (API, worker, audio, export separados) | Sin necesidad de escalado independiente; coste operativo y de trazabilidad alto. Se reevalúa si hay más de un host o aislamiento de GPU. |
| Celery + Redis/RabbitMQ | Dependencia externa para una cola que SQLite resuelve en un host. |
| Importar `transformers`/`vllm` en la API | Acopla versiones de Python/PyTorch y hace que un OOM del motor tumbe la API. |
| Usar LiteLLM como gateway interno | LiteLLM es un proxy, no un motor; añade salto y configuración. Se mantiene como cliente de compatibilidad, no como componente. |
| `llama.cpp` upstream para Cohere ASR v2 | No soporta la arquitectura; CrispASR es el fork que la implementa. Confundirlos llevaría a una integración inexistente. |
| SGLang en MVP | Soporte de esta arquitectura sin validar; añade un tercer stack. Se evalúa en M4. |
| PostgreSQL en MVP | Un solo host, un solo escritor; SQLite es suficiente y más simple. |
| WebSocket como único canal de progreso | SSE cubre el caso unidireccional con menos complejidad; WebSocket se reserva para M5. |
| Guardar audio en SQLite | Blobs grandes, backups y VACUUM problemáticos. |

## 17. Evolución

- **M2–M4:** se mantiene el monolito; se añaden motores y métricas.
- **M5:** el modo directo añade un canal WebSocket y un pipeline VAD; el motor sigue
  siendo offline y se re-decodifica por segmentos.
- **M6:** lotes y diarización pueden justificar un worker separado y un almacén de
  artefactos; se decide con datos de carga.
- **M7:** contenedores, Compose y despliegue nativo; los motores se fijan por digest.

La extracción de un servicio solo se hará cuando exista una razón medida (más de un
host, necesidad de aislar GPU, o cuello de botella del escritor de SQLite).
