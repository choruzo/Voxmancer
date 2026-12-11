# Plan experimental de M4 — Observabilidad y optimización

- **Estado:** diseño experimental (M4-A en ejecución; M4-B bloqueado por hardware).
- **Fecha:** 2026-12-10.
- **Relacionado:** `docs/roadmap.md` (M4), `docs/benchmark_protocol.md` (v0.2),
  `docs/experimental_debt.md` (D-01..D-05), `docs/open_questions.md` (Q-07, Q-13,
  Q-14, Q-15), `docs/m3_review.md` (M3-R01..M3-R04), `docs/architecture.md`,
  ADR 0006 y ADR 0012.

> **Regla de honestidad.** Este documento define método, hipótesis y criterios; no
> contiene resultados. Las cifras de M1 (WER agregado 4,62 %, RTF 0,077–0,087, RSS
> ~1,0 GB, 5 clips FLEURS) son contexto histórico, no resultados de M4, y no se
> reutilizan si cambia el motor, la cuantización o el host.

## 1. Propósito y alcance

M4 caracteriza experimentalmente Voxmancer como servicio local de transcripción y
determina configuraciones óptimas por **calidad, rendimiento, uso de recursos y
disponibilidad**. Toda decisión se apoya en evidencia reproducible; no se optimiza
RTF aislado ignorando la calidad.

### 1.1. M4-A — CPU (ejecutable en el host actual)

Se ejecuta en el host de desarrollo: Ryzen 7 7730U (8C/16T, AVX2), 11 GiB de RAM,
GPU integrada, sin ROCm ni GPU discreta. Cubre observabilidad, cuantización de Nano,
comparación de modelos en CPU, dataset técnico en español, concurrencia, motores
persistentes, perfiles y validación sostenida. **M4-A puede cerrarse sin GPU.**

### 1.2. M4-B — GPU y hardware objetivo (bloqueado)

La R9700 no está instalada. M4-B solo produce protocolos, adaptadores e interfaces
para ROCm, Vulkan e Intel XPU, y se ejecuta cuando exista hardware real. No se declara
soporte GPU sin pruebas en hardware; la ausencia de GPU no bloquea M4-A.

### 1.3. No objetivos (explícitos)

- No se inicia M5 (streaming, VAD, WebSocket).
- No se modifican frecuencias, gobernadores, límites de potencia, BIOS ni configuración
  del host.
- No se instalan dependencias globales ni se interrumpen servicios existentes.
- No se publican modelos, datasets ni artefactos pesados en el historial de Git.
- No se declara ninguna optimización sin una línea base comparable.
- No se publica M4 sin revisión; no se escriben resultados inventados.

## 2. Línea base y reglas de reproducibilidad

Regla superior heredada del protocolo: **si no está en un fichero de resultados con su
fingerprint de entorno, no es un resultado**.

### 2.1. Fijación de versiones

Todo experimento fija y registra, como mínimo:

| Eje | Qué se fija | Fuente |
|---|---|---|
| Motor | Versión y SHA-256 del binario | `fingerprint.json` |
| Modelo | Repo, revisión, fichero, SHA-256 y cuantización | `fingerprint.json` |
| Runtime | Python, `torch`, `transformers`, `ffmpeg`/`ffprobe` | `fingerprint.json` |
| Host | CPU, RAM, kernel, SO, gobernador, límites cgroup | `fingerprint.json` |
| GPU | Nombre, driver, ROCm/Vulkan/oneAPI, VRAM (si existe) | `fingerprint.json` |
| Flags | Hilos, modo, `beam_size`, concurrencia, perfil | manifiesto |

Cambiar cualquiera de estos ejes invalida la comparación: se vuelve a medir.

### 2.2. Identificador único, manifiesto y `run_id`

- **`experiment_id`** (`M4-E0x`): identifica el experimento del registro (§5).
- **`run_id`**: `YYYY-MM-DDTHH-MM-SSZ`, único por ejecución; nombra el directorio.
- **Manifiesto**: un YAML/JSON por `run_id` con hipótesis, sistemas, dataset (hash),
  semilla, warm-ups, repeticiones, orden, controles y rutas de salida. Esquema en
  `docs/benchmark_protocol.md` §13.
- **Resultados**: `benchmarks/m4/<experiment_id>/<run_id>/results.jsonl` +
  `fingerprint.json` + `summary.json` + manifiesto.

### 2.3. Semillas, calentamiento y repeticiones

- **Decodificación:** greedy (determinista) cuando el motor lo permite; si no, se
  documenta y se mide la variación.
- **Bootstrap:** semilla fija `20261210`, 1 000 remuestreos, IC 95 %, diseño pareado
  por clip para comparaciones A/B.
- **Warm-up:** 3 ejecuciones descartadas por configuración (cachés, compilación,
  primera carga). La **ejecución en frío** se mide aparte, en un proceso nuevo.
- **Repeticiones:** 5 por clip y configuración; 9 si la configuración es inestable
  (coeficiente de variación del RTF > 10 %). `n < 3` se marca preliminar.

### 2.4. Frío vs caliente

| Condición | Definición | Métricas propias |
|---|---|---|
| `cold` | Proceso nuevo, sin cachés de modelo ni páginas calientes | `cold_start_s`, `load_time_s`, primer `ttfs_s` |
| `warm` | Tras warm-up, mismo proceso o servidor persistente | `process_time_s`, RTF, RTFx, latencia |

No se comparan cifras frías con calientes sin etiquetarlas. El estado de caché del SO
no se fuerza si implica tocar el sistema; se documenta. En el CLI de CrispASR, cada
repetición medida es un proceso nuevo que recarga los pesos: se etiqueta `cold` y
`load_time_s` queda `null`; no se declara `warm` sin proceso persistente.

### 2.5. Controles de procesos externos y carga del sistema

- Sin jobs propios ni benchmarks concurrentes ajenos al experimento.
- Se registran `loadavg` al inicio y al final, gobernador de CPU, temperatura y, si
  existe, estado de throttling. No se cambia ninguno.
- Intercalado A/B/A/B para reducir deriva térmica.
- Un experimento de concurrencia es un escenario explícito, no una medición "de paso".
- Si hay contención externa detectada, la ejecución se repite y se anota.

### 2.6. Fallos y artefactos pesados

- Un fallo se registra con código y no se reintenta en silencio para "mejorar" la media.
- Modelos, audio y resultados crudos pesados **no** entran en Git; se guardan fuera del
  árbol o bajo rutas ignoradas, y se versionan manifiestos, hashes y el informe. La
  actualización de `.gitignore` para `benchmarks/m4/` es tarea del orquestador.

## 3. Hipótesis falsables

| ID | Hipótesis | Se falsa si… |
|---|---|---|
| H1 | La observabilidad de M4.1 expone sistema e inferencia en `/metrics` y en la API con etiquetas de baja cardinalidad, y sus valores coinciden con una medición independiente dentro de tolerancia. | Falta una métrica del §7, una etiqueta supera el conjunto acotado, o la desviación frente al muestreador independiente supera la tolerancia declarada. |
| H2 | En Nano, Q4_K no degrada WER/CER frente a Q8_0 más allá del IC bootstrap pareado sobre el conjunto general y el técnico, y reduce el RSS pico de forma medible. | El IC de la diferencia de WER excluye 0 en contra de Q4_K, o la reducción de RSS no es significativa. |
| H3 | Nano y 2B difieren en WER agregado más allá del IC pareado; si el 2B no cabe en el margen de RAM seguro, se registra como no medible (no se extrapola). | Se declara una diferencia sin IC, o se extrapolan cifras de Nano a 2B. |
| H4 | El WER en el conjunto técnico en español es peor que en FLEURS para Nano Q8_0, y `term_recall` identifica fallos de jerga. | Los IC se solapan y no hay diferencia demostrable, o `term_recall` no discrimina. |
| H5 | En este host, el throughput agregado satura antes de 4 jobs concurrentes; pasado el punto de saturación, más concurrencia sube p95 y RSS sin subir throughput. | El throughput sigue creciendo de forma sostenida más allá de la saturación declarada. |
| H6 | El CLI de CrispASR recarga pesos por job y un servidor persistente (si existe) reduce el coste de arranque y la latencia por job de forma medible. | `wall_s - engine_s` no muestra carga por job, o el persistente no mejora dentro del IC. |
| H7 | La evidencia separa al menos tres perfiles (Eco, Balanced, Performance) con compromisos recursos/latencia distinguibles, y justifica un Balanced por defecto. | No hay separación medible entre perfiles o el perfil recomendado no cumple los mínimos de calidad. |
| H8 | Bajo carga sostenida controlada, RSS, WAL, SQLite y temporales permanecen acotados en la ventana de soak; cualquier degradación se registra. | Crecimiento monótono no acotado por encima del umbral definido, sin causa registrada. |

Hipótesis de M4-B (no ejecutable aquí): **H-B1** — con hardware real, ROCm/Vulkan/XPU
ofrecen texto y timestamps paritarios con CPU en ≥ 3 clips y una mejora de RTF/VRAM
medible; sin hardware, la hipótesis queda abierta, no confirmada ni refutada.

## 4. Variables y métricas

### 4.1. Variables independientes

| Variable | Valores | Nota |
|---|---|---|
| Motor | `crispasr-cli`, `transformers`, `faster-whisper`, futuros | Protocolo §3 |
| Modelo | Nano, 2B, Whisper large-v3-turbo | No extrapolar entre modelos |
| Cuantización | F16/BF16, Q8_0, Q4_K y otras justificadas | Misma familia |
| Hilos | 1, 2, 4, 8, 16 según hardware | `OMP_NUM_THREADS`/`--threads` |
| Concurrencia | 1, 2, 4 jobs (si es seguro) | Escenario explícito |
| Audio | Duración y conjunto (general, técnico, long-form) | Hash por clip |
| Perfil | Eco, Balanced, Performance, Benchmark | §9 |
| Dispositivo | `cpu`, `rocm`, `vulkan`, `xpu` | GPU solo en M4-B |
| Estado | `cold`, `warm` | §2.4 |

### 4.2. Variables dependientes (métricas)

Definiciones normativas en `docs/benchmark_protocol.md` §2. Resumen:

| Grupo | Métricas |
|---|---|
| Calidad | `wer`, `cer`, `term_recall`, `ts_f1@Xms` |
| Rendimiento | RTF, RTFx, RTF agregado ponderado, latencia total, `cold_start_s`, `load_time_s`, `ttfs_s`, p50/p95/p99 |
| Recursos | RSS API, RSS del proceso de inferencia, RAM disponible, VRAM, disco, energía (si medible) |
| Servicio | throughput agregado, audio acumulado, inferencias concurrentes, cancelaciones, timeouts, errores por motor |

**RTF agregado ponderado** = `Σ process_time_s / Σ audio_duration_s` (no la media de
RTF por job). Se reporta junto a la media aritmética, etiquetados. **RTFx** =
`audio_duration_s / process_time_s`.

### 4.3. Variables controladas

Host y fingerprint, versiones y hashes, semilla de bootstrap, warm-ups, repeticiones,
orden intercalado, ausencia de carga externa, política de fallos y formato de resultados.

## 5. Registro de experimentos

Cada fila produce un manifiesto, un `fingerprint.json` y `results.jsonl` bajo
`benchmarks/m4/<experiment_id>/<run_id>/`. Los sistemas S1..S9 son los del protocolo
§3; S10+ se añaden en §3.1 del protocolo v0.2.

| ID | Pregunta | Sistemas | Dataset / escenario | Reps | Métricas primarias | Criterio de aceptación | Salida |
|---|---|---|---|---|---|---|---|
| M4-E01 | ¿Las métricas son reales, acotadas y coherentes con el host? | API + motor falso + CrispASR | `observability` (jobs controlados) | 5 | cobertura, cardinalidad, desviación vs muestreador | Toda métrica del §7 existe; etiquetas acotadas; desviación ≤ 5 % o justificada | `benchmarks/m4/M4-E01/` |
| M4-E02 | ¿Q4_K degrada la calidad de Nano? | S1, S2, S10 | `short-es` + `tech-es` (≥ 30 clips) | 5 | WER, CER, RSS, RTF, RTFx | IC pareado de WER no excluye 0; RSS menor; sin mezclar condiciones | `.../M4-E02/` |
| M4-E03 | ¿El 2B cabe y mejora en CPU? | S5, S11, S12 | `short-es` + `tech-es` | 5 | WER, RSS pico, RTF, `cold_start_s` | O cabe bajo el margen de RAM y se mide, o se registra `unavailable` con motivo | `.../M4-E03/` |
| M4-E04 | ¿Cómo se comparan Nano, 2B y Whisper? | S1, S5, S4, S7, S9, S13 | `short-es` + `tech-es` | 5 | WER, CER, RTF, RSS, `cold_start_s` | Mismo motor para aislar modelo; etiquetas por runtime; sin extrapolar | `.../M4-E04/` |
| M4-E05 | ¿Cuál es la calidad real en español técnico (Q-14)? | S1, S2, S4 | `tech-es` (natural + sintético etiquetado) | 5 | WER, CER, `term_recall` por subgrupo | ≥ 30 clips, referencia humana revisada, IC bootstrap pareado | `.../M4-E05/` |
| M4-E06 | ¿Dónde satura la concurrencia en CPU? | S1 (1 instancia) | `concurrency` 1/2/4 jobs; audio corto y largo | 5 | throughput, p50/p95/p99, RSS, errores | Se identifica el punto de saturación y los límites seguros | `.../M4-E06/` |
| M4-E07 | ¿El CLI recarga pesos y conviene un motor persistente? | S1 vs servidor persistente compatible | `cold-start` + `short-es` + reposo | 5+ | `cold_start_s`, `load_time_s`, latencia, RSS, reposo | Cuantificar la recarga; adoptar solo si gana y preserva garantías | `.../M4-E07/` |
| M4-E08 | ¿Se sostienen tres perfiles con evidencia? | S1 configurado por perfil | `short-es` + `concurrency` + reposo | 5 | RTF, p95, RSS, CPU, energía | Perfiles separables; mínimos de calidad; recomendación justificada | `.../M4-E08/` |
| M4-E09 | ¿El servicio se degrada bajo carga sostenida? | API + S1 | `soak` 2 h (opcional 8 h) | continuo | RSS, WAL/SQLite, temporales, errores, p95 | Sin crecimiento no acotado; recuperación tras fallos y cancelaciones | `.../M4-E09/` |
| M4-E10 | ¿La UI y Grafana muestran métricas reales y resuelven M3-R01..R04? | API + web + Grafana | escenario de UI + scrape Prometheus | 5 | coherencia UI↔API, RTF ponderado, histórico vs retenido, `Range`/`410` | Campos reales, sin estimaciones; carreras y polling resueltos | `.../M4-E10/` |
| M4-B-E01 | ¿Qué protocolo valida ROCm en la R9700? | S6, S7 | 3 clips + 10 min | — | paridad texto/tiempos, RTF, VRAM | Solo se ejecuta con hardware; hoy queda `pendiente` | `benchmarks/m4/M4-B-E01/` |

## 6. Plan de datos para M4.3 / Q-14

### 6.1. Composición y fuentes

| Subconjunto | Contenido | Fuente / licencia | Uso |
|---|---|---|---|
| General | FLEURS `es_419` (ampliado a ≥ 30 clips para D-01) | CC-BY-4.0 | Calidad general y comparabilidad |
| Acentos | Common Voice `es` por región | CC0 | WER por subgrupo |
| Long-form | MLS / VoxPopuli `es` (10/30/60 min) | CC-BY-4.0 / CC0 | RTF, chunking, RSS |
| Técnico natural | Charlas/podcasts IT CC-BY o grabaciones propias autorizadas | Por clip | Jerga real, conversacional |
| Técnico sintético | TTS con guion técnico | Etiquetado `synthetic` | Complemento; nunca único |

**Cobertura técnica obligatoria:** español conversacional, terminología IT,
acrónimos (API, GPU, CPU, RAM), nombres de tecnología, comandos Linux, direcciones IP
y versiones, mezcla español/inglés, acentos y ruido ambiental; duraciones variadas
(20–60 s y algunos largos).

### 6.2. Referencias y verdad

- Transcripción humana; revisada por una segunda persona; se conserva el diff.
- **Nunca** se usa la salida de otro ASR como verdad absoluta.
- Audio natural y sintético se almacenan y reportan **separados**.
- Glosario de 50–100 términos para `term_recall`; se publica el glosario, no el audio
  privado.
- Si el audio no es publicable: hashes, metadatos y métricas; reproducible solo por el
  propietario.

### 6.3. Análisis estadístico

- Bootstrap por clip, 1 000 remuestreos, IC 95 %, semilla `20261210`.
- Comparaciones A/B **pareadas por clip**; se reporta diferencia media e IC.
- **No** se declara equivalencia entre cuantizaciones porque 5 clips den el mismo WER;
  se exige IC y cobertura del dominio.
- `term_recall` por subgrupo (acrónimos, comandos, nombres, IP/versiones).

### 6.4. Almacenamiento

- Audio pesado fuera del repo (o ruta ignorada); en Git solo manifiesto, hashes y
  referencias. El set técnico sigue el criterio de `docs/experimental_debt.md` D-02.

## 7. Especificación de observabilidad (M4.1)

### 7.1. Principios

1. Toda métrica procede de una fuente real (`/proc`, `rocm-smi`, `xpu-smi`,
   `nvidia-smi`, contadores internos). Nada se simula ni se estima.
2. Si una métrica no está disponible, **no se emite un 0**: en Prometheus se omite la
   serie numérica y se expone `*_available 0`; en la API se devuelve `null` con motivo.
3. Etiquetas de **baja cardinalidad**: solo enumeraciones acotadas. Prohibido `job_id`,
   nombre de fichero, ruta, usuario, hash de audio o texto.
4. El muestreo de sistema/GPU corre en un colector periódico con timeout y caché; no
   bloquea el camino de la petición salvo con presupuesto acotado y TTL.

### 7.2. Métricas de sistema

| Métrica | Tipo | Etiquetas | Unidad | Disponibilidad |
|---|---|---|---|---|
| `voxmancer_system_cpu_utilization_ratio` | gauge | — | ratio 0..1 | Delta de `/proc/stat`; la primera muestra es `NaN` |
| `voxmancer_process_resident_memory_bytes` | gauge | — | bytes | `VmRSS` del proceso principal |
| `voxmancer_inference_resident_memory_bytes` | gauge | — | bytes | Suma de hijos de inferencia registrados |
| `voxmancer_system_memory_total_bytes` | gauge | — | bytes | `MemTotal` |
| `voxmancer_system_memory_available_bytes` | gauge | — | bytes | `MemAvailable` |
| `voxmancer_disk_utilization_ratio` | gauge | `path=data` | ratio 0..1 | `statvfs` del data dir |
| `voxmancer_data_dir_bytes` | gauge | `kind=audio\|artifacts\|work\|database\|wal\|total` | bytes | Recuento real con TTL |
| `voxmancer_system_temperature_celsius` | gauge | `sensor` (nombre acotado) | °C | Si hay sensor; si no, no se emite la serie |
| `voxmancer_energy_joules` | gauge | — | J acumulados | Solo si RAPL/powercap existe |
| `voxmancer_metric_available` | gauge | `metric` acotado | 0/1 | Marca cada fuente; `0` si no se pudo leer |

`voxmancer_data_dir_bytes{kind="database"}` cuenta `voxmancer.db`; `{kind="wal"}` cuenta
`voxmancer.db-wal`, para medir el crecimiento real. Los valores no disponibles se
exportan como `NaN` y se marcan con `voxmancer_metric_available=0`; nunca como `0`
silencioso.

### 7.3. Métricas de inferencia

| Métrica | Tipo | Etiquetas | Unidad | Nota |
|---|---|---|---|---|
| `voxmancer_jobs_total` | counter | `status,engine,model` | jobs | Existente |
| `voxmancer_job_duration_seconds` | histogram | `engine,model,status` | s | Existente |
| `voxmancer_job_phase_seconds` | histogram | `phase=queue\|preprocess\|engine\|postprocess,engine,model` | s | Nuevo; `phase` acotado |
| `voxmancer_engine_seconds_total` | counter | `engine,model` | s | Nuevo; incluye carga del modelo en el CLI |
| `voxmancer_inference_seconds` | histogram | `engine,model` | s | Existente; mismo intervalo que `engine` |
| `voxmancer_audio_seconds_total` | counter | `engine,model` | s | Existente |
| `voxmancer_rtf` | histogram | `engine,model` | ratio | Existente (por job) |
| `voxmancer_rtf_weighted_ratio` | gauge | `engine,model` | ratio | Acumulada en el proceso: `Σ engine / Σ audio` |
| `voxmancer_rtfx` | histogram | `engine,model` | × | Nuevo (audio / engine) |
| `voxmancer_queue_wait_seconds` | histogram | `engine` | s | Existente |
| `voxmancer_inference_in_flight` | gauge | `engine,model` | — | Nuevo |
| `voxmancer_jobs_cancelled_total` | counter | `engine,model` | jobs | Nuevo |
| `voxmancer_job_timeouts_total` | counter | `engine,model` | jobs | Nuevo |
| `voxmancer_inference_errors_total` | counter | `engine,code` | errores | Existente |
| `voxmancer_queue_depth` / `voxmancer_active_jobs` | gauge | — | — | Existente |

Cambios de semántica en M4: `voxmancer_job_duration_seconds` ahora se mide desde
`created_at` hasta el terminal (incluye cola, preproceso, motor y posproceso), no desde
el inicio del motor; `voxmancer_queue_wait_seconds` mide hasta el claim e incluye la
espera por el semáforo del motor. Los dashboards antiguos que asumían la semántica
anterior deben revisarse.

Nota de nombres: se usa `voxmancer_engine_seconds_total` y no un contador
`voxmancer_inference_seconds_total` porque `prometheus_client` registra el contador
`*_total` bajo el nombre base y colisiona con el histograma existente
`voxmancer_inference_seconds`. El histograma sigue siendo la fuente por job; el
contador es el acumulado para PromQL.

`voxmancer_rtf_weighted_ratio` se calcula sobre la vida del proceso y se documenta;
nunca se presenta como si fuera la media aritmética. PromQL equivalente:
`rate(voxmancer_engine_seconds_total[5m]) / rate(voxmancer_audio_seconds_total[5m])`.
La fase `engine` incluye la carga de pesos en el CLI de CrispASR; **no se inventa** una
fase `model_load` separada. Separarla es objetivo de M4-E07/M4.5.

### 7.4. GPU, disponibilidad y semántica `null`

Se define una interfaz de proveedor por backend (ADR 0012):

- **AMD ROCm:** `rocm-smi --json` (utilización, VRAM, temperatura, potencia).
- **Intel XPU:** `xpu-smi stats` (utilización, memoria, temperatura, potencia).
- **Vulkan:** sin contadores de rendimiento fiables; se declara no disponible.
- **NVIDIA** (si existiera): `nvidia-smi --query-gpu`.

Contrato: cada proveedor devuelve un snapshot con los campos medidos o un estado
`unavailable` con `reason` de un enum acotado (`no_device`, `not_supported`,
`no_permission`, `timeout`, `provider_error`). En Prometheus:

- Los valores medidos se exponen como `voxmancer_gpu_{memory_used_bytes,
  memory_total_bytes, utilization_ratio, temperature_celsius, power_watts}` con
  etiquetas `vendor,device` (índices acotados).
- La disponibilidad se expone como `voxmancer_gpu_available{vendor,device} 1|0`.
- Cuando no hay GPU, **no** se emiten las series numéricas; `*_available` es 0. Nunca
  se emite 0 como si fuera una medición.

En este host (Radeon integrada, sin un colector ROCm validado) todas las métricas
GPU quedan no disponibles con `reason=not_configured`; no se inventa VRAM ni
utilización.

### 7.5. Reglas de cardinalidad

- `engine`: IDs registrados (≤ decenas). `model`: IDs conocidos. `status`, `code`,
  `phase`, `kind`, `vendor`, `device`: enumeraciones fijas.
- Prohibido: `job_id`, `request_id`, `audio_sha256`, `filename`, `path`, `user`,
  `language` como label de alta variedad (si se añade, se limita a los 14 códigos +
  `auto`).
- Un label nuevo requiere revisión de cardinalidad y queda documentado aquí.

### 7.6. Campos de API

**`GET /api/v1/system`** se amplía (sin romper el contrato actual) con:

```json
{
  "resources": {
    "cpu_utilization": 0.12,
    "process_rss_bytes": 123456789,
    "inference_rss_bytes": null,
    "memory": {"total_bytes": 11811160064, "available_bytes": 3221225472},
    "disk": {"utilization": 0.61,
             "data_dir_bytes": {"audio": 0, "artifacts": 0, "work": 0,
                                "database": 0, "wal": 0, "total": 0}},
    "temperature_celsius": [{"sensor": "k10temp:temp1", "celsius": 48.0}],
    "energy_joules": null,
    "available": {"cpu": true, "memory": true, "disk": true,
                  "temperature": true, "energy": false,
                  "inference_rss": false, "gpu": false},
    "unavailable_reason": {"energy": "no_rapl_counter",
                           "inference_rss": "no_active_inference_process",
                           "gpu": "no_device"}
  },
  "gpu": [{"vendor": "none", "device": 0, "available": false,
           "reason": "no_device", "metrics": null}],
  "metrics": {"prometheus": "/metrics", "availability": {"gpu": false}}
}
```

`profile` se añadirá en M4.6; en M4.1 no se inventa un perfil que aún no existe.

**`GET /api/v1/stats`** añade, manteniendo `average_rtf`:

- `weighted_rtf`: `Σ(rtf × audio_duration_s) / Σ(audio_duration_s)` sobre jobs
  completados con datos válidos.
- `inference_seconds`: `Σ(rtf × audio_duration_s)`, los segundos de motor usados en el
  cálculo.
- La separación entre histórico y jobs retenidos (M3-R04) se implementa en M4.7; hasta
  entonces se documenta que estas cifras dependen de los jobs conservados.

Ningún campo nuevo usa `0` para "desconocido": `null` + `reason`.

## 8. Investigación de motores persistentes (M4.5)

### 8.1. Pregunta

¿El adaptador actual de CrispASR recarga los pesos en cada job, y cuánto cuesta? ¿Un
servidor persistente, modelo residente o reutilización de contexto mejora el servicio
sin romper garantías?

### 8.2. Mediciones

1. **Recarga por job:** comparar `wall_s` y `engine_s` (`transcribed Xs audio in Ys`)
   del adaptador CLI; la diferencia incluye arranque y carga. Se instrumenta
   `load_time_s` explícito cuando sea posible.
2. **Modos:** CLI por job (actual), servidor persistente si CrispASR lo soporta
   (`--server`), modelo residente, reutilización de contexto, y otros backends
   compatibles (p. ej. servidor HTTP local).
3. **Condiciones:** `cold` (proceso nuevo), `warm` (tras warm-up), **reposo** sin jobs
   (RSS y CPU) e inferencia.
4. **Métricas:** `cold_start_s`, `load_time_s`, latencia, RSS en reposo y en carga,
   throughput.

### 8.3. Regla de decisión

Un motor persistente solo se adopta si, con evidencia:

- mejora de forma medible el arranque/latencia o el throughput; **y**
- conserva cancelación, timeouts, observabilidad, control de concurrencia, liberación
  de recursos y recuperación de errores; **y**
- no empeora la calidad ni incrementa el riesgo de OOM.

Si gana, se prepara **ADR + propuesta de adaptador**; no se modifica el backend
principal sin esa evidencia. Si no hay soporte persistente, se documenta como limitación
y se mantiene el CLI.

## 9. Perfiles de ejecución (M4.6)

| Perfil | Objetivo | Configuración (a confirmar con datos) | Uso |
|---|---|---|---|
| **Eco** | Bajo consumo, servicio permanente, coexistencia | CPU, pocos hilos, Nano Q8_0/Q4_K, concurrencia 1 | Equipo compartido, 24/7 |
| **Balanced** | Recomendado por defecto según evidencia | CPU, hilos y cuantización elegidos por M4-E02/E06 | Uso general |
| **Performance** | Throughput y concurrencia; GPU validada | Más hilos/concurrencia; GPU solo si M4-B la valida | Lotes y alta demanda |
| **Benchmark** | Reproducible, sin cambios automáticos | Flags fijos, sin auto-ajuste de parámetros | Experimentos |

Reglas:

- Los valores concretos (hilos, cuantización, concurrencia) se fijan **después** de
  M4-E02/E06/E08; aquí solo se define la estructura.
- `Balanced` es el valor por defecto **solo si** cumple el mínimo de calidad y el margen
  de RAM/latencia medidos; si no, el perfil por defecto se justifica con datos.
- Nunca se modifican frecuencias, gobernadores, límites de potencia, BIOS ni
  configuración del host para lograr un perfil.
- `Benchmark` no cambia parámetros automáticamente entre repeticiones.

## 10. Dashboard y frontend (M4.7)

### 10.1. Requisitos

- Mostrar **métricas reales**; nunca estimaciones ni valores simulados.
- Separar **estadísticas históricas** de las calculadas sobre **jobs retenidos**
  (M3-R04).
- Mostrar **media aritmética del RTF** y **RTF agregado ponderado por duración**,
  etiquetados (M3-R02).
- Mostrar recursos disponibles (CPU, RAM, disco, GPU si existe), perfil de ejecución y
  disponibilidad de motores.
- Reproducir audio grande **sin cargarlo entero en memoria** cuando el navegador lo
  permita, apoyándose en `Range` de la API (M3-R01).
- Mantener autenticación y política de retención en la reproducción.
- Resolver la **carrera acceso/borrado** (M3-R03): respuesta `410` consistente, sin
  romper el reproductor.
- Evitar polling excesivo: SSE si está disponible o backoff/ETag; no martillear la API.

### 10.2. Grafana

- Se entregará un dashboard **importable** (JSON) que use Prometheus como fuente; es
  opcional, no requisito de despliegue.
- Paneles mínimos: RTF y RTFx por motor/modelo, RTF ponderado, cola y espera,
  fases de inferencia, concurrencia, errores/cancelaciones/timeouts, RSS API y motor,
  RAM disponible, disco y almacenamiento, GPU (con "no disponible" visible).
- Sin etiquetas de alta cardinalidad; los paneles declaran su ventana temporal.
- El dashboard no sustituye la fuente de verdad: los resultados siguen en JSONL con
  fingerprint.

### 10.3. Trazabilidad con M3

| Hallazgo | Resolución en M4.7 |
|---|---|
| M3-R01 | Reproducción progresiva/`Range`; evitar blob completo |
| M3-R02 | Exponer y etiquetar RTF aritmético y ponderado |
| M3-R03 | Coordinación acceso/borrado; `410` consistente |
| M3-R04 | Separar histórico de retenido |

## 11. Protocolo de soak (M4.8)

1. **Duración:** 2 h por defecto; 8 h opcional si el host lo permite. Se registra la
   ventana y las condiciones.
2. **Mezcla de jobs:** cortos y largos, concurrencia moderada, alguna cancelación,
   algún timeout y algún fallo controlado, y el barrido de retención activo.
3. **Muestreo:** RSS del API y del motor, RAM disponible, tamaño de SQLite+WAL,
   temporales, disco y latencia de API durante inferencia, a ≥ 1 muestra/10 s.
4. **Criterios de observación:**
   - RSS y WAL: sin crecimiento monótono no acotado; se reporta la pendiente.
   - Temporales: se acumulan y se limpian según TTL; sin residuos tras terminar.
   - Recuperación: tras fallo/timeout/cancelación el servicio vuelve a estado sano.
   - Cancelaciones repetidas no dejan procesos ni ficheros huérfanos.
   - Retención automática elimina lo que corresponde sin romper la API.
   - Métricas estables (sin saltos imposibles) y API responsiva durante inferencia.
5. **Registro de degradación:** cualquier degradación se documenta con condiciones,
   duración y evidencia; no se oculta ni se "reinicia" para mejorar la media.

## 12. Criterios de aceptación y puerta de cierre M4-A

### 12.1. Por subtarea

| ID | Criterio | Evidencia |
|---|---|---|
| M4-AC01 (M4.0) | Existen hipótesis, variables, métricas, manifiesto, fingerprint y registro de experimentos. | Este documento + protocolo v0.2 |
| M4-AC02 (M4.1) | Métricas del §7 expuestas, con etiquetas acotadas y `null`+motivo cuando no hay dato; sin valores simulados. | M4-E01 + tests |
| M4-AC03 (M4.1) | Interfaz de proveedor GPU (ROCm/XPU) implementada y devuelve `unavailable` con motivo en este host. | M4-E01 + ADR 0012 + tests |
| M4-AC04 (M4.2) | Nano F16/BF16, Q8_0 y Q4_K comparados con WER/CER y recursos, sin mezclar condiciones. | M4-E02 |
| M4-AC05 (M4.2) | 2B medido (Q4_K/Q8_0) y F16 registrado como no viable con motivo; Whisper comparado con etiqueta de runtime. | M4-E03/E04 |
| M4-AC06 (M4.3) | ≥ 30 clips técnicos, referencia humana revisada, natural/sintético separado, IC bootstrap pareado. | M4-E05 |
| M4-AC07 (M4.4) | Punto de saturación de concurrencia identificado en CPU con p50/p95/p99 y RSS. | M4-E06 |
| M4-AC08 (M4.5) | Recarga por job cuantificada; decisión sobre persistente justificada con datos. | M4-E07 |
| M4-AC09 (M4.6) | Perfiles definidos y recomendación por defecto respaldada por evidencia. | M4-E08 |
| M4-AC10 (M4.7) | UI/Grafana con métricas reales; M3-R01..R04 resueltos o con deuda explícita. | M4-E10 |
| M4-AC11 (M4.8) | Soak sin crecimiento no acotado o degradación documentada; recuperación verificada. | M4-E09: 2 h, 4 756 jobs, 0 fallos, DB/WAL OK; RSS de API en meseta pero `stable=False`, documentado |
| M4-AC12 | Sin resultados inventados; cifras de M1 etiquetadas como contexto. | Revisión |

### 12.2. Puerta de cierre M4-A

M4-A se cierra cuando:

- [ ] Todos los AC obligatorios tienen evidencia reproducible en `benchmarks/m4/`.
- [ ] Cada resultado tiene manifiesto y `fingerprint.json`; sin fingerprint no cuenta.
- [ ] `ruff check`, `ruff format --check`, `mypy` y `pytest` en verde.
- [ ] `docs/benchmarks/m4.md` completo con metodología, entornos, tablas e IC.
- [ ] `docs/benchmark_protocol.md` v0.2 aplicado y estable.
- [ ] ADR 0012 (GPU) y, si aplica, ADR de motor persistente/perfiles, registrados.
- [ ] `docs/project_status.md` actualizado por el orquestador (no por este plan).
- [ ] Modelos, audio y artefactos pesados fuera del historial de Git.
- [ ] Revisión externa superada; M4 no se publica sin revisión.

M4-B queda **fuera** de esta puerta: no bloquea el cierre de M4-A.

## 13. Riesgos y amenazas a la validez

| Riesgo | Impacto | Mitigación |
|---|---|---|
| Host compartido / carga externa | RTF y latencia sesgados | Registrar `loadavg`, repetir, intercalar |
| Térmica / throttling | Degrada RTF | Registrar temperatura y relojes; repetir |
| Muestra pequeña | IC inestables | ≥ 30 clips, bootstrap, `n < 3` preliminar |
| Dominio FLEURS (lectura) | No representa uso real | Set técnico y natural separado |
| Q4_K cambia texto | Calidad aparente | Nunca comparar sin WER/CER e IC |
| 2B no cabe en 11 GiB | OOM / host degradado | Límite de RAM seguro; `unavailable` con motivo |
| Motor persistente no soportado | Sin mejora | Documentar; no modificar backend sin evidencia |
| Sin GPU / sin ROCm | M4-B bloqueado | M4-A CPU independiente; protocolos listos |
| Timestamps sin gold | Precisión no demostrable | Q-15: alineación manual + paridad |
| Energía no medible | Falta de datos | `null` con motivo; nunca 0 |
| Métricas con overhead | Sesgo de rendimiento | Colector periódico, caché, timeout |
| Alta cardinalidad | Prometheus inestable | Etiquetas acotadas; revisión |
| Carrera audio/borrado | Reproductor roto | `410` consistente; coordinación |
| Reloj / zona horaria | Series desalineadas | UTC explícito |

## 14. Entregables y estado

| Entregable | Estado |
|---|---|
| `docs/m4_plan.md` (este documento) | ✅ borrador de diseño |
| `docs/benchmark_protocol.md` v0.2 | ✅ actualizado (método, sin resultados) |
| `docs/benchmarks/m4.md` | ✅ resultados M4-A (E01–E10) |
| `docs/m4_review.md` | ✅ matriz, hipótesis, hallazgos M4-R01..R10 y evidencias |
| `docs/adr/0012-gpu-observability.md` | ✅ Propuesto |
| Dataset técnico + manifiesto (M4.3) | 🔄 FLEURS 40 + sintético 30 + natural 60 (pendiente de validación humana) |
| Resultados estructurados (`benchmarks/m4/`) | ✅ E01/E04/E05/E06/E07/E09 (fuera de Git; análisis ligeros versionados en `docs/benchmarks/m4/`) |
| Scripts reproducibles | ✅ `tools/bench/m4.py`, `run_m4_e04.sh`, `run_m4_e06.sh`, `analyze_m4.py`, `analyze_m4_e06.py`, `procmon.py`, `tech_metrics.py`, `recovery_check.py`, `tools/datasets/build_fleurs_eval.py`, `build_natural_tech.py` |
| Dashboard Grafana importable | ✅ `deploy/grafana/voxmancer.json` (opcional) |
| Matriz de compatibilidad actualizada | ⏳ pendiente |
| Comparativa modelo/cuantización | ✅ M4-E02..E04 con IC, RSS por ejecución y 2B/Whisper |
| Recomendación de perfiles | ✅ provisional, específica del 7730U; natural sin validación humana |
| Limitaciones y ADR de motor persistente | ✅ ADR 0015: CLI; servidor `--server` registrado como candidato |
| `docs/project_status.md` | ⏳ lo actualiza el orquestador |

## 15. Registro de revisiones

| Fecha | Versión | Cambio |
|---|---|---|
| 2026-12-10 | 0.1 | Diseño experimental inicial de M4-A/M4-B: hipótesis, variables, registro de experimentos, dataset, observabilidad, motor persistente, perfiles, frontend, soak, criterios y riesgos. |
