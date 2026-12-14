# Requisitos

Estado: `M0` — propuesta para revisión. Los requisitos marcados con `[MVP]` entran en
el alcance de M1–M4; el resto se planifica para hitos posteriores.

Convenciones:

- Prioridad MoSCoW: `M` (must), `S` (should), `C` (could), `W` (won't, fuera de alcance).
- `Aceptación` debe ser verificable con un test, una medición o una inspección.
- Los objetivos numéricos son **metas a validar**, no resultados. Se confirman o se
  corrigen con el protocolo de `docs/benchmark_protocol.md`.

## 1. Alcance del producto

Voxmancer transcribe audio y vídeo en local, con modelos abiertos, exponiendo una API
estable y una interfaz web independiente del motor. El MVP prioriza transcripción de
ficheros por lotes y un servicio CPU permanente de bajo consumo. La transcripción en
directo y la diarización quedan fuera del MVP.

Fuera de alcance en MVP (W): diarización, identificación de hablantes, resumen con
LLM, traducción, edición colaborativa multiusuario, clustering, autenticación OIDC,
ejecución en Kubernetes, aplicación móvil nativa.

## 2. Requisitos funcionales

### 2.1. Entrada y preprocesado

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-01 | M | Subir audio/vídeo por la API y la interfaz web (drag & drop y selector de fichero). | Un WAV de 10 s sube y crea un job en estado `queued`; la UI muestra el nombre y el tamaño. |
| FR-02 | M | Aceptar WAV, MP3, FLAC, OGG, M4A, MP4 y WebM. | Cada formato de la lista, con un fixture válido, produce una transcripción no vacía; un fichero corrupto devuelve `invalid_audio` sin crear job. |
| FR-03 | M | Extraer audio y normalizar a 16 kHz mono PCM antes de inferir; conservar la duración original. | `ffprobe` de entrada y salida coinciden en duración con tolerancia ≤ 50 ms; el motor recibe siempre 16 kHz mono. |
| FR-04 | M | Rechazar entradas que superen límites configurables de tamaño y duración. | Un fichero por encima del límite devuelve `413`/`payload_too_large` y no consume disco más allá del límite. |
| FR-05 | M | Detectar y rechazar ficheros sin pista de audio. | Un MP4 sin audio devuelve `no_audio_stream`. |
| FR-06 | S | Aplicar `loudnorm` opcional (off por defecto) y registrar que se aplicó. | Con la opción activa, la medición LUFS del audio normalizado cae en el rango configurado; el resultado incluye `preprocessing.loudnorm=true`. |
| FR-07 | S | Soportar vídeo de larga duración sin cargar el fichero completo en memoria. | Un MP4 de 2 h se procesa con RSS del proceso API estable (±10 %) durante la extracción. |

### 2.2. Configuración de la transcripción

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-10 | M | Seleccionar modelo (`cohere-transcribe-2.0`, `cohere-transcribe-2.0-nano`). | La petición con cada `model` usa el adaptador/motor correspondiente y lo refleja en la respuesta. |
| FR-11 | M | Seleccionar idioma entre los 14 soportados o `auto`. | Un audio en español con `language=es` y con `auto` produce texto; `auto` se registra como tal en el resultado. |
| FR-12 | M | Modo de transcripción `verbatim` y `clean`. | Un fixture con muletillas produce diferencias entre ambos modos y el modo queda registrado. |
| FR-13 | S | Seleccionar motor/dispositivo (p. ej. `crispasr-cpu`, `vllm-rocm`) cuando haya más de uno disponible. | La petición con un motor no disponible devuelve `engine_unavailable` con la lista de motores válidos. |
| FR-14 | C | Ajustes de decodificación (beam size, temperatura) expuestos solo si el motor los soporta. `temperature=0` se acepta si equivale al greedy efectivo; valores no soportados devuelven 422. | Un parámetro no soportado devuelve `unsupported_parameter`; nunca se aplica en silencio un valor distinto. |

### 2.3. Resultados y timestamps

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-20 | M | Devolver texto por segmento con `start`/`end` en segundos. | En un fixture de 30 s, los segmentos son monótonos, no solapan y `end <= duration + 0.05`. |
| FR-21 | M | Devolver timestamps por palabra cuando el motor los soporte, indicando la resolución real (10 ms u 80 ms). | El resultado incluye `word_timestamps.resolution_ms` y `word_timestamps.source`; los tests verifican el valor por motor. |
| FR-22 | M | No inventar timestamps por palabra si el motor no los produce. | Con un motor sin soporte, `words` es `null` y `word_timestamps.supported=false`; nunca se interpolan palabras. |
| FR-23 | S | Permitir editar el texto de un segmento y persistir la edición separada del resultado original del motor. | `PATCH` de segmento guarda `text_edited` y conserva `text_raw`; el export usa el texto editado. |
| FR-24 | S | Exportar TXT, JSON, SRT, VTT y Markdown. | Cada exportación se valida contra un esquema/fixture; SRT/VTT se reproducen en VLC sin errores y con cues ordenadas. |
| FR-25 | S | Exportar JSON con el esquema estable documentado (`schema_version`). | Un test de contrato congela el esquema; cambios incompatibles requieren nueva `schema_version`. |
| FR-26 | C | Exportar solo un rango temporal o una selección de segmentos. | El export filtrado contiene únicamente el rango solicitado, con tiempos absolutos. |

### 2.4. Ejecución de jobs

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-30 | M | Encolar jobs y ejecutarlos en segundo plano con estado persistente. | Reiniciar el proceso deja los jobs `queued`/`running` en un estado consistente (`queued` o `failed` con motivo) y no pierde los completados. |
| FR-31 | M | Exponer progreso (0–100 o por segmento) y estado (`queued`, `running`, `succeeded`, `failed`, `cancelled`). | La UI muestra progreso creciente en un audio de 5 min; la API coincide con el estado final. |
| FR-32 | M | Cancelar un job en cola o en ejecución. | Cancelar en ejecución libera el worker en ≤ 5 s (objetivo) y el estado final es `cancelled`; no se publica resultado parcial como completo. |
| FR-33 | S | Reintentar un job fallido sin volver a subir el audio (si el fichero se conserva). | El reintento crea un job nuevo con el mismo `audio_id` y distinto `job_id`. |
| FR-34 | S | Límite de concurrencia configurable y cola FIFO con prioridad opcional. | Con concurrencia 1 y 3 jobs, el orden de inicio es FIFO y nunca hay más de 1 en `running`. |
| FR-35 | C | Pausar la cola (drenaje) para mantenimiento. | Con la cola pausada no arrancan jobs nuevos; los que están en ejecución terminan. |

### 2.5. Historial y reproducción

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-40 | S | Listar jobs con filtros por estado, modelo, idioma y fecha; paginación. | `GET /api/v1/jobs?status=failed&limit=20` devuelve como máximo 20 y un cursor válido. |
| FR-41 | S | Reproducir el audio sincronizado con los segmentos en la UI. | Al pulsar un segmento, el reproductor salta a `start` (±100 ms) y resalta el segmento activo. |
| FR-42 | C | Eliminar un job y sus artefactos, respetando la política de retención. | Tras el borrado, `GET` devuelve 404 y los ficheros asociados ya no existen en disco. |
| FR-43 | C | Buscar texto dentro del historial (FTS de SQLite). | La búsqueda encuentra una palabra de un fixture y no devuelve jobs borrados. |

### 2.6. API

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-50 | M | Exponer API REST versionada con OpenAPI 3.1 generado y publicado. | `GET /openapi.json` valida contra OpenAPI 3.1; el fichero se versiona en el repo. |
| FR-51 | M | Implementar `POST /v1/audio/transcriptions` compatible con OpenAI en el subconjunto documentado. | El cliente oficial `openai` (Python) transcribe con `response_format=json`, `text`, `verbose_json`; los campos coinciden con el contrato. |
| FR-52 | M | Soportar `response_format` `json`, `text`, `verbose_json`, `srt`, `vtt` en el endpoint compatible. | Cada formato devuelve `Content-Type` correcto y cuerpo válido. |
| FR-53 | S | Soportar `timestamp_granularities[]=word` en `verbose_json` solo cuando el motor lo permita. | Con motor con palabras, la respuesta incluye `words`; con motor sin palabras, devuelve 400 `unsupported_timestamp_granularity` (no una lista vacía silenciosa). |
| FR-54 | S | Endpoint nativo de jobs con historial, progreso, cancelación y edición. | Cubierto por FR-30..FR-43 vía `/api/v1`. |
| FR-55 | S | Autenticación por API key configurable, desactivada por defecto en loopback. | Con auth activa, sin cabecera devuelve 401; con clave válida, 200; la clave no aparece en logs. |
| FR-56 | C | Progreso en tiempo real por SSE (`/api/v1/jobs/{id}/events`). | El cliente recibe al menos `queued`, `running`, `progress`, estado final; reconexión no duplica eventos. |
| FR-57 | C | Idempotencia de subida mediante hash SHA-256 opcional. | Subir dos veces el mismo fichero con `Idempotency-Key` devuelve el mismo `audio_id`. |
| FR-58 | M | Contrato OpenAI explícito: `prompt`/`hotwords` no vacíos no soportados → 422; vacíos/defaults aceptados; `temperature=0` aceptado; `stream=true` → 422; `diarized_json` → 422. | Una tabla de tests cubre cada caso y el cuerpo de error incluye `code` y `param`. |
| FR-59 | M | Compatibilidad con LiteLLM mediante provider `openai` y `api_base` propio, sin simular capacidades. | Un test levanta LiteLLM en local contra un motor falso y verifica transcripción, formatos y propagación del 422. |
| FR-63 | M | Documentar las diferencias con la API de OpenAI (códigos, campos no soportados, timestamps). | La guía y OpenAPI listan cada diferencia; no hay campos "aceptados y ignorados" sin aviso. |

### 2.7. Estado del servicio

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-60 | M | `GET /health` (liveness) y `GET /ready` (motores cargados). | `/health` responde 200 con el proceso vivo; `/ready` responde 503 si el motor configurado no está disponible. |
| FR-61 | S | `GET /api/v1/system` con versión, motores disponibles, modelos, GPU detectadas y uso de recursos. | Devuelve datos reales del host; si una métrica no está disponible, `null` con motivo, nunca un valor inventado. |
| FR-62 | S | La UI muestra estado del servicio y recursos. | La vista de estado refleja los mismos valores que `/api/v1/system`. |

### 2.8. Transcripción en directo (M5, no MVP)

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-70 | W (MVP) | Captura de micrófono y audio del sistema. | — |
| FR-71 | W (MVP) | VAD y segmentación dinámica. | — |
| FR-72 | W (MVP) | WebSocket con resultados parciales y definitivos, etiquetados como parciales. | — |
| FR-73 | W (MVP) | Grabación opcional del audio original. | — |

Nota: Cohere Transcribe 2.0 **no tiene streaming nativo**. Cualquier modo "directo"
será segmentado (VAD + re-decodificación) y así debe presentarse en la UI y en la API.

### 2.9. Funcionalidades avanzadas (M6)

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-80 | S | Diarización local opcional como post-proceso del audio completo; CPU-capable y sin GPU obligatoria. | Con el extra instalado y modelos locales, un job produce turnos; sin extra, `diarization_unavailable` (nunca hablantes inventados). |
| FR-81 | M | Las etiquetas de hablante son clústeres (`S1..Sn`), no identidades; el texto original y los timestamps del ASR no se modifican. | El resultado conserva `text_raw` y tiempos; un test comprueba que diarizar no cambia el texto; no hay nombres ni embeddings persistidos. |
| FR-82 | M | Análisis LLM mediante API compatible con OpenAI, con endpoint, modelo, autenticación, timeout y límites de contexto configurables; sin proveedor obligatorio. | Un servidor falso compatible con `/chat/completions` produce un resultado validado; LiteLLM/llama.cpp/vLLM son intercambiables por configuración. |
| FR-83 | M | Los trabajos LLM tienen ciclo de vida, presupuesto de concurrencia y cancelación propios; no ocupan un slot ASR mientras esperan. | Un LLM lento no retrasa un job ASR concurrente; cancelar el derivado no altera el job de origen. |
| FR-84 | S | Transcripciones que exceden el contexto se segmentan semánticamente y se consolidan jerárquicamente. | Una transcripción mayor que el presupuesto genera varios bloques y un resultado consolidado con citas válidas. |
| FR-85 | M | Los resultados estructurados se validan por esquema; las citas deben existir; responsables y fechas no se inventan. | Respuestas malformadas o con citas inexistentes fallan o se descartan con aviso; `owner`/`due_date` son `null` si no constan. |
| FR-86 | S | Lotes de jobs con prioridad, progreso agregado y cancelación; FIFO dentro de la misma prioridad. | Con prioridades 10 y 0, el 10 empieza antes; dentro de la misma prioridad se respeta el orden; cancelar el lote solo afecta a no terminales. |
| FR-87 | S | Persistencia explícita opt-in de una sesión Live finalizada, conservando texto, timestamps, integridad, segmentos perdidos, configuración y modelo. | Sin `persist=true` no se crea nada; con él, el job materializado conserva todos los campos y marca `completed_incomplete` cuando aplica. |
| FR-88 | S | Búsqueda en el historial con FTS5, filtros, ranking y snippets, excluyendo jobs borrados; degradación declarada si FTS5 no existe. | La búsqueda encuentra un término y un acento; una edición actualiza el índice; sin FTS5, `/api/v1/system` declara `like`. |
| FR-89 | S | Plantillas declarativas y exportaciones avanzadas con hablantes, resumen, decisiones, tareas y trazabilidad; HTML escapado. | Una plantilla `meeting_minutes` exporta MD/HTML con citas; una sección inválida se rechaza; el HTML escapa `<script>`. |
| FR-90 | M | Los datos derivados (diarización, resúmenes, actas, índices) tienen la misma retención, autenticación, borrado y limpieza que el resto. | Borrar el job elimina derivados y artefactos; el TTL de artefactos los borra; los endpoints exigen scope. |
| FR-91 | S | La evaluación de resúmenes usa criterios verificables (fidelidad, cobertura, responsables, fechas, omisiones, sustento, trazabilidad) y separa automático de humano. | Informe con referencias humanas; ninguna conclusión se basa solo en la opinión de otro LLM. |

### M8 — Inteligencia y proveedores de IA

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| FR-92 | M | Administración de proveedores compatibles con OpenAI desde Ajustes. | Solo admin puede guardar, probar, cambiar el predeterminado y eliminar. El catálogo no recibe transcripciones. |
| FR-93 | M | Selección por grabación y consentimiento por envío remoto. | Sin permiso del operador, aceptación explícita y revisión vigente no se envía texto. |
| FR-94 | M | Resumen ejecutivo, acta, tareas, apuntes, instrucciones y chat con citas. | El chat descarta respuestas sin citas válidas y solo acepta contexto de la misma grabación y revisión de proveedor. |
| FR-95 | M | Historial de análisis y consumo. | La web muestra el modelo y los tokens declarados por el proveedor cuando están disponibles. |
| FR-96 | M | Conversación continua y citas navegables. | Un seguimiento conserva el contexto elegido y una cita posiciona el audio al inicio del segmento. |
| FR-97 | M | Tareas verificables y estado compartido por análisis. | Los plazos relativos requieren evidencia y las marcas persisten sin cambiar el resultado del modelo. |

## 3. Requisitos no funcionales

| ID | Prioridad | Requisito | Aceptación |
|---|---|---|---|
| NFR-01 | M | Privacidad: inferencia 100 % local por defecto; sin telemetría saliente. | Test de red que falla si el proceso abre conexiones salientes durante una transcripción (salvo la del motor configurado en localhost). |
| NFR-02 | M | No registrar audio, transcripciones ni rutas completas de ficheros de usuario. | Revisión de logs de un job completo: solo IDs, duración, motor, métricas y códigos de error. |
| NFR-03 | M | Retención configurable de audio y artefactos, con borrado por TTL. | Un job más antiguo que el TTL pierde el audio; el transcript puede conservarse según configuración. |
| NFR-04 | M | Reproducibilidad: misma entrada + misma configuración + mismo motor ⇒ misma salida con decodificación greedy. | Dos ejecuciones del fixture producen texto idéntico; si el motor no es determinista, se documenta y se mide la variación. |
| NFR-05 | M | Observabilidad: `/metrics` Prometheus con las métricas del §4. | `prometheus_client` expone las métricas; un scrape de prueba las encuentra todas. |
| NFR-06 | M | Portabilidad: el backend funciona en CPU sin GPU y sin dependencias CUDA. | La suite de tests de contrato pasa en un contenedor CPU sin acceso a GPU. |
| NFR-07 | M | Coexistencia: la VRAM reservada es configurable y el servicio no secuestra la GPU. | Con `gpu_memory_fraction` al 30 %, el proceso no supera ese presupuesto en reposo + un job. |
| NFR-08 | S | Consumo en reposo bajo para el servicio CPU permanente. | Objetivo a validar: RSS en reposo < 1,5 GB y < 2 % de CPU sin jobs (nano Q8_0 cargado). |
| NFR-09 | S | Rendimiento CPU suficiente para uso interactivo con Nano. | Objetivo a validar: RTF ≤ 1,0 en el 9900X para audio de 25 s con `nano Q8_0` (es decir, RTFx ≥ 1). |
| NFR-10 | S | Latencia de extremo a extremo acotada y medible. | Se reportan p50/p95 de cola, primer segmento y total; no se fija un SLA hasta tener M1. |
| NFR-11 | S | La UI cumple WCAG 2.2 AA en las vistas principales. | Auditoría automática (axe) sin violaciones críticas + revisión manual de teclado y contraste. |
| NFR-12 | S | Interfaz en español e inglés (i18n desde el inicio, sin literales hardcodeados). | Cambiar de idioma no requiere rebuild; no quedan textos sin traducir en las vistas principales. |
| NFR-13 | S | Seguridad de entrada: validación de tipo real, tamaño, duración y decodificación. | Ficheros malformados/fuzzing básico no provocan crash ni ejecución de comandos. |
| NFR-14 | S | Dependencias con licencias compatibles con Apache-2.0 y uso comercial. | Inventario de licencias generado en CI; ninguna GPL/AGPL en el runtime del backend sin aprobación. |
| NFR-15 | C | Empaquetado reproducible (lockfile, imagen fijada por digest) para M7. | Build desde cero con los mismos digests produce el mismo comportamiento. |
| NFR-16 | C | Accesibilidad de la API: errores con código estable y mensaje accionable. | Cada error documentado tiene test y aparece en OpenAPI. |
| NFR-17 | M | Privacidad de datos derivados: resúmenes, actas, índices y diarización heredan retención, auth, borrado y limpieza. | Tests de cascada, TTL y scopes; ningún derivado sobrevive al borrado del job. |
| NFR-18 | M | Sin salida de red para el LLM salvo autorización explícita; loopback por defecto y clave por entorno o fichero de secretos privado (ADR 0030). | Sin `LLM_ALLOW_REMOTE`, una URL remota se rechaza antes de enviar texto; la clave no aparece en BD, logs ni artefactos. |
| NFR-19 | M | Diarización CPU-capable sin GPU ni PyTorch en el runtime base. | La suite y un job de diarización de contrato pasan en CPU sin CUDA; el backend pesado es opcional. |
| NFR-20 | S | Los resultados derivados no se presentan como verdad ni como medición; toda cifra tiene fuente y método. | Revisión de docs y UI: los derivados se etiquetan, las cifras sin medir son `null` o no se publican. |

> **Nota de hardware:** NFR-07, NFR-08 y NFR-09 se refieren al host objetivo (9900X,
> 32 GB, R9700). La R9700 es hardware futuro. M1 se ejecuta en un host distinto (11 GiB,
> sin GPU) y sus cifras se etiquetan como tales; no se extrapolan al objetivo.

## 4. Métricas obligatorias (detalle en `docs/benchmark_protocol.md`)

- `voxmancer_audio_seconds_total` (counter, por modelo/motor).
- `voxmancer_job_duration_seconds` (histogram, por estado/modelo/motor).
- `voxmancer_inference_seconds` (histogram) y `voxmancer_rtf` (histogram).
- `voxmancer_time_to_first_segment_seconds` (histogram).
- `voxmancer_queue_wait_seconds` (histogram).
- `voxmancer_jobs_total{status,model,engine}` (counter).
- `voxmancer_inference_errors_total{engine,code}` (counter).
- `voxmancer_process_resident_memory_bytes`, `voxmancer_gpu_memory_used_bytes`,
  `voxmancer_gpu_utilization_ratio`, `voxmancer_cpu_utilization_ratio`.
- `voxmancer_energy_joules_total` cuando la fuente sea medible; si no, ausente (no 0).

Regla: **no** se usa tokens/s como métrica principal de transcripción.

## 5. Restricciones

- Un solo host; sin clúster ni orquestador en MVP.
- GPUs compartidas con otros servicios; no se asume dedicación exclusiva.
- Sin dependencia obligatoria de red para transcribir (la descarga inicial de modelos
  es una operación explícita y documentada).
- Modelos iniciales Apache-2.0; los motores deben permitir uso comercial.
- La calidad se mide con WER/CER y revisión de términos técnicos, no con impresiones.

## 6. Trazabilidad con hitos

| Hito | Requisitos |
|---|---|
| M1 | FR-01..FR-05 (mínimo), FR-10..FR-12, FR-20..FR-22, NFR-01, NFR-04, NFR-06, NFR-09 |
| M2 | FR-04, FR-30..FR-34, FR-50..FR-53, FR-55, FR-58, FR-59, FR-60, FR-63, NFR-03, NFR-05, NFR-07 |
| M3 | FR-01, FR-31, FR-40..FR-41, FR-62, NFR-11, NFR-12 |
| M4 | NFR-05, NFR-08..NFR-10, benchmark completo |
| M5 | FR-70..FR-73 |
| M6 | FR-80..FR-91, NFR-17..NFR-20 |
| M7 | NFR-15, distribución |
| M8 | FR-92..FR-97, NFR-01, NFR-02, NFR-18, NFR-20 |
