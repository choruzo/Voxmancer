# M4-A — Informe final de la revisión

- **Fecha:** 2026-12-11.
- **Estado:** **cerrado y aprobado por el propietario el 2026-12-11**. Decisiones,
  limitaciones aceptadas y excepciones en [m4_closure.md](m4_closure.md). M4-B sigue
  bloqueado por ausencia de hardware R9700.
- **Alcance:** CPU, Ryzen 7 7730U (8C/16T, 11 GiB, sin ROCm). Los resultados del host
  objetivo no existen y no se extrapolan.
- **Base:** `docs/m4_review.md`, `docs/benchmarks/m4.md`,
  `docs/benchmark_protocol.md` v0.2 y los artefactos de `benchmarks/m4/`.

## 1. Veredicto de la revisión

Se aceptan los avances experimentales y las correcciones de la ronda anterior. Esta
ronda resuelve o acota las siete tareas pendientes:

| # | Tarea | Estado | Evidencia |
|---|---|---|---|
| 1 | Investigar el RSS de la API | **Resuelto como meseta reutilizable, no fuga** | `M4-E09/rss-loadrest-clean-20261211`; §3.1 |
| 2 | Observabilidad de RSS por proceso | **Resuelto y repetido** | `M4-E01/contrast-classified*`; §3.2 |
| 3 | Control efectivo de hilos | **Sin efecto medible; causa abierta** | `M4-E06/threads-20261211`; §3.3 |
| 4 | Comparabilidad de RTF y 2B natural | **Resuelto; 2B Q4_K natural completado** | §3.4 |
| 5 | Validación humana y Q-14 | **Procedimiento + conversación real; Q-14 abierto** | §3.5 |
| 6 | Perfiles de producto | **Candidatos definidos y validados; default sin cambiar** | `docs/profiles.md`; §3.6 |
| 7 | Host objetivo | **Procedimiento listo; sin mediciones** | `docs/host_target_r9700.md`; §3.7 |

No se repitieron los experimentos ya satisfactorios (E02–E08, soak completo, fallos,
recuperación, frontend). Se conservan los resultados negativos y los criterios
históricos.

## 2. Qué se mantiene de la ronda anterior

- Q4_K no inferior en WER con el margen predeclarado (+0,5 pp) en FLEURS, sintético y
  natural; `term_recall` natural **inconcluso**.
- 2B con ventaja en el dominio técnico, no en FLEURS.
- Nano como referencia; Q8_0 como calidad; ambos Q4_K/Q8_0 disponibles.
- Whisper turbo peor y mucho más lento. **No viables medidos:** 2B en F16/BF16 sin
  cuantizar y Whisper mediante Transformers BF16. **Sí ejecutados:** 2B Q4_K/Q8_0 con
  CrispASR y faster-whisper INT8.
- Soak de 2 h con `stable=False` solo por RSS de API; no se cambia el umbral.
- CLI de CrispASR por ADR 0015; servidor persistente documentado como candidato.
- Token de reproducción de un solo job y Range (ADR 0014).

## 3. Evidencias nuevas

### 3.1. RSS de la API: escalón y meseta, no fuga Python (M4-R11)

Se añadió un probe interno opt-in (`VOXMANCER_MEMORY_PROBE_PATH`) que escribe RSS,
PSS, `Private_Dirty`, `Anonymous`, `VmData`, hilos, fds, `tracemalloc`, GC, tareas
asyncio y los mapas de vida larga del `JobManager`. No expone HTTP, está apagado por
defecto y **no llama a `gc.collect()`**.

Run limpio (`rss-loadrest-clean-20261211`, 2 ciclos × 120 s carga + 60 s reposo,
2 jobs, 151 jobs, 0 fallos):

| Señal | Inicio | Primer reposo | Último reposo | Lectura |
|---|---:|---:|---:|---|
| RSS API | 109,44 MiB | 158,62 MiB | 159,89 MiB | +1,28 MiB entre reposos |
| `Private_Dirty` | 88,21 MiB | — | — | +1,28 MiB |
| `tracemalloc` | 4,47 MiB | 6,46 MiB | 6,46 MiB | **+1,8 KiB** |
| GC rastreado | 124 166 | — | 130 910 | estable tras la carga |
| Hilos / fds | 2 / 18 | 12–15 / 29–31 | 12–13 / 29 | +10 / +11, una vez |
| fds SQLite | 3 | — | 11 | `db`, `-wal`, `-shm`; hasta 11 conexiones bajo carga |
| Tareas asyncio | 6 | 6 | 6 | sin crecimiento |

- El escalón grande ocurre una vez (arranque + primera carga): +21,9 MiB. Después,
  entre reposos, +1,28 MiB (0,8 %) y `tracemalloc` plano.
- Los mapas del `JobManager` vuelven a 0 (`cancellation_tokens`, `running_jobs`,
  `terminal_events`); no retienen trabajos. Los tipos GC que más crecen son
  tuplas/dicts/listas/funciones del runtime, no estructuras por job.
- Los fds abiertos incluyen `voxmancer.db`, `-wal` y `-shm`; el contador de SQLite
  pasa de 3 a 11 bajo carga y los hilos de 2 a 12–15 (`libuv-worker` y `python`). Es
  infraestructura reutilizable (pool de conexiones, allocator), no una fuga por
  trabajo; el número de conexiones vuelve a bajar al vaciar la cola.
- El run estresado de 3 ciclos repite el patrón (+25,1 MiB en el primer ciclo,
  −3,85 MiB entre reposos, `tracemalloc` −11,3 KiB).
- El soak de 2 h tiene meseta ~119,3 MiB desde el minuto 80–90; última hora
  +0,038 MiB/min, últimos 40 min −0,003 MiB/min. El total (0,13 MiB/min) está
  dominado por la fase temprana.
- **Conclusión:** crecimiento temprano y acotado, compatible con allocator, hilos y
  cachés; **no** una fuga lineal de objetos Python. Se conserva `stable=False` porque
  el umbral del 10 % se declaró antes; no se reevalúa a posteriori. Para M7 se
  propone un criterio de tolerancia absoluta + pendiente de meseta.
- **Límites:** el probe añade overhead y eleva la línea base; el run limpio es de
  6 min, no de 2 h; no es un perfilador nativo de allocator.

### 3.2. Observabilidad: motor, pipeline, ffmpeg y API separados (M4-R12)

`/api/v1/system` y `/metrics` exponen ahora:

| Campo | Conjunto |
|---|---|
| `process_rss_bytes` | proceso de la API |
| `inference_rss_bytes` | hijos de inferencia registrados (solo motor) |
| `pipeline_rss_bytes` | todos los descendientes de la API |
| `ffmpeg_rss_bytes` | `ffmpeg`/`ffprobe` |

El observador independiente clasifica por `comm` y compara **el mismo conjunto**. La
primera ejecución comparaba el motor registrado contra el árbol completo (incluido
`ffmpeg`), de ahí el fallo de RSS de inferencia. Además, las métricas de `/metrics` se
comparan contra una lectura de memoria inmediatamente posterior al scrape, no contra
la lectura previa a `/api/v1/system`; así la ventana es comparable.

Resultado repetido (`contrast-classified4-20261211`): **13/13 métricas de tolerancia
pasan; 1 no disponible**. Motor (`system` 4/4 y `metrics` 3/3) y pipeline (4/4) al
100 % con 0 % de desviación; CPU 96,6 % (pasa por tolerancia absoluta); memoria y
disco pasan. `ffmpeg` queda **no disponible** porque su vida es menor que la ventana
de muestreo; se reporta como tal, no como 0 ni como fallo. Los dos fallos originales
(RSS de inferencia en `/system` y `/metrics`) quedan resueltos.

### 3.3. Hilos: el flag no controla la paralelización real (M4-R14)

Clip de 128,8 s, Nano Q4_K, 4 configuraciones × 2 repeticiones:

| `--threads` | Pared (s) | Motor (s) | Cores | Hilos calientes |
|---:|---:|---:|---:|---:|
| 1 | 8,79 | 8,29 | 4,43 | 4 |
| 2 | 8,96 | 8,44 | 4,44 | 4 |
| 4 | 8,91 | 8,41 | 4,46 | 4 |
| 8 | 8,72 | 8,22 | 4,46 | 4 |

- Dispersión de pared 2,6 %, de cores 0,57 %; no hay mejora monótona.
- El binario registra `n_threads=1` en verbose, pero sigue usando **4 hilos
  calientes**. `OMP_NUM_THREADS=1` y `OPENBLAS_NUM_THREADS=1` no lo cambian;
  `COHERE_THREADS` tampoco en pruebas puntuales.
- Build 0.8.57, git `328e046a`, Release, gcc 11.4.0, backend `cpu`.
- **Causa exacta abierta:** apunta a un pool fijo de 4 hilos del backend
  `cohere_v2`, no a Voxmancer ni a OpenMP/OpenBLAS. No se tocó el host.
- `--threads` no es un eje de ajuste en este build; se deja 4 como constante de
  benchmark. En el 9900X hay que repetirlo.

### 3.4. RTF y 2B natural (M4-R13)

**Fronteras.** El RTF de motor mide la llamada al modelo sin carga de pesos en ambos
motores (CrispASR: tiempo reportado en stderr; faster-whisper: temporizador de
`model.transcribe`). Son comparables en lo esencial, no idénticos. El RTF de pared
por job del CLI incluye carga por job; el del motor residente no. Se publican ambos y
el RTF e2e del primer job (carga + primera llamada): S1 0,1929; S13 1,8959 en FLEURS.
No se usa el RTF de pared para comparar motores.

**2B Q4_K natural** (60 clips, 1 rep, provisional):

| Sistema | WER | CER | `term_recall` | RTF | RSS |
|---|---:|---:|---:|---:|---:|
| 2B Q4_K | **0,45 %** [0,00–1,20] | **0,28 %** [0,00–0,80] | 98,84 % [96,43–100] | 0,2525 | 2 431 MiB |

- vs 2B Q8_0: WER −0,15 pp [−0,46, 0,00]; términos iguales. No inferior.
- vs Nano Q8_0: WER −1,20 pp [−2,71, −0,15]; menos fallos de términos (−2,33 pp).
- vs Nano Q4_K: WER −1,35 pp [−2,89, −0,28]; menos fallos de términos (−3,49 pp).
- **Signo:** la comparación es sobre tasa de fallo (A−B); positivo = peor recall. El
  Q4_K vs Q8_0 natural +1,16 pp de fallo = recall −1,16 pp, IC [0,00, 3,92],
  inconcluso frente al margen de 2 pp. No se declara equivalencia global.
- El conjunto natural sigue siendo lectura de frases cortas y
  `pending_human_validation`; la ventaja 2B es coherente con el sintético, no oro.

### 3.5. Validación humana y conversación real (M4-R15)

- `tools/datasets/review_natural_tech.py` genera una página local con audio y permite
  aprobar/corregir/rechazar; `apply` escribe un manifiesto nuevo con
  `reference_status=human_validated` o `rejected`. No valida nada automáticamente.
- Se preparó un conjunto de **conversación técnica real**: 30 extractos de 12 s
  (360 s) de Bricolabs Podcast #07 (LoRa/LoRaWAN, CC BY-SA 4.0), audio fuera de Git.
  Referencias **borrador de ASR**, `pending_human_validation_model_draft`.
- Common Voice sigue siendo lectura; no se sustituye por TTS ni por lectura general.
- **Q-14 sigue abierto** hasta la revisión del propietario.

### 3.6. Perfiles de producto (M4-R16)

| Perfil | Modelo | Quant | Jobs | Hilos | RSS/job | Nota |
|---|---|---|---:|---:|---:|---|
| Eco | Nano | Q4_K | 1 | 4 | 584 MiB | equipo pequeño/compartido |
| Balanced | Nano | Q8_0 | 2 | 4 | 1 006 MiB | recomendado provisional |
| Quality Lite | 2B | Q4_K | 1 | 4 | 2 431 MiB | dominio técnico, RAM media |
| Quality | 2B | Q8_0 | 1 | 4 | 4 457 MiB | referencia, RAM alta |
| Benchmark | Nano | Q8_0 | 1 | 4 | 1 006 MiB | flags fijos |

- Modelo, quant (GGUF), hilos y concurrencia son ejes independientes.
- Presets en `deploy/profiles/`; validador `tools/profiles/check_profiles.py`.
- **No se cambia el default**; Balanced no está activo. `threads=4` es constante de
  benchmark, no un ajuste.
- Performance (4 jobs) sigue siendo el límite medido, no un perfil recomendado.

### 3.7. Host objetivo (M4-R16)

- `tools/bench/host_probe.py`, `tools/bench/target_host_baseline.sh` y
  `docs/host_target_r9700.md`.
- Secuencia: fingerprint → baseline CPU-only → AVX-512/build → ROCm/Vulkan.
- `host_id` en cada artefacto; CPU y GPU no se mezclan.
- **No hay mediciones del 9900X/R9700**; `gpu_acceleration_validated=false`; M4-B
  bloqueado.

## 4. Decisiones del propietario (2026-12-11)

1. **M4-A aprobado y cerrado**; se aceptan las limitaciones y la deuda experimental.
   Detalle en [m4_closure.md](m4_closure.md).
2. **Perfiles aprobados** como seleccionables; el default global **no cambia** (un
   trabajo concurrente). Balanced es la recomendación explícita para hardware
   comparable, no el default automático.
3. **Q-14 y Q-15 siguen abiertos** hasta la revisión humana y las referencias
   temporales válidas; no bloquean M5.
4. **M4-B sigue bloqueado** hasta disponer de una R9700 real.
5. **M5 autorizado** en la rama `feat/m5-live-transcription` tras integrar M4-A.

## 5. Limitaciones aceptables

- Host 7730U, 11 GiB, sin ROCm; no representa al 9900X/R9700.
- Corpus natural: lectura de frases cortas, no conversación; referencias pendientes.
- Conversación: un episodio, 12 s por clip, referencias ASR; no oro.
- Soak 2 h: `stable=False` por un criterio predeclarado; la meseta se documenta, no
  se usa para cambiar el veredicto.
- Probe de RSS: overhead de `tracemalloc`/GC y ventana corta; no perfilador nativo.
- `--threads` sin efecto en este build; causa exacta abierta.
- Percentiles p95/p99 descriptivos, no poblacionales.
- 2B F16/BF16 y Whisper vía Transformers BF16 no viables en este host; los 2B
  cuantizados y faster-whisper INT8 sí se ejecutaron. No se extrapolan.

## 6. Gates

- Backend: **417 passed, 8 skipped**.
- Web: **40 passed**; typecheck y build limpios.
- `ruff check`, `ruff format --check`, `mypy`, `alembic check`: limpios.
- Tests nuevos: memory probe, RSS analysis, thread summary, review workflow,
  profiles, observer classification (45 tests de contraste, 4 de probe, 6 de
  herramientas, settings y API de observabilidad).
- Sin secretos, audio ni rutas personales en el diff; evidencia sanitizada.

## 7. Reproducción

```bash
# RSS
.venv/bin/python tools/bench/rss_investigate.py --help
# Hilos
.venv/bin/python tools/bench/thread_probe.py --help
# Observabilidad
.venv/bin/python tools/bench/observability_contrast.py --help
# Perfiles
.venv/bin/python tools/profiles/check_profiles.py
# Host
.venv/bin/python tools/bench/host_probe.py --host-id <id>
```

## 8. Recomendación

M4-A está **listo para revisión final**, no para cierre automático. Las siete tareas
tienen evidencia o un procedimiento explícito; lo que queda es decisión humana
(validación de corpus, default de perfil y aprobación de cierre) y hardware para
M4-B. No se inicia M5 ni se hacen cambios globales sobre el anfitrión.
