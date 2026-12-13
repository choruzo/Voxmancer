# Observabilidad (M4.1)

**Estado:** implementado en M4-A y ampliado en M5 (live). Fuente de verdad del método:
[benchmark_protocol.md](benchmark_protocol.md) v0.2 y [m4_plan.md](m4_plan.md) §7.

Regla: una métrica ausente es `null`/`NaN` con motivo, nunca `0` presentado como
medición. Los identificadores de trabajos, ficheros, rutas, usuarios y textos no son
etiquetas.

## 1. Endpoints

| Endpoint | Auth | Contenido |
|---|---|---|
| `GET /metrics` | `read` | Prometheus; muestrea el host antes de serializar |
| `GET /api/v1/system` | `read` | Recursos, disponibilidad, GPU y motivos |
| `GET /api/v1/stats` | `read` | Agregados de trabajos, RTF medio y ponderado |
| `GET /ready` | — | Salud de motores (503 si alguno no está listo) |

## 2. Sistema

| Métrica | Tipo | Etiquetas | Unidad | Nota |
|---|---|---|---|---|
| `voxmancer_system_cpu_utilization_ratio` | gauge | — | 0..1 | Delta de `/proc/stat`; la primera muestra es `NaN` |
| `voxmancer_process_resident_memory_bytes` | gauge | — | bytes | `VmRSS` del proceso de la API |
| `voxmancer_inference_resident_memory_bytes` | gauge | — | bytes | Suma de hijos de inferencia registrados, incluidas las copias residentes ociosas |
| `voxmancer_pipeline_resident_memory_bytes` | gauge | — | bytes | Suma de todos los descendientes de la API (motor + ffmpeg/ffprobe + otros) |
| `voxmancer_ffmpeg_resident_memory_bytes` | gauge | — | bytes | Suma de `ffmpeg`/`ffprobe` hijos |
| `voxmancer_system_memory_total_bytes` | gauge | — | bytes | `MemTotal` |
| `voxmancer_system_memory_available_bytes` | gauge | — | bytes | `MemAvailable` |
| `voxmancer_disk_utilization_ratio` | gauge | `path="data"` | 0..1 | `statvfs` del data dir |
| `voxmancer_data_dir_bytes` | gauge | `kind` | bytes | `audio`, `artifacts`, `work`, `database`, `wal`, `total` |
| `voxmancer_system_temperature_celsius` | gauge | `sensor` | °C | Solo si hay `hwmon` legible |
| `voxmancer_energy_joules` | gauge | — | J acumulados | Solo si existe RAPL/powercap |
| `voxmancer_metric_available` | gauge | `metric` | 0/1 | `cpu`, `memory`, `disk`, `temperature`, `energy`, `inference_rss`, `pipeline_rss`, `ffmpeg_rss`, `gpu` |

El recorrido del data dir tiene TTL de 10 s para que un scrape no sea costoso. Los
sensores se limitan a 8 y su etiqueta es un nombre acotado (`hwmon` + índice), no una
ruta. Los contadores RAPL de subdominio no se suman además del paquete (evita doble
conteo).

## 3. Inferencia

| Métrica | Tipo | Etiquetas | Unidad | Nota |
|---|---|---|---|---|
| `voxmancer_jobs_total` | counter | `status,engine,model` | jobs | Existente |
| `voxmancer_job_duration_seconds` | histogram | `engine,model,status` | s | Existente |
| `voxmancer_job_phase_seconds` | histogram | `phase,engine,model` | s | `queue`, `preprocess`, `engine`, `postprocess` |
| `voxmancer_inference_seconds` | histogram | `engine,model` | s | Llamada al motor; incluye carga del modelo en el CLI |
| `voxmancer_resident_startup_seconds` | histogram | `engine,model` | s | Desde el lanzamiento de una copia hasta confirmar que acepta la clave |
| `voxmancer_resident_stops_total` | counter | `reason` | procesos | Copias retiradas por inactividad (`idle`), presupuesto (`memory`), interrupción, error, salida, uso del CLI o apagado |
| `voxmancer_engine_seconds_total` | counter | `engine,model` | s | Acumulado para PromQL |
| `voxmancer_audio_seconds_total` | counter | `engine,model` | s | Audio procesado |
| `voxmancer_rtf` | histogram | `engine,model` | ratio | RTF por job |
| `voxmancer_rtf_weighted_ratio` | gauge | `engine,model` | ratio | `Σ engine / Σ audio` en la vida del proceso |
| `voxmancer_rtfx` | histogram | `engine,model` | × | `audio / engine` por job |
| `voxmancer_queue_wait_seconds` | histogram | `engine` | s | Espera hasta el claim |
| `voxmancer_inference_in_flight` | gauge | `engine,model` | — | Llamadas al motor en curso |
| `voxmancer_jobs_cancelled_total` | counter | `engine,model` | jobs | Cancelaciones terminales |
| `voxmancer_job_timeouts_total` | counter | `engine,model` | jobs | Timeouts de inferencia |
| `voxmancer_inference_errors_total` | counter | `engine,code` | errores | Errores normalizados |
| `voxmancer_queue_depth` / `voxmancer_active_jobs` | gauge | — | — | Cola (incluye jobs esperando el semáforo del motor) y jobs en ejecución |

### RTF agregado ponderado

`voxmancer_rtf_weighted_ratio` y `voxmancer_engine_seconds_total` permiten calcular el
RTF ponderado por duración, que **no** es la media aritmética de `voxmancer_rtf`:

```promql
# Ventana de 5 minutos
rate(voxmancer_engine_seconds_total[5m])
/
rate(voxmancer_audio_seconds_total[5m])

# RTFx agregado
rate(voxmancer_audio_seconds_total[5m])
/
rate(voxmancer_engine_seconds_total[5m])
```

`/api/v1/stats` devuelve `average_rtf` (aritmético), `weighted_rtf`
(`Σ(rtf × duración) / Σ(duración)`) e `inference_seconds`
(`Σ(rtf × duración)`). Las cifras dependen de los trabajos conservados hasta que M4.7
separe histórico y retenido (M3-R04).

## 3.1. Live (M5)

La transcripción en directo usa etiquetas acotadas (`engine` como máximo). Nunca se
usan `session_id`, rutas, textos ni nombres de dispositivo como etiquetas.

| Métrica | Tipo | Etiquetas | Unidad | Nota |
|---|---|---|---|---|
| `voxmancer_live_sessions_active` | gauge | — | sesiones | Sesiones abiertas |
| `voxmancer_live_sessions_total` | counter | `status` | sesiones | `completed`, `completed_incomplete`, `failed`, `cancelled` |
| `voxmancer_live_frames_total` | counter | `result` | frames | `accepted`, `processed`, `rejected`, `duplicate` |
| `voxmancer_live_segments_total` | counter | `outcome` | segmentos | `completed`, `empty`, `failed` |
| `voxmancer_live_audio_received_seconds_total` | counter | — | s | Audio aceptado |
| `voxmancer_live_audio_processed_seconds_total` | counter | — | s | Audio pasado por VAD/segmentador |
| `voxmancer_live_buffer_seconds` | gauge | — | s | Máximo buffer pendiente entre sesiones |
| `voxmancer_live_vad_latency_seconds` | histogram | — | s | Llegada del frame a la decisión VAD (incluye cola) |
| `voxmancer_live_queue_latency_seconds` | histogram | `engine` | s | Espera por el semáforo compartido del motor |
| `voxmancer_live_first_partial_seconds` | histogram | `engine` | s | Inicio de sesión al primer parcial (incluye silencio inicial) |
| `voxmancer_live_voice_first_partial_seconds` | histogram | `engine` | s | Primera voz detectada al primer parcial |
| `voxmancer_live_inference_start_delay_seconds` | histogram | `engine` | s | Cierre de segmento al inicio de la llamada al motor |
| `voxmancer_live_final_latency_seconds` | histogram | `engine` | s | Cierre del segmento al final |
| `voxmancer_live_rtf_sustained_ratio` | gauge | `engine` | ratio | Última ratio por sesión (incluye parciales); usar los contadores para agregados |
| `voxmancer_live_inference_seconds_total` | counter | `engine` | s | Tiempo de motor live acumulado (final y parcial) |
| `voxmancer_live_audio_inferred_seconds_total` | counter | `engine` | s | Audio enviado a inferencia live (incluye parciales) |
| `voxmancer_live_audio_unique_seconds_total` | counter | `engine` | s | Audio único aceptado (denominador de `rtf_unique`) |
| `voxmancer_live_audio_lost_seconds_total` | counter | `engine,reason` | s | Audio perdido por gaps/rechazos |
| `voxmancer_live_session_wall_seconds_total` | counter | `engine` | s | Pared acumulada de sesiones live |
| `voxmancer_live_client_slow_drops_total` | counter | `kind` | eventos | Eventos descartados por cliente lento |
| `voxmancer_live_partials_total` | counter | — | parciales | Parciales emitidos |
| `voxmancer_live_segments_discarded_total` | counter | `reason` | segmentos | `timeout`, `engine_error`, `empty`, `partial_error`, `storage_error` |
| `voxmancer_live_reconnections_total` | counter | — | sesiones | `hello` con `reconnect=true` (no hay reanudación transparente) |
| `voxmancer_live_protocol_errors_total` | counter | `code` | errores | Códigos estables del protocolo |
| `voxmancer_live_session_seconds` | histogram | — | s | Duración de la sesión |

Cada evento `stats` y el `completed` incluyen métricas por sesión: `engine_rtf`,
`rtf_unique`, `work_amplification` (audio inferido / audio único), `wall_s`,
`inference_s`, `reprocessed_audio_s`, `segment_lag_s`, latencia de cola, latencia de
cierre a definitivo y la separación de latencia interactiva:
`first_partial_from_session_s` (incluye silencio inicial),
`first_partial_from_voice_s` (desde la primera voz detectada),
`inference_start_delay_s` (cierre de segmento → inicio de motor, incluye cola),
`inference_local_delay_s` (slot adquirido → inicio de motor) e
`inference_start_delay_max_s` / `inference_local_delay_max_s`. No se atribuye el
silencio inicial al motor. La gauge `rtf_sustained` describe **solo la última sesión** de ese
motor; para agregados se usan los contadores. No se usa el audio reprocesado como
denominador para afirmar tiempo real.

`/api/v1/system` incluye un bloque `live` con `active_sessions`, `max_sessions`,
`pending_connections`, `max_pending_connections` y un resumen acotado por sesión (id,
estado, motor, modelo y si usa parciales). No incluye audio ni texto.

## 3.2. Derivados (M6)

Diarización, análisis LLM, lotes y búsqueda tienen métricas propias. No se mezclan
con `voxmancer_jobs_*` ni con el RTF de ASR, de modo que las series de M2–M5 siguen
siendo comparables. Etiquetas acotadas: `kind`, `status`, `outcome`, `direction`.

| Métrica | Tipo | Etiquetas | Unidad | Nota |
|---|---|---|---|---|
| `voxmancer_analysis_jobs_total` | counter | `kind`, `status` | jobs | `kind`: `diarization`, `llm` |
| `voxmancer_analysis_jobs_active` | gauge | `kind` | jobs | Derivados en ejecución |
| `voxmancer_analysis_duration_seconds` | histogram | `kind` | s | Duración del derivado |
| `voxmancer_llm_requests_total` | counter | `outcome` | peticiones | `ok`, `invalid`, `timeout`, `error`, `cancelled` |
| `voxmancer_llm_tokens_total` | counter | `direction` | tokens | Solo si el proveedor informa `usage`; `input`/`output` |
| `voxmancer_llm_chunks_total` | counter | `phase` | bloques | `map`/`reduce` |
| `voxmancer_diarization_speakers` | histogram | — | hablantes | `speaker_count` por derivado |
| `voxmancer_batches_total` | counter | `status` | lotes | Estado agregado |
| `voxmancer_batch_jobs_total` | counter | `status` | jobs | Jobs por estado dentro de lotes |
| `voxmancer_search_queries_total` | counter | `outcome` | consultas | `ok`, `empty`, `invalid`, `degraded` |

Nunca se usan como etiquetas textos, prompts, respuestas, rutas, `job_id`,
`analysis_id` ni nombres de hablante. Los logs de derivados registran código,
duración, contadores y host redactado; nunca el contenido.

## 4. GPU

`src/voxmancer/gpu.py` define `GpuMetricsProvider`: devuelve `GpuSnapshot` con valores
medidos o `GpuUnavailable` con un motivo acotado (`no_device`, `not_configured`,
`no_permission`, `timeout`, `provider_error`). El host actual tiene una GPU integrada
AMD, pero no un colector ROCm validado: se reporta `not_configured`, sin VRAM ni
utilización inventadas.

| Métrica | Etiquetas | Nota |
|---|---|---|
| `voxmancer_gpu_available` | `vendor,device` | 1 solo con snapshot real; 0 si no |
| `voxmancer_gpu_memory_used_bytes` | `vendor,device` | Solo con snapshot real |
| `voxmancer_gpu_memory_total_bytes` | `vendor,device` | Solo con snapshot real |
| `voxmancer_gpu_utilization_ratio` | `vendor,device` | Solo con snapshot real |
| `voxmancer_gpu_temperature_celsius` | `vendor,device` | Solo con snapshot real |
| `voxmancer_gpu_power_watts` | `vendor,device` | Solo con snapshot real |

La API expone `resources.gpu` con el mismo estado. M4-B implementará los colectores
ROCm/XPU reales y solo entonces se declarará soporte.

## 5. Límites conocidos

- **Carga del modelo:** en el CLI de CrispASR los pesos se cargan dentro de la llamada;
  `phase="engine"` la incluye. No se publica una fase `model_load` inventada. M4.5
  investiga un motor persistente y la separación real.
- **RSS de inferencia:** depende de que el adaptador registre el PID. Si el proceso ya
  terminó o el PID se reutilizó, la lectura se omite; el scrape nunca falla.
- **In-flight durante apagado forzado:** si una corrutina muere mientras el hilo del
  motor sigue vivo, el gauge puede infravalorar temporalmente. Es una limitación del
  modelo de hilos actual, no una medición falsa.
- **GPU:** sin hardware/colector validado no hay series numéricas; solo disponibilidad.
- **Temperatura/energía:** dependen del host; si no existen, `NaN`/`null` y
  `voxmancer_metric_available=0`.
- **Cardinalidad:** `engine`, `model`, `phase`, `kind`, `metric`, `vendor`, `device` y
  `sensor` están acotados. No se añaden etiquetas sin revisión.

## Contraste independiente (M4-R07)

**Objetivo.** Comprobar que los valores de CPU, RSS, memoria y duración que expone
Voxmancer no son una interpretación interna sino que coinciden con un observador
externo que lee `/proc` directamente.

**Herramienta:** `tools/bench/observability_contrast.py`.

- Arranca un servidor desechable (o se conecta con `--base-url`/`--api-key`) y
  muestrea a `--interval-s` (1 s por defecto) tanto la API (`/api/v1/system`,
  `/metrics`, delta de `/api/v1/stats`) como un lector independiente de `/proc`:
  `VmRSS`/`VmHWM` y jiffies de CPU del PID de la API, RSS/PSS del árbol de procesos
  (`smaps_rollup`), `MemAvailable`, CPU del host, `statvfs` y una comprobación
  cruzada con `RUSAGE_SELF` (nunca como única fuente).
- **Alineación:** cada pareja de muestras debe caer dentro de
  `--alignment-tolerance-s` (0,5 s). La CPU se compara sobre ventanas equivalentes
  porque `/api/v1/system` publica un delta desde la llamada anterior; la primera
  muestra es `NaN` y no se compara.
- **Tolerancias declaradas:** 5 % relativo por defecto (`--rel-tol`), más tolerancia
  absoluta para valores pequeños (`--abs-tol-bytes`, `--abs-tol-ratio`,
  `--abs-tol-seconds`). Un valor no disponible se registra como `unavailable` con
  motivo; no se convierte en 0 ni se descarta en silencio.
- **Incertidumbre del anfitrión:** un movimiento de `MemAvailable` no mayor que el
  ruido propio del host en la ventana se cuenta como
  `within_host_uncertainty_count`, separado de los fallos de tolerancia.
- **Salida:** `manifest.json` y `fingerprint.json` antes de medir;
  `samples.jsonl`, `jobs.jsonl` y `summary.json` después, bajo
  `benchmarks/m4/M4-E01/<run_id>/` (fuera de Git). `--fake` se etiqueta como humo y
  nunca es evidencia.

**Limitaciones.** Muestreo discreto (puede perder un pico entre muestras); `VmHWM`
es por proceso; la CPU del proceso incluye el propio colector de la API; PSS puede
no estar disponible. El contraste no sustituye a los tests unitarios de las métricas.

**Resultado (2026-12-11, `benchmarks/m4/M4-E01/contrast-classified4-20261211`):**
**13/13 métricas de tolerancia dentro del umbral; 1 no disponible** con CrispASR real,
2 jobs y audio M4A de 30 s.

| Métrica | n | Desviación relativa media | Veredicto |
|---|---:|---:|---|
| RSS del proceso API (`/system` y `/metrics`) | 120 | 0,004 % / 0,002 % | pasa |
| CPU del host | 119 | 18,9 % (abs. 0,003) | pasa por tolerancia absoluta |
| Memoria disponible, total, disco, duración | — | dentro de tolerancia | pasa |
| RSS de inferencia (`/system`) | 4 | 0,0 % | pasa |
| RSS de inferencia (`/metrics`) | 3 | 0,0 % | pasa |
| RSS agregado del pipeline (`/system`) | 4 | 0,0 % | pasa |
| RSS de `ffmpeg`/`ffprobe` | 0 | — | **no disponible** (vida < ventana) |

La corrección separa los conjuntos: `inference_rss_bytes` (solo motor),
`pipeline_rss_bytes` (todos los descendientes), `ffmpeg_rss_bytes`
(`ffmpeg`/`ffprobe`) y `process_rss_bytes` (API). El observador clasifica por
`/proc/<pid>/comm` y compara el mismo conjunto; las métricas de `/metrics` usan una
lectura de memoria inmediatamente posterior al scrape. Una muestra con transición de
proceso (>5 % entre las dos lecturas del árbol) se marca como ventana inestable y no
cuenta como fallo. `ffmpeg` no se capturó por su vida corta: se reporta como
`unavailable`, nunca como 0.

Los benchmarks siguen usando el muestreador por ejecución de M4-R02 para el RSS por
trabajo; la métrica de observabilidad es para el servicio, no para atribuir memoria a
un job concreto.
