# Protocolo de benchmark

Versión: `0.2` (M4). Este protocolo define cómo se mide Voxmancer para que los
resultados sean comparables, repetibles y honestos. Ninguna cifra de este documento es
un resultado: es el método para obtenerlos.

> **Cambios de v0.1 a v0.2 (M4):** manifiesto de experimento, `experiment_id`/`run_id`,
> definición explícita de frío/caliente, RTF ponderado, percentiles p50/p95/p99,
> seguridad de concurrencia, semilla de bootstrap y diseño pareado, ampliación del
> fingerprint (gobernador, `loadavg`, cgroups, RAPL), semántica de disponibilidad
> (`null` + motivo, nunca 0) y registro de experimentos M4. Se conserva la regla de que
> no hay resultado sin fingerprint.

Regla superior: **si no está en un fichero de resultados con su fingerprint de
entorno, no es un resultado**.

## 1. Principios

1. Medir el sistema completo (audio → texto), no solo el encoder.
2. Separar calidad (WER/CER) de rendimiento (RTF, latencia, memoria, energía).
3. Reportar la distribución, no solo la media: mediana, IQR y p95.
4. Incluir fallos y casos degradados; no solo los mejores clips.
5. Atribuir las cifras de terceros y no mezclarlas con las propias.
6. Un cambio de versión de motor, modelo, quantización, driver o flags invalida la
   comparación: se vuelve a medir.

## 2. Definiciones

| Métrica | Definición | Unidad |
|---|---|---|
| `audio_duration_s` | Duración del audio de entrada según `ffprobe` | s |
| `process_time_s` | Tiempo de pared desde el inicio de la inferencia hasta el resultado completo, incluyendo preprocesado del motor y decodificación | s |
| `RTF` | `process_time_s / audio_duration_s` (menor es mejor) | ratio |
| `RTFx` | `audio_duration_s / process_time_s` (mayor es mejor) | × |
| `queue_wait_s` | Desde `queued_at` hasta `started_at` | s |
| `ttfs_s` | Time to first segment: desde `started_at` (inicio de la ejecución, no de la cola) hasta que el primer segmento está disponible | s |
| `e2e_s` | Desde la subida hasta el resultado persistido | s |
| `peak_rss_bytes` | RSS pico del proceso del motor (`VmHWM`) | bytes |
| `peak_vram_bytes` | VRAM pico observada durante la ejecución | bytes |
| `energy_j` | Integral de potencia muestreada (CPU + GPU) durante `process_time_s` | J |
| `wer` | Word Error Rate tras normalización | % |
| `cer` | Character Error Rate tras normalización (obligatorio para zh/ja/ko; opcional para el resto) | % |
| `term_recall` | Fracción de términos técnicos del glosario presentes correctamente | % |
| `ts_f1@Xms` | F1 de fronteras de palabra con tolerancia X ms | % |
| `weighted_rtf` | `Σ process_time_s / Σ audio_duration_s` sobre la ventana; no es la media de RTF por job | ratio |
| `load_time_s` | Tiempo de carga de pesos y preparación del motor en frío | s |
| `cold_start_s` | Desde el arranque del proceso hasta el primer resultado válido | s |
| `p50/p95/p99` | Percentiles de la latencia total o de la fase indicada | s |
| `concurrent_jobs` | Jobs ejecutándose a la vez en el periodo | — |

Notas:

- `process_time_s` **no** incluye la carga del modelo. La carga se mide aparte
  (`load_time_s`) y se reporta.
- `ttfs_s` en motores no streaming se define como el tiempo hasta el primer segmento
  del primer chunk completado. No es "latencia de token". Se documenta la definición
  en cada resultado.
- La energía es opcional si no hay fuente fiable; se marca `null`, nunca 0.
- `weighted_rtf` se reporta **junto** a la media aritmética de RTF, etiquetados. El
  ponderado se usa para capacidad y throughput; el aritmético, solo como diagnóstico.
- Una métrica no disponible se registra como `null` con `reason`; nunca como 0. En
  Prometheus se omite la serie numérica y se expone `*_available 0`.
- **No se usa tokens/s como métrica principal.** Puede registrarse como diagnóstico
  interno, nunca como resultado de benchmark.

## 3. Sistemas bajo prueba

| ID | Modelo | Motor | Dispositivo | Papel |
|---|---|---|---|---|
| S1 | Nano | CrispASR Q8_0 | CPU | Candidato servicio permanente |
| S2 | Nano | CrispASR Q4_K | CPU | Contraste de cuantización |
| S3 | Nano | Rust port (libtorch) | CPU | Alternativa CPU |
| S4 | Nano | transformers bf16 | CPU | Referencia de calidad |
| S5 | 2B | CrispASR Q8_0 | CPU | Calidad en CPU |
| S6 | 2B | vLLM | R9700 (ROCm) | Calidad/throughput GPU |
| S7 | 2B | transformers bf16 | R9700 (ROCm) o CPU | Referencia |
| S8 | 2B | vLLM | NVIDIA (si disponible) | Ancla con cifras del proveedor |
| S9 | Whisper large-v3-turbo | transformers / faster-whisper | CPU/GPU | Línea base externa |

Para comparar **modelos**, usar el mismo motor cuando sea posible (S4 vs S7 vs Whisper
en transformers). Para comparar **motores**, usar el mismo modelo (S1/S2/S3/S4 con
Nano).

> **Disponibilidad:** S6–S8 requieren la R9700 (hardware futuro) o NVIDIA. M1 ejecuta
> solo S1–S4 en CPU. Las filas GPU se completan en Fase B; no se simulan.

Whisper large-v3-turbo: pesos MIT; se documenta la versión y el motor usados. No se
mezclan resultados de `faster-whisper` con los de `transformers` sin etiquetarlos.

### 3.1. Extensiones M4

| ID | Modelo | Motor | Dispositivo | Papel |
|---|---|---|---|---|
| S10 | Nano | CrispASR F16/BF16 | CPU | Contraste de máxima paridad |
| S11 | 2B | CrispASR Q4_K | CPU | 2B con menor memoria |
| S12 | 2B | CrispASR F16/BF16 | CPU | 2B de referencia (si cabe) |
| S13 | Whisper large-v3-turbo | faster-whisper | CPU | Despliegue real de la línea base |

Estas filas se añaden a las de §3; no sustituyen ni renumeran S1..S9. S10..S13 siguen
las mismas reglas de fijación de versiones y fingerprint.

## 4. Datos de evaluación

### 4.1. Español

| Conjunto | Uso | Licencia | Notas |
|---|---|---|---|
| FLEURS `es_419` test | Calidad general, comparabilidad con la model card | CC-BY-4.0 | 1 clip por hablante; lectura, no espontáneo |
| Common Voice `es` | Acentos y espontáneo corto | CC0 | Clips cortos (< 10 s); no usar para timestamps |
| MLS Spanish | Audio largo de lectura | CC-BY-4.0 | Bueno para long-form y RTF |
| VoxPopuli `es` | Discurso parlamentario | CC0 | Dominio institucional |
| Set técnico Voxmancer | Jerga IT, acrónimos, nombres de producto | A definir por clip | **No existe público adecuado**; hay que construirlo |

### 4.2. Set técnico en español (a construir)

Requisitos:

- 30–60 clips de 20–60 s, habla natural con terminología IT (contenedores, GPU, latencia,
  nombres de modelos, siglas).
- Fuente con licencia compatible (charlas/podcasts CC-BY, o grabaciones propias con
  consentimiento explícito).
- Transcripción humana revisada por una segunda persona; se guarda el diff.
- Glosario de 50–100 términos para `term_recall`.
- Nada de audio privado, voces identificables sin consentimiento ni datos personales.

Si no se puede publicar el audio, se publican hashes, metadatos y los resultados; el
set queda privado y reproducible solo por el propietario.

### 4.3. Ruido y condiciones

- Ruido de fondo: MUSAN (CC-BY-4.0) mezclado a SNR 10, 5 y 0 dB.
- Reverberación: simulada con `ffmpeg`/`sox` (RIR sintética) si se necesita; documentar
  el método.
- Acentos: subconjunto de Common Voice por región; reportar por subgrupo, no solo la
  media.
- Conversaciones: AMI (CC-BY-4.0) para inglés; para español, usar el set técnico con
  dos hablantes.

### 4.4. Long-form

- 3 audios de 10, 30 y 60 min (MLS/VoxPopuli o propios).
- Casos específicos: pausa justo en la frontera de 35 s, cambio de hablante, música de
  fondo, silencio largo.
- Se mide RTF, RSS/VRAM, y se revisan manualmente las fronteras de chunk.

## 5. Normalización y scoring

### 5.1. Normalizador de texto (español)

1. Unicode NFKC.
2. Minúsculas (respetando el locale español; `İ` no aplica).
3. Eliminar puntuación, excepto apóstrofos y guiones internos de palabra.
4. Colapsar espacios.
5. **Conservar tildes y ñ.** No se eliminan diacríticos: cambian palabras.
6. Números: v1 **no** expande números a palabras; se reporta una variante con
   normalización ITN (tabular) por separado. Nunca se elige la variante que favorece a
   un sistema después de ver los resultados.

### 5.2. WER/CER

- WER = (S + D + I) / N sobre tokens separados por espacio tras normalizar.
- CER = Levenshtein sobre caracteres normalizados (sin espacios) / longitud de referencia.
- Para `zh`, `ja`, `ko`: CER obligatorio; para el resto, WER obligatorio y CER
  informativo.
- Referencia: transcripción humana del dataset (no la salida de otro modelo).
- Se reporta por clip y agregado; nunca solo el agregado.

### 5.3. Intervalos de confianza

- Bootstrap sobre clips, 1 000 remuestreos, IC 95 %, semilla fija `20261210`
  (registrada en el manifiesto).
- Comparaciones A/B: bootstrap **pareado por clip**; se reporta la diferencia media y
  su IC. Si el IC cruza 0, no se declara ganador.
- **Equivalencia:** no se declara que dos sistemas o cuantizaciones son equivalentes
  porque una muestra pequeña dé el mismo WER. Se exige IC, cobertura del dominio y
  tamaño de muestra suficiente; si no, se declara "sin diferencia demostrable".

### 5.4. Timestamps

- **Precisión absoluta:** solo en conjuntos con alineación de palabra *gold* (p. ej.
  LibriSpeech con alineaciones publicadas) o en un set español alineado manualmente y
  verificado. No se usa la salida de otro ASR como verdad.
- **Paridad entre motores:** comparar palabras y tiempos entre dos motores sobre el
  mismo audio; reportar % de palabras con diferencia ≤ 10/20/50 ms y diferencias
  máximas.
- **Estabilidad:** repetir la misma ejecución y comprobar que los tiempos no cambian.
- Métrica: F1 de fronteras con tolerancia X ms (20/50/100), siguiendo la idea de
  FA-Bench/Nyra, pero con scorer propio documentado.

## 6. Procedimiento de ejecución

1. **Preparación del host:** sin otros jobs propios; registrar `loadavg`, temperatura,
   gobernador de CPU, límites de cgroup y disponibilidad de RAPL/turbostat. No se
   cambia la configuración del sistema; solo se registra.
2. **Fijar versiones:** SHA del modelo, digest de la imagen, versión del motor, driver,
   ROCm/oneAPI/Vulkan, flags exactos.
3. **Warmup:** 3 ejecuciones descartadas por configuración (compilación de kernels,
   cachés, CUDA graphs).
4. **Medición:** 5 repeticiones por clip y configuración; mediana e IQR. Para
   configuraciones inestables, 9 repeticiones.
5. **Intercalado:** alternar sistemas (A, B, A, B…) para reducir deriva térmica.
6. **Aislamiento:** un motor a la vez; para coexistencia, un escenario específico.
7. **Hilos:** `OMP_NUM_THREADS` y `--threads` explícitos; probar 4, 8, 12 en CPU y
   reportar el mejor y el usado por defecto.
8. **GPU:** registrar potencia y reloj; si hay throttling, repetir y anotarlo.
9. **Errores:** un fallo se registra como fallo con su código; no se reintenta en
   silencio para "mejorar" la media.
10. **Congelar resultados:** JSONL + informe; no se editan a mano.
11. **Frío vs caliente:** una ejecución `cold` usa proceso nuevo y se mide aparte
    (`load_time_s`, `cold_start_s`); una `warm` va tras warm-up en el mismo proceso o
    servidor. No se mezclan en la misma tabla sin etiqueta. **CLI sin proceso
    persistente:** todas las repeticiones medidas son `cold` (se recarga el modelo);
    no se etiqueta `warm` sin reutilización real.
12. **Concurrencia segura:** antes de subir concurrencia se fija un límite de RAM/VRAM
    y se vigila el host; si aparece OOM, swap intenso o degradación, se baja el nivel y
    se registra. La concurrencia es un escenario explícito, no un efecto colateral.
13. **Muestreo del sistema:** CPU, RSS, RAM disponible, disco y energía se muestrean a
    ≥ 1 Hz durante la ejecución, con la misma ventana que `process_time_s`.

## 7. Escenarios

| Escenario | Descripción | Métricas |
|---|---|---|
| `short-es` | 10 clips FLEURS es (5–15 s) | WER, CER, RTF, TTFS, RSS |
| `long-es` | 3 audios de 10/30/60 min | RTF, RTFx, RSS/VRAM, fronteras |
| `tech-es` | Set técnico | WER, term_recall, revisión cualitativa |
| `noisy` | FLEURS + MUSAN a 10/5/0 dB | WER por SNR |
| `accented` | Common Voice por región | WER por subgrupo |
| `concurrency` | 1, 4, 8 peticiones simultáneas | throughput, p95, errores, VRAM/RAM (en CrispASR, N workers = N copias del modelo) |
| `cold-start` | Carga de modelo + primera transcripción | load_time, TTFS |
| `cancel` | Cancelar a mitad | tiempo de liberación, residuos |
| `soak` | 2 h de jobs continuos | RSS/VRAM deriva, errores |

## 8. Fingerprint de entorno

Cada ejecución escribe un JSON con al menos:

```json
{
  "experiment_id": "M4-E02",
  "run_id": "2026-12-10T18-00-00Z",
  "host": {"cpu": "…", "ram_gb": 11, "kernel": "…", "os": "…",
           "governor": "schedutil",
           "cgroup_limits": {"cpu_quota": null, "memory_max_bytes": null}},
  "gpu": [{"name": "…", "driver": null, "rocm": null, "vulkan": null,
           "vram_gb": null, "available": false, "reason": "no_device"}],
  "engine": {"id": "crispasr-cli", "version": "v0.8.57", "binary_sha256": "…", "flags": ["…"]},
  "model": {"repo": "…", "revision": "…", "file": "…", "sha256": "…", "quant": "q8_0"},
  "runtime": {"python": "3.12", "torch": null, "transformers": null, "omp_threads": 4},
  "loadavg_start": [0.2, 0.3, 0.4],
  "loadavg_end": [0.2, 0.3, 0.4],
  "temperature_c": 24,
  "energy": {"rapl_available": false, "turbostat_available": true, "reason": "no_rapl"},
  "created_at": "2026-12-10T18:00:00Z"
}
```

Campos con `null` y `reason` cuando no hay dato real. `governor` y `cgroup_limits` se
leen sin modificarlos. `gpu` puede ser una lista vacía si no hay dispositivo; en ese
caso se registra `available: false` y un motivo en el manifiesto.

## 9. Formato de resultados

`benchmarks/m4/<experiment_id>/<run_id>/results.jsonl`, una línea por ejecución:

```json
{"experiment_id":"M4-E02","run_id":"…","system":"S1","scenario":"short-es",
 "clip_id":"fleurs_es_001","rep":1,"run_kind":"warm","seed":20261210,
 "engine":"crispasr-cli","engine_version":"v0.8.57","model":"nano","quant":"q8_0",
 "threads":4,"profile":"benchmark","concurrent_jobs":1,
 "audio_path_sha256":"…","audio_duration_s":12.4,
 "load_time_s":null,"cold_start_s":null,"process_time_s":2.1,
 "phase_s":{"preprocessing":0.2,"model_load":null,"inference":1.8,"postprocessing":0.1},
 "rtf":0.169,"rtfx":5.9,"ttfs_s":1.9,
 "peak_rss_bytes":712000000,"engine_rss_bytes":null,"peak_vram_bytes":null,
 "energy_j":null,"text":"…","reference":"…","wer":0.041,"cer":0.012,
 "term_recall":null,
 "word_timestamps":{"supported":true,"resolution_ms":10},
 "status":"ok","error_code":null,"error_reason":null}
```

`run_kind` es `cold` o `warm`. Los agregados (RTF ponderado, p50/p95/p99, throughput)
se calculan por `experiment_id`/`system`/`run_kind` a partir de estas líneas y se
guardan en `summary.json`, no se duplican por línea. Los campos no medidos son `null`
con `reason` cuando aplique; nunca 0.

El texto y la referencia pueden omitirse del fichero público si hay datos privados; en
ese caso se guardan hashes y las métricas.

## 10. Reglas de reporte

- Tabla por sistema y escenario; media no, mediana + IQR + n.
- Incluir fallos y configuraciones descartadas.
- Separar "medido por Voxmancer" de "publicado por el proveedor".
- Declarar el hardware y las versiones en la misma tabla, no en una nota al pie.
- Nada de conclusiones de rendimiento sin resultados; si no hay datos, se dice.
- Un resultado con `n < 3` se marca como preliminar.

## 11. Criterios de aceptación del arnés

| ID | Criterio |
|---|---|
| B-01 | Un comando ejecuta un manifiesto completo y produce `results.jsonl` + fingerprint. |
| B-02 | Repetir la misma ejecución produce el mismo texto (greedy) y un RTF dentro de ±10 %. |
| B-03 | El scorer de WER/CER pasa tests con casos conocidos (inserción, borrado, sustitución, tildes, puntuación). |
| B-04 | El cálculo de RTF/TTFS se prueba con un motor falso de latencia controlada. |
| B-05 | Los fallos se registran con código y no abortan el resto del manifiesto. |
| B-06 | El informe se genera automáticamente desde los JSONL, sin copiar cifras a mano. |

## 12. Amenazas a la validez

- **Host compartido:** otros servicios alteran CPU/GPU; se registra `loadavg` y se
  repite si hay contención.
- **Térmica:** throttling cambia RTF; se registran relojes y temperatura.
- **Cuantización:** Q4_K puede cambiar el texto; no se compara calidad entre
  quantizaciones sin WER.
- **Dominio:** FLEURS es lectura; el set técnico es pequeño y puede no representar al
  usuario.
- **Audio TTS:** los clips sintéticos no sustituyen habla real; se etiquetan.
- **Timestamps:** la verdad absoluta en español es escasa; la paridad no es precisión.
- **Motor vs modelo:** mezclar motores al comparar modelos confunde las conclusiones;
  se declara qué se está comparando.

## 13. Manifiesto de experimento

Cada ejecución (`run_id`) tiene un manifiesto YAML o JSON que la describe antes de
medir. Campos mínimos:

```yaml
experiment_id: M4-E02            # registro de M4 (ver §14)
run_id: 2026-12-10T18-00-00Z     # único; nombra el directorio
hypothesis: H2                   # hipótesis que prueba
systems: [S1, S2, S10]           # IDs del §3
dataset:
  name: tech-es
  sha256: "…"                    # hash del manifiesto de clips
  clips: 30
  license: "CC-BY-4.0 / propio"
scenario: tech-es
variables:
  engine: crispasr-cli
  model: nano
  quant: [f16, q8_0, q4_k]
  threads: 4
  concurrency: 1
  profile: benchmark
controls:
  no_other_jobs: true
  loadavg_max: 1.0
  governor_recorded: true
seed: 20261210
bootstrap: {resamples: 1000, ci: 0.95, paired_by: clip}
warmup: 3
reps: 5
run_kind: [cold, warm]
order: interleaved             # A/B/A/B
outputs:
  results: benchmarks/m4/M4-E02/2026-12-10T18-00-00Z/results.jsonl
  fingerprint: benchmarks/m4/M4-E02/2026-12-10T18-00-00Z/fingerprint.json
notes: ""
```

Reglas: el manifiesto se escribe **antes** de medir; un cambio de variables exige un
`run_id` nuevo. El manifiesto no contiene rutas personales ni audio.

## 14. Identificadores y registro M4

| ID | Tema | Documento |
|---|---|---|
| M4-E01 | Validación de observabilidad | `docs/m4_plan.md` §5 |
| M4-E02 | Cuantización Nano | §5 |
| M4-E03 | Modelo 2B en CPU | §5 |
| M4-E04 | Comparación Nano/2B/Whisper | §5 |
| M4-E05 | Dataset técnico (Q-14) | §5, §6 |
| M4-E06 | Concurrencia y recursos | §5 |
| M4-E07 | Motor persistente | §5, §8 |
| M4-E08 | Perfiles de ejecución | §5, §9 |
| M4-E09 | Soak sostenido | §5, §11 |
| M4-E10 | Frontend/Grafana | §5, §10 |
| M4-B-E01 | GPU ROCm (bloqueado) | §5 |

Los IDs son estables; un experimento nuevo añade fila, no renumera las existentes.

## 15. Semántica de disponibilidad

- Un dato no medido es `null` con `reason` de un enum acotado: `no_device`,
  `not_supported`, `no_permission`, `timeout`, `provider_error`, `not_configured`.
- **Nunca** se usa 0 como sustituto de "desconocido" ni se estima una cifra.
- En Prometheus: la serie numérica no se emite si no hay dato; se expone
  `*_available 0` y el motivo queda en la API (`/api/v1/system`) y en el informe.
- Una métrica GPU de un host sin GPU no aparece como 0 W/0 %; aparece como no
  disponible.
- Los agregados que dependen de una métrica ausente se reportan como `null`, no como 0.

## 16. Seguridad de concurrencia

Antes de un escenario de concurrencia se fija un presupuesto:

- RAM libre mínima tras el pico (margen de seguridad definido en el manifiesto).
- VRAM máxima declarada por el operador (GPU, M4-B).
- Nº máximo de jobs simultáneos que el motor declara (`max_concurrency`).

Se aborta y se registra el nivel si aparece OOM, swap intenso, caída de throughput o
degradación del host. El punto de saturación (donde más concurrencia ya no sube el
throughput agregado y sí la latencia) es un resultado, no un objetivo a maximizar.

## 17. Percentiles y ventanas

- Se reportan p50, p95 y p99 además de la mediana; se declara `n` y la ventana.
- Con `n < 100`, p99 se marca como indicativo, no como SLA.
- La ventana de `weighted_rtf` (proceso completo o periodo) se declara siempre.
- Las latencias de cola, fases y total se miden por separado; no se suman ventanas
  incompatibles.

## 18. Revisión

| Fecha | Versión | Cambio |
|---|---|---|
| 2026-12-08 | 0.1 | Protocolo inicial de M0. |
| 2026-12-10 | 0.2 | Manifiesto, IDs/run_id, frío/caliente, RTF ponderado, percentiles, concurrencia segura, bootstrap con semilla y pareado, fingerprint ampliado, disponibilidad `null`+motivo y registro M4. Sin resultados nuevos. |

## 19. Correcciones de método de M4 (2026-12-11)

Estas reglas son obligatorias para cualquier resultado de M4 en adelante.

### 19.1. No inferioridad (M4-R01)

- Un test de diferencia no significativa **no** demuestra equivalencia.
- Antes de medir se declara un margen de no inferioridad por métrica y se registra en
  el manifiesto. Para Q4_K frente a Q8_0: **+0,5 pp de WER** y **+2,0 pp de tasa de
  fallo de `term_recall`**.
- La no inferioridad exige que **todo** el IC 95 % pareado quede por debajo del margen
  (regla conservadora). Si el IC cruza el margen, el veredicto es `inconclusive`.
- Si el resultado es inconcluso, no se declara equivalencia ni se retira la
  cuantización alternativa.

### 19.2. RSS por ejecución (M4-R02)

- Prohibido atribuir `RUSAGE_CHILDREN.ru_maxrss` a una ejecución individual: es un
  máximo acumulado de todos los hijos.
- Se mide `VmHWM` del proceso raíz, el RSS agregado del árbol por muestreo periódico
  (intervalo declarado) y PSS cuando `smaps_rollup` está disponible.
- El muestreador registra método, intervalo, número de muestras, overhead y
  limitaciones. `RUSAGE_CHILDREN` solo puede aparecer como comprobación cruzada.
- Suelo de memoria por defecto: **1 GiB de `MemAvailable`**; por debajo, el run se
  aborta y se registra, no se fuerza.

### 19.3. Frío, caliente y caché (M4-R06)

- Cada registro declara `process_kind`, `model_resident`, `page_cache_controlled`,
  `page_cache_state`, `run_kind`, `load_time_s` y su motivo.
- No se llama `cold` a una ejecución cuya caché del SO no se ha controlado. Si no se
  puede vaciar la caché (sin root), se usa `cold_uncontrolled` o
  `warm_page_cache_uncontrolled` y se documenta.
- `load_time_s` solo se rellena cuando el motor lo separa de verdad (motor persistente
  o instrumentación); nunca se estima.

### 19.4. SQLite/WAL (M4-R03)

- Se miden base y WAL por separado.
- Criterio de estabilidad: crecimiento del fichero de base ≤ 16 KiB por trabajo
  completado (muestras de inicio/fin), WAL ≤ 4 MiB tras
  `PRAGMA wal_checkpoint(TRUNCATE)`, `integrity_check = ok`, retención sin residuos y
  cero procesos huérfanos. `page_count`/`freelist_count` del checkpoint informan del
  espacio recuperable, pero no sustituyen al cociente por job.
- El antiguo tope de 5 MiB sobre DB+WAL queda como comprobación informativa: el
  crecimiento legítimo de filas no es una fuga.

### 19.5. Crecimiento de RSS de la API (M4-R11)

- Un RSS creciente no es una fuga por sí mismo. Se separa **escalón único** de
  **crecimiento monótono**: se comparan ventanas de carga y reposo y se reporta el
  delta entre el final de reposo de la primera y la última ventana.
- Se mide con un probe opt-in en el proceso de la API: RSS/PSS/`Private_Dirty`/
  `Anonymous`, hilos, fds, `tracemalloc` (actual y pico), GC, tareas asyncio y los
  mapas de vida larga. El probe está desactivado por defecto, no expone HTTP y no se
  incluye en producción.
- **Prohibido** añadir `gc.collect()` periódico como «arreglo» antes de identificar la
  causa. El probe observa; no muta el recolector.
- Si `tracemalloc` crece >1 MiB entre ventanas de reposo, se atribuye por
  fichero:línea. Si RSS/`Private_Dirty` crecen mientras `tracemalloc` está plano, se
  reporta como memoria no-Python (asignador, hilos, cachés) y se busca el conjunto de
  procesos. Si el RSS vuelve a una meseta o cae en reposo, se describe como reutilizable
  y acotado, sin cambiar el umbral original del soak.

### 19.6. Conjuntos de procesos en observabilidad (M4-R12)

- `inference_rss_bytes` cuenta **solo** los hijos de inferencia registrados.
- `pipeline_rss_bytes` cuenta todos los descendientes de la API; `ffmpeg_rss_bytes`
  separa `ffmpeg`/`ffprobe`; `process_rss_bytes` es la API.
- El observador independiente clasifica por `comm` y compara **el mismo conjunto**:
  motor con motor, pipeline con pipeline, ffmpeg con ffmpeg, API con API. Nunca se
  compara el motor registrado contra un árbol que incluye `ffmpeg`.
- Las ventanas deben ser comparables (misma cadencia, alineación declarada). Un
  proceso de vida corta que aparece en un solo lado se reporta como diferencia de
  ventana, no como error de la métrica.

### 19.7. Hilos (M4-R14)

- No basta con leer el flag: se registra el número real de hilos y la CPU por hilo
  desde `/proc/<pid>/task/<tid>/stat`.
- Se prueba con audio corto y largo, y se registran los runtimes enlazados
  (`OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, overrides del backend) por proceso.
- Si el flag no cambia los hilos calientes ni los cores, la conclusión es
  «sin efecto medible»; la causa (build, backend, runtime o hardware) se deja abierta
  si no se puede determinar. No se tocan afinidades, gobernadores ni configuración
  global.

### 19.8. Fronteras de RTF (M4-R13)

- `RTF de motor` = tiempo de la llamada al modelo, sin carga de pesos. Es la única
  RTF que se compara entre motores.
- `RTF de pared por job` incluye lo que el runtime haga en cada job; en un CLI con
  carga por job no es comparable con un motor residente.
- Se publica también `RTF e2e del primer job` = carga + primera llamada, y el tiempo
  de pared absoluto. Nunca se presenta una media sin la frontera.

### 19.9. Corpus y validación humana (M4-R15)

- Las referencias de un corpus nuevo no se validan automáticamente. Un borrador de
  ASR se marca `pending_human_validation_model_draft` y no se usa para WER/CER.
- La revisión humana es explícita (aprobar/corregir/rechazar) y produce un manifiesto
  nuevo con `reference_status=human_validated` o `rejected`.
- Un conjunto de conversación real no se sustituye por TTS ni por lectura general.
  Common Voice sigue siendo lectura; la conversación técnica se documenta aparte.
- Q-14 no se cierra hasta que el propietario revise las referencias.

### 19.10. Separación de hosts (M4-R16)

- Cada ejecución lleva `host_id`; los resultados de hosts distintos no se promedian.
- En un host nuevo: fingerprint → baseline CPU-only → AVX-512/build → ROCm/Vulkan.
- Una GPU detectada no es aceleración validada. `gpu_acceleration_validated` solo
  cambia con una ejecución M4-B en ese host, build, modelo y dispositivo.

### 19.11. Live replay (M5)

- El replay envía PCM 16 kHz mono por WebSocket a velocidad de tiempo real
  (`--realtime-factor 1`) con frames de 20–200 ms. Un factor distinto de 1 sirve para
  throughput, **no** para latencias comparables.
- `ready_s` se mide desde la apertura del WebSocket hasta `ready`; el reloj de audio
  empieza en el primer frame aceptado, no en el reloj de pared.
- **Latencia al primer parcial** = llegada del primer `partial` − inicio del reloj de
  audio. **Latencia del final** = llegada del `final` − instante en que se envió el
  último audio de ese segmento (`start + end_s / realtime_factor`). No se compara un
  final con el cierre del segmento si el replay no es 1×.
- Se registran frames enviados/recibidos, parciales, finales, warnings, errores,
  `rtf_sustained` y el texto. Un error fatal o un timeout de `completed` invalida la
  ejecución.
- Objetivos experimentales: p95 del primer parcial < 2 s y p95 del final < 3 s. Se
  reportan aunque no se cumplan; no se convierten en resultados hasta tener la muestra
  y el host etiquetados.
- La sesión sostenida de M5 es de ≥ 10 min. Una sesión con motor falso valida
  protocolo/buffers; no sustituye a una sesión con el motor real.
