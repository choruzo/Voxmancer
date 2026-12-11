# M4-A — Revisión experimental y evidencias

- **Estado:** evidencia de M4-A ejecutada en este host; pendiente de la revisión final del propietario. M4-B sigue bloqueado.
- **Alcance:** M4-A en CPU (Ryzen 7 7730U, 8C/16T, 11 GiB, sin ROCm). M4-B sigue
  bloqueado por hardware y **no** forma parte de este cierre.
- **Método:** `docs/benchmark_protocol.md` v0.2 + las correcciones M4-R01..R07 de esta
  revisión. Sin fingerprint no hay resultado.

> **Regla de honestidad.** Este documento no inventa cifras. Cada tabla apunta al
> `run_id` y al `summary.json` que la respalda; los pesos y el audio viven fuera del
> repositorio. Las celdas marcadas «no medible» son bloqueos registrados, no ceros.

## 1. Qué se ha ejecutado en esta ronda

| Experimento | Estado | Evidencia |
|---|---|---|
| M4-E01 observabilidad + contraste independiente | ejecutado | `benchmarks/m4/M4-E01/` |
| M4-E02 cuantización Nano (FLEURS) | re-ejecutado con método nuevo | `benchmarks/m4/M4-E04/S1..S2-*` |
| M4-E03 2B en CPU | ejecutado Q4_K/Q8_0; F16 no viable | `benchmarks/m4/M4-E04/S5,S11-*` |
| M4-E04 comparación de modelos | ejecutado | `benchmarks/m4/M4-E04/` |
| M4-E05 técnico sintético y natural | ambos ejecutados; natural pendiente de validación humana | `M4-E05/`, `docs/benchmarks/m4/natural_tech_*` |
| M4-E06 concurrencia 1/2/4/8 hilos × 1/2/4 jobs × corto/medio/largo | ejecutado | `benchmarks/m4/M4-E06/` |
| M4-E07 motor persistente | investigación + decisión | ADR 0015, `docs/research/crispasr_persistent.md` |
| M4-E08 perfiles | derivado de E02/E06 | §11 |
| M4-E09 soak 2 h | ejecutado | `benchmarks/m4/M4-E09/soak-7200s-20261211/` |
| M4-E09 recuperación con fallos y timeouts | ejecutado en escenario separado | `benchmarks/m4/M4-E09/` |
| M4-E10 dashboard/frontend | ejecutado | tests web + API, ADR 0014 |
| M4-B GPU | no ejecutado | bloqueado por hardware |

## 2. Correcciones metodológicas aplicadas

### M4-R01 — No inferioridad

La ausencia de una diferencia significativa **no** demuestra equivalencia. Antes de
los nuevos experimentos se fijó:

| Métrica | Margen de no inferioridad | Dirección |
|---|---:|---|
| WER (Q4_K frente a Q8_0) | **+0,5 puntos porcentuales** | menor es mejor; el IC 95 % pareado completo debe quedar por debajo |
| `term_recall` (pérdida de términos) | **+2,0 puntos porcentuales de tasa de fallo** | menor es mejor; 2 pp de recall perdido |

Justificación: en dictado y actas técnicas, un cambio de cuantización que empeora el
WER en más de medio punto o pierde más de 2 de cada 100 términos técnicos deja de ser
un intercambio aceptable por RAM; por debajo de esos márgenes, el ahorro de memoria
(~42 %) compensa. El margen se declara antes de mirar el IC y se aplica con la regla
conservadora «todo el IC por debajo del margen»; un IC que cruza el margen es
`inconclusive`, no `non_inferior`. Implementado en `tools/bench/m4.py`
(`non_inferiority`, `--ni-wer-margin-pp`, `--ni-term-margin-pp`) con tests.

### M4-R02 — RSS individual por ejecución

`RUSAGE_CHILDREN.ru_maxrss` es un máximo acumulado de todos los hijos del proceso; no
es el pico de la ejecución que se está midiendo. Se sustituyó por
`tools/bench/procmon.py`:

- `VmHWM` del proceso raíz (máximo del kernel para ese proceso);
- RSS agregado del árbol de procesos muestreado cada 50 ms;
- PSS de `smaps_rollup` cada 500 ms (RSS y PSS separados);
- `MemAvailable` mínimo de la ejecución;
- `RUSAGE_CHILDREN` se conserva **solo** como comprobación cruzada, etiquetado como
  acumulado y nunca atribuido a una ejecución.

Cada registro guarda `rss_sampling` con método, intervalo, muestras, overhead del
muestreador y limitaciones. El benchmark se detiene si `MemAvailable` baja de
**1 GiB** (`--min-free-mib`), no de 512 MiB.

### M4-R06 — Frío, caliente y caché

Etiquetas explícitas por registro:

| Campo | Valor en el CLI | Significado |
|---|---|---|
| `process_kind` | `fresh_process` | proceso nuevo por job |
| `model_resident` | `false` | los pesos se recargan |
| `page_cache_controlled` | `false` | no se vacía la caché del SO (requiere root y no está autorizado) |
| `page_cache_state` | `warm_uncontrolled` | tras 3 warm-ups la caché está caliente, pero no se controla |
| `run_kind` | `warm_page_cache_uncontrolled` | medición normal |
| `cold_probe.json` | `cold_uncontrolled` | primera llamada del run, antes de warm-ups |
| `load_time_s` | `null` con motivo | no separable en el CLI |

No se llama «cold-cache» a nada cuya caché no se haya controlado. El servidor
persistente de CrispASR sí permite separar carga y decode; su investigación está en
ADR 0015. En motores en proceso (`faster-whisper`) `model_resident=true` y
`load_time_s` se mide al construir el modelo.

### M4-R03 — Criterio de SQLite/WAL

El umbral anterior de 5 MiB sobre DB+WAL confundía crecimiento legítimo de filas con
churn de WAL. Se conserva el resultado original `stable=False` del soak de 10 min como
evidencia histórica y se declara **antes** del soak de 2 h:

1. **Crecimiento de la base por trabajo completado** ≤ **16 KiB**/job, usando el
   tamaño de fichero muestreado al inicio y al final de la ventana (cada 2 s) dividido
   por los trabajos completados. El checkpoint final añade `page_count` y
   `freelist_count` para cuantificar espacio recuperable; no se usa para el cociente
   por job porque ocurre después de la ventana.
2. **WAL tras checkpoint TRUNCATE** ≤ **4 MiB**; el WAL es espacio recuperable y se
   mide antes/después del checkpoint, por separado de la base.
3. **Integridad** `PRAGMA integrity_check = ok`.
4. **Retención** sin ficheros fuera de política y sin procesos huérfanos.
5. El antiguo tope DB+WAL se reporta como comprobación informativa, no decide.

### M4-R07 — Observador independiente

`tools/bench/observability_contrast.py` compara `/api/v1/system`, `/metrics` y el delta
de `/api/v1/stats` contra lecturas directas de `/proc` (RSS, PSS, jiffies de CPU,
`MemAvailable`, `statvfs`), con alineación temporal, tolerancia del 5 % y
`unavailable` explícito. Método en `docs/observability.md` §Contraste independiente.

**Resultado corregido:** 13/13 métricas de tolerancia pasan (`contrast-classified4`,
2026-12-11), incluido RSS de motor (`system` 4/4 y `metrics` 3/3, 0 % de desviación)
y pipeline (4/4). El fallo anterior era comparar el motor registrado contra todos los
descendientes (incluido `ffmpeg`). `ffmpeg` queda `unavailable` por vida corta; no se
cuenta como fallo.

### M4-R11 — Crecimiento de RSS de la API

El soak de 2 h dejó un `stable=False` por RSS (94,37→119,18 MiB). Se añadió un
**probe interno opt-in** (`VOXMANCER_MEMORY_PROBE_PATH`, desactivado por defecto,
sin endpoint HTTP) que muestrea RSS/PSS/`Private_Dirty`, hilos, fds, `tracemalloc`,
GC, tareas asyncio y los mapas de vida larga del `JobManager`. No llama a
`gc.collect()`: observar, no maquillar.

La prueba de carga/reposo (2 ciclos × 120 s de carga + 60 s de reposo, 2 jobs,
`tools/bench/rss_investigate.py`) muestra un **escalón único** durante la primera
carga y una meseta después; `tracemalloc` queda plano, los mapas del manager vuelven
a 0 y los fds de SQLite pasan de 3 a 11 y bajan al vaciar la cola. El detalle está
en §M4-E09. El soak original se conserva con su `stable=False` y su umbral del 10 %;
no se reevalúa a posteriori.

### M4-R12 — Observabilidad de RSS por conjunto de procesos

Se separaron cuatro conjuntos en `/api/v1/system` y en `/metrics`:
`inference_rss_bytes` (solo hijos registrados del motor), `pipeline_rss_bytes`
(todos los descendientes), `ffmpeg_rss_bytes` (`ffmpeg`/`ffprobe`) y
`process_rss_bytes` (API). El observador independiente clasifica por
`/proc/<pid>/comm` y compara **motor con motor**, no motor con árbol+ffmpeg; las
métricas de `/metrics` usan una lectura de memoria posterior al scrape. Las muestras
con transición >5 % se marcan como ventana inestable. Resultado: 13/13 pasan
(`contrast-classified4`); `ffmpeg` no se capturó por vida corta y se reporta
`unavailable`, no 0.

### M4-R13 — Fronteras de RTF y tiempo de pared

Se confirmó que el RTF de motor de CrispASR (tiempo reportado en stderr) y el de
faster-whisper (temporizador de `model.transcribe`) miden la llamada al modelo sin
carga de pesos: son comparables en lo esencial, no idénticos. El RTF de pared por job
del CLI incluye carga por job; el del motor residente no. Se publican ambos y el
**RTF e2e del primer job** (carga + primera llamada) para no mezclar métricas.
Detalle y tabla en `docs/benchmarks/m4.md` §M4-E04.

### M4-R14 — Control efectivo de hilos

Con un clip de 128,8 s, 1/2/4/8 hilos dan 8,72–8,96 s (dispersión 2,6 %, cores
4,43–4,46) y **siempre 4 hilos calientes**. El binario parsea y registra el flag
(`n_threads=1` en verbose) pero el backend `cohere_v2` no cambia la paralelización;
`OMP_NUM_THREADS=1` y `OPENBLAS_NUM_THREADS=1` mantienen 4 hilos calientes. La causa
exacta queda abierta (pool fijo del backend), no se tocó el host. `--threads` no es
un eje de ajuste en este build.

### M4-R15 — Validación humana y conversación real

Se añadió un procedimiento de revisión (`tools/datasets/review_natural_tech.py`) que
genera una página local con audio, permite aprobar/corregir/rechazar y escribe un
manifiesto nuevo con `reference_status=human_validated` solo tras la decisión. No
valida nada automáticamente.

Se preparó un conjunto adicional de **conversación técnica real** (30 extractos de
12 s, 360 s) de Bricolabs Podcast #07 (LoRa/LoRaWAN, CC BY-SA 4.0). Las referencias
son **borradores de ASR** y llevan
`pending_human_validation_model_draft`; no se usan para WER ni se presentan como oro.
Common Voice sigue siendo lectura de frases y Q-14 sigue abierto.

### M4-R16 — Host objetivo

Se preparó `tools/bench/host_probe.py`, `tools/bench/target_host_baseline.sh` y
`docs/host_target_r9700.md` para el Ryzen 9 9900X / 32 GiB / R9700. La secuencia es
fingerprint → baseline CPU-only → AVX-512/build → ROCm/Vulkan, con `host_id` en cada
artefacto. **No hay mediciones del host objetivo** y `gpu_acceleration_validated`
sigue en `false`; M4-B no se declara.

## 3. Matriz de experimentos

| ID | Sistemas | Corpus / escenario | n | Resultado principal |
|---|---|---|---:|---|
| M4-E01 | API + CrispASR real | 2 jobs, M4A 30 s, contraste 1 s | 121 muestras | **13/13 métricas de tolerancia pasan**; motor/pipeline 100 %, `ffmpeg` no disponible por vida corta |
| M4-E02 | S1, S2 | 40 FLEURS × 5 reps | 400 runs | Q4_K: WER no inferior, −42 % RSS, −7,3 % RTF |
| M4-E03 | S11, S5 | 40 FLEURS × 5 reps + 30 sintéticos × 3 | 400 + 180 | 2B cabe y se mide; F16 no viable |
| M4-E04 | S1,S2,S10,S11,S5,S13 | 40 FLEURS × 5 reps | 1 200 runs | Nano Q8_0 mejor equilibrio; 2B mejor en técnico; Whisper peor y más lento |
| M4-E05 | S1,S2,S10,S11,S5,S13 + naturales | 30 sintéticos × 3 + 60 naturales × 1 (5 sistemas) | 540 + 300 | Q4_K no inferior en WER; términos inconcluso en natural; 2B Q4_K 0,45 % |
| M4-E06 | S1 (Q4_K) | 3 audios × 4 hilos × 3 niveles × 5 reps | 420 jobs | Escala hasta 4 jobs; hilos sin efecto; codo práctico en 2 |
| M4-E07 | CLI vs servidor | investigación + 8 comprobaciones | — | Servidor existe y ahorra ~56 %; sin cancelación/timeout → se mantiene CLI |
| M4-E08 | Derivado | E02/E06/E05 | — | Eco/Balanced/Quality Lite/Quality/Benchmark; default sin cambiar |
| M4-E09 | API + S1 + fallos | 2 h + recuperación + inyección | 4 756 + 332 jobs | 0 fallos en 2 h; DB 10,8 KiB/job; WAL 0 tras checkpoint; `stable=False` solo por RSS de API (meseta); recuperación y fallos verificados |
| M4-E10 | Web + API | tests y contrato | 40 web + 83 API | Player Range con token; histórico persistente; lease de audio |
| M4-R11 | API + S1 | 2 ciclos × 120 s carga + 60 s reposo | 151 jobs | Escalón +21,9 MiB y meseta; `tracemalloc` plano; no fuga Python |
| M4-R14 | S1 | clip 128,8 s × 4 hilos × 2 reps + aislamiento | 12 runs | 4 hilos calientes fijos; 2,6 % dispersión; causa abierta |
| M4-R15 | Corpus | 30 extractos de 12 s | 360 s | Conversación real CC BY-SA; referencias ASR pendientes |
| M4-R16 | Host | fingerprint + baseline CPU-only | — | Procedimiento listo; sin mediciones del 9900X/R9700 |

## 4. Hipótesis: confirmadas, refutadas o inconclusas

| ID | Veredicto | Evidencia |
|---|---|---|
| H1 | **confirmada con conjuntos separados** | Cobertura y etiquetas acotadas: sí. Contraste independiente: 13/13 métricas de tolerancia pasan; RSS de motor y pipeline al 100 % (n=4/3/4) tras separar motor, pipeline y ffmpeg. `ffmpeg` queda no disponible por vida corta, no como fallo. La CPU pasa por tolerancia absoluta |
| H2 | **parcialmente confirmada** | Q4_K no inferior en WER en FLEURS (+0,10 pp [0,00,0,32]), sintético (−0,35 [−0,98,0,07]) y natural (+0,15 [0,00,0,47]); RSS −42 %; `term_recall` no inferior en sintético; en natural la **tasa de fallo** sube +1,16 pp (recall −1,16 pp) [0,00,3,92] y el IC cruza el margen de 2 pp → **inconcluso**, no se declara equivalencia global |
| H3 | **confirmada con dependencia de dominio** | 2B vs Nano: FLEURS +0,40 pp [−0,29,1,11] (sin diferencia); sintético −2,04 pp [−3,03,−1,09]; natural −1,05 pp [−2,55,−0,15]. Los IC están en `docs/benchmarks/m4/analysis-*-2b-vs-nano.json`. 2B Q4_K/Q8_0 caben; F16 no |
| H4 | **direccional, no concluyente** | Sintético 5,2–5,6 % vs FLEURS 3,2–3,3 %; los IC se solapan y no hay test pareado entre corpus. `term_recall` sí discrimina (Linux 54,5–57,6 %; natural ≥85,7 %); comandos exactos 0/7 en Nano y 2/7 en Whisper; IP/versión 1/3 en todos. El natural es lectura, no habla espontánea |
| H5 | **refutada en su forma estricta** | 4 jobs sigue mejorando 7,8–23,8 % sobre 2 (regla del 5 %), así que no hay saturación de throughput antes de 4; el codo práctico en 2 se justifica por latencia y RAM, no por saturación |
| H6 | **confirmada en coste; decisión de no adoptar** | Recarga CLI 0,545–2,20 s/job; servidor 0,45 s frente a 1,04–1,16 s por job. El servidor no conserva cancelación/timeout/métricas → CLI |
| H7 | **confirmada por concurrencia, no por hilos** | Eco/Balanced/Quality se separan en throughput, latencia y RSS; 1/2/4/8 hilos no se separan (4 hilos calientes fijos) |
| H8 | **parcialmente confirmada / no estable por RSS de API** | 7 200 s, 4 756 jobs, 0 fallos; DB 10 805 B/job (<16 KiB), WAL 0 tras checkpoint, integridad y retención OK, 0 huérfanos. El RSS de la API sube +26,3 % (94,37→119,18 MiB) y falla el umbral del 10 %, pero se estabiliza en ~119,3 MiB desde el minuto 80–90 (pendiente última hora 0,038 MiB/min; últimos 40 min −0,003), compatible con caché y no con fuga lineal. No se cambia el criterio a posteriori |

## 5. Hallazgos M4-R01..R10

| ID | Hallazgo | Estado |
|---|---|---|
| M4-R01 | «Sin diferencia significativa» no es equivalencia | corregido: margen de no inferioridad predeclarado y aplicado |
| M4-R02 | El RSS acumulado de hijos no era por ejecución | corregido: muestreador de árbol + `VmHWM` + PSS |
| M4-R03 | Umbral DB+WAL injustificado | corregido: criterio por job + WAL post-checkpoint + integridad |
| M4-R04 | Motor persistente mal caracterizado | corregido: CrispASR **sí** tiene `--server`; ADR 0015 |
| M4-R05 | Comparaciones entre runtimes mezcladas | corregido: `engine`/`process_mode` por registro; Whisper etiquetado |
| M4-R06 | Frío/caliente sin definir | corregido: etiquetas y `cold_probe` sin afirmar cold-cache |
| M4-R07 | Métricas sin contraste independiente | corregido: herramienta + tolerancias; 13/13 pasan con motor/pipeline/ffmpeg separados |
| M4-R08 | 2B F16 no cabe en 11 GiB | registrado como no viable, no medido |
| M4-R09 | Transformers Whisper no es viable en este host | registrado como no viable con evidencia de guarda de memoria |
| M4-R10 | p95/p99 con muestras pequeñas | tratados como descriptivos; no se declaran percentiles estables |

## 6. Evidencias, fingerprints y hashes

Artefactos completos fuera de Git en `benchmarks/m4/`; el repositorio guarda
manifiestos, `fingerprint.json`, `summary.json` y análisis consolidados.

| Evidencia | Ruta | Verificación |
|---|---|---|
| Modelos | `docs/benchmarks/m4/models_manifest.json` | SHA-256 de cada GGUF/safetensors, revisión HF, licencia |
| FLEURS | `docs/benchmarks/m4/dataset_manifest.jsonl` | 40 clips, SHA-256 por clip, CC-BY-4.0 |
| Sintético | `docs/benchmarks/m4/synthetic_tech_manifest.jsonl` | 30 clips, eSpeak NG, etiquetado sintético |
| Natural | `docs/benchmarks/m4/natural_tech_manifest.jsonl` | 60 clips, CC0-1.0, Common Voice 17.0, pendiente de revisión humana |
| Conversación | `docs/benchmarks/m4/tech_conversation_manifest.jsonl` | 30 extractos, CC BY-SA 4.0, Bricolabs #07, referencias ASR pendientes |
| E04 | `benchmarks/m4/M4-E04/*-m4a-20261211/{manifest,fingerprint,summary}.json` | WER/CER/IC, RSS por ejecución, cold probe |
| E04/E05 análisis ligeros | `docs/benchmarks/m4/analysis-*.json` | WER, IC pareados Q4_K−Q8_0 y 2B−Nano, recursos y medianas de concurrencia |
| E06 | `benchmarks/m4/M4-E06/s-*-m4a-20261211/` + `analysis.json` | 420 jobs, latencias, recursos |
| E01 | `benchmarks/m4/M4-E01/contrast-classified4-20261211/` | contraste independiente 13/13; motor, pipeline, ffmpeg y API separados |
| E09 | `benchmarks/m4/M4-E09/soak-7200s-20261211/` | soak de 2 h: 4 756 jobs, DB/WAL/integridad/retención OK; RSS de API en meseta pero falla el 10 % |
| E09 recuperación | `benchmarks/m4/M4-E09/recovery-20261211/` | crash, reinicio, integridad, huérfanos |
| E09 fallos | `benchmarks/m4/M4-E09/soak-faults2-20261211/` | 67 `engine_error` + 34 `engine_timeout` inyectados |
| RSS | `benchmarks/m4/M4-E09/rss-loadrest-clean-20261211/` | probe de memoria, carga/reposo, `tracemalloc` plano, meseta |
| Hilos | `benchmarks/m4/M4-E06/threads-20261211/` | CPU por hilo, 4 hilos calientes fijos, 2,6 % dispersión |
| 2B natural | `benchmarks/m4/M4-E05/S11-natural-m4a-20261211/` | 60 clips, 0,45 % WER, 2 431 MiB |
| Host | `docs/benchmarks/hosts/current-7730u.json` | fingerprint del host actual; objetivo pendiente |

Los `run_id` son únicos y cada `fingerprint.json` fija host, binario, modelo, dataset y
flags. Un resultado sin fingerprint no se usa en este informe.

## 7. Desviaciones del protocolo

1. **Repeticiones:** E04 usó 5 reps en FLEURS y 3 en el sintético; el natural usó 1
   repetición determinista porque su referencia está pendiente de validación y el
   objetivo era calidad, no latencia. El protocolo pide 5; se declara.
2. **Audio de concurrencia:** corto = FLEURS 6,24 s; medio = sintético 19,58 s; largo =
   concatenación de 3 sintéticos 61,37 s. Se usan **solo** para variar duración; no
   son evidencia de calidad.
3. **Hilos:** se probaron 1/2/4/8 por job; el flag no tuvo efecto medible. No se
   declara escalado por hilos.
4. **Sobrecarga del host:** durante S13 (Whisper FLEURS) se ejecutó un test de
   frontend de ~3,7 s y un build de ~0,2 s. La calidad no se ve afectada; algunas
   repeticiones de tiempo pueden incluir contención. El `loadavg` quedó registrado en
   el fingerprint y esta desviación se declara.
5. **Soak:** la ventana principal corre con el motor sano y cancelaciones; los fallos
   y timeouts controlados se ejecutan en el escenario separado de inyección
   (`soak-faults2`) para no convertir el criterio de estabilidad en un test de fallos
   esperados. El reinicio se prueba aparte (`recovery`). La ventana de 8 h no se
   ejecuta (M7).
6. **Caché:** no se vacía la caché del SO (requiere root y no está autorizado). Las
   repes se etiquetan `warm_page_cache_uncontrolled`; `cold_probe` es la primera
   llamada, no un cold-cache real.
7. **Energía:** RAPL existe en `/sys/class/powercap`, pero no se instrumentó en esta
   ronda; no se reporta energía. Temperatura sí se muestrea cuando la API la expone.
8. **Whisper:** faster-whisper se ejecutó con `word_timestamps=True`; el coste de
   alineación está incluido y no se separó. Usó **1 warm-up** tras cargar el modelo,
   no 3, porque el modelo queda residente y la carga se mide aparte. Transformers bf16
   no fue viable.

## 8. Resultados negativos

- **2B F16 no es viable** en 11 GiB (4,30 GB de pesos, overhead medido 1,8–2,1×).
- **Transformers Whisper bf16 no es viable**: ~70 s para un clip de 6,2 s y guarda de
  memoria disparada en la primera llamada.
- **El flag `--threads` no cambia el rendimiento** en este build/host: 2,6 % de
  dispersión en un clip de 128,8 s y **4 hilos calientes fijos** en todas las
  configuraciones. No se recomienda ajustar hilos; la causa exacta (pool del backend)
  queda abierta.
- **El RSS de inferencia de la API no coincide** con un observador independiente
  cuando se compara el motor registrado contra todos los descendientes (incluido
  `ffmpeg`). Corregido separando motor, pipeline y ffmpeg: 13/13 pasan; `ffmpeg` no se
  captura por vida corta y se reporta no disponible.
- **No hay saturación de throughput antes de 4 jobs**; la recomendación de 2 es por
  latencia y memoria, no porque 4 no escale.
- **La no inferioridad de términos de Q4_K no se demuestra en el natural**
  (IC cruza +2 pp); no se declara equivalencia global de cuantizaciones.
- **El corpus natural no cierra Q-14**: 60 clips de lectura de 4–14 s, referencias
  pendientes de revisión humana; no es conversación espontánea IT. El conjunto de
  conversación real (30 extractos) tiene referencias **borrador de ASR**, no oro.
- **Whisper turbo es peor que Nano en FLEURS** (4,03 % vs 3,22 %) y ~9,6× más lento en
  este CPU.

## 9. Limitaciones

- Host de desarrollo (Ryzen 7 7730U, 11 GiB, AVX2, sin GPU): no representa al 9900X /
  32 GB / R9700. Las cifras son cotas de este equipo.
- Muestra de 40 clips FLEURS y 30 sintéticos: los IC de WER son anchos (~±2 pp) y no
  permiten detectar diferencias pequeñas entre modelos.
- FLEURS es lectura; el sintético es TTS; el natural es lectura corta. No hay
  conversación espontánea IT con referencia humana validada.
- `p95/p99` de concurrencia son descriptivos (5 reps, 5–20 jobs por celda).
- Sin gold de timestamps (Q-15): no se afirma precisión de timestamps.
- Sin energía; temperatura solo si la API la expone.
- El soak de 2 h tiene `stable=False` por el RSS de la API (+26,3 %, con meseta desde
  el minuto 90). No se declara fuga, pero tampoco estabilidad global; el criterio de
  RSS relativo sobre una base pequeña necesita revisión en M7.
- El RSS de motores en proceso incluye el runtime Python/torch (Whisper ~1,26 GiB).
- El criterio DB/WAL por job (16 KiB) es una cota de ingeniería declarada, no un
  detector universal de fugas; se acompaña de integridad y WAL post-checkpoint.
- El token de reproducción viaja en la query string (redactado en el log de la app);
  un proxy inverso mal configurado podría registrarlo (ADR 0014).
- Los agregados históricos cuentan solo trabajos que llegaron a estado terminal.

## 10. Decisiones de arquitectura

- **ADR 0014:** token de reproducción de audio de un solo job y 60 s, compatible con
  Range; nunca la clave API en la URL.
- **ADR 0015:** se mantiene el CLI de CrispASR; el servidor `--server` queda como
  candidato con garantías pendientes.
- **Perfiles:** la recomendación Balanced sigue siendo **provisional y específica del
  Ryzen 7 7730U**; no se extrapola al 9900X.
- **Q8_0** sigue siendo la referencia de calidad hasta completar la evidencia técnica.

## 11. Perfiles recomendados

| Perfil | Modelo | Cuantización | Jobs | Hilos | Throughput | RSS/job | Nota |
|---|---|---|---:|---:|---:|---:|---|
| Eco | Nano | Q4_K | 1 | 4 | 4,75–12,20 audio-s/s | 584 MiB | servicio permanente |
| Balanced | Nano | Q8_0 | 2 | 4 | 7,74–17,47 audio-s/s | 1 006 MiB/job | **recomendado provisional** |
| Quality Lite | 2B | Q4_K | 1 | 4 | ~3,9–4,2 audio-s/s | 2 431 MiB | dominio técnico, RAM media |
| Quality | 2B | Q8_0 | 1 | 4 | ~3,8–3,9 audio-s/s | 4 457 MiB | referencia de calidad, RAM alta |
| Benchmark | Nano | Q8_0 | 1 | 4 | según sistema | 1 006 MiB | flags fijos, sin auto-ajuste |

Modelo, cuantización (fichero GGUF), hilos y concurrencia son ejes independientes;
los presets están en `deploy/profiles/` y los valida
`tools/profiles/check_profiles.py`. Q8_0 sigue siendo la referencia de calidad; Q4_K
se selecciona cuando la RAM es el límite. `threads=4` es una constante de benchmark
(M4-R14: el backend no escala con `--threads`), no un ajuste. No se cambia el default
y la recomendación es **específica del Ryzen 7 7730U**; no se extrapola al 9900X.

## 12. Configuraciones no viables

| Configuración | Motivo | Evidencia |
|---|---|---|
| Cohere 2B F16 en este host | pesos 4,30 GB; con 3,8–4,1 GiB disponibles y suelo de 1 GiB, el footprint estimado (1,8–2,1× los pesos) no cabe | `models_manifest.json`; RSS medido Q4_K 2,37 GiB y Q8_0 4,35 GiB |
| Whisper large-v3-turbo con Transformers (bf16) | ~70 s para un clip de 6,2 s y guarda de memoria disparada en la primera llamada | `cold_probe.json` abortado por `memory_floor` |
| 4 jobs × 8 hilos como configuración por defecto | sobrescribe 16 hilos lógicos; solo válido como prueba de escalado | M4-E06 |

## 13. Tareas trasladadas a otros hitos

| Tarea | Destino | Motivo |
|---|---|---|
| Validación humana de los 60 clips naturales | propietario (Q-14) | ninguna referencia se usa como oro sin revisión |
| Subconjunto espontáneo IT de 20–60 s con licencia compatible | M4-A/M7 según disponibilidad | no se encontró fuente CC-BY/CC0 con transcripción humana |
| Soak de 8 h | M7 | la ventana de 2 h es suficiente para M4-A |
| GPU ROCm/Vulkan/Intel | M4-B | hardware no disponible |
| Motor persistente formal | M5/M6 propuesto | requiere adaptador y garantías M2 |
| Historial de versiones de edición | M6 | deuda M3-R07 |
| Firefox/Safari | deuda M3-R05 | solo Chromium validado |

## 14. Reproducción

```bash
# Modelos (fuera de Git): docs/benchmarks/m4/models_manifest.json
# Calidad y recursos (FLEURS 5 reps, sintético 3 reps)
tools/bench/run_m4_e04.sh fleurs
tools/bench/run_m4_e04.sh tech
tools/bench/run_m4_e04.sh natural
# Concurrencia 1/2/4/8 hilos x 1/2/4 jobs x corto/medio/largo
tools/bench/run_m4_e06.sh
# Observabilidad
.venv/bin/python tools/bench/observability_contrast.py --binary ... --model ...
# Soak de 2 h, recuperación y fallos
.venv/bin/python tools/bench/soak.py --audio short.wav --audio medium.wav --audio long.wav ...
.venv/bin/python tools/bench/recovery_check.py --binary ... --model ... --audio long.wav ...
# Consolidación
.venv/bin/python tools/bench/analyze_m4.py --dir benchmarks/m4/M4-E04
.venv/bin/python tools/bench/analyze_m4_e06.py --dir benchmarks/m4/M4-E06
```

Todos los scripts son deterministas en semilla (`20261210`) y escriben manifiesto y
fingerprint antes de medir. Los pesos y el audio se mantienen fuera del historial Git.
