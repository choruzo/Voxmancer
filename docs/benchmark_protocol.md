# Protocolo de benchmark

Versión: `0.1` (M0). Este protocolo define cómo se mide Voxmancer para que los
resultados sean comparables, repetibles y honestos. Ninguna cifra de este documento es
un resultado: es el método para obtenerlos.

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

Notas:

- `process_time_s` **no** incluye la carga del modelo. La carga se mide aparte
  (`load_time_s`) y se reporta.
- `ttfs_s` en motores no streaming se define como el tiempo hasta el primer segmento
  del primer chunk completado. No es "latencia de token". Se documenta la definición
  en cada resultado.
- La energía es opcional si no hay fuente fiable; se marca `null`, nunca 0.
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

- Bootstrap sobre clips, 1 000 remuestreos, IC 95 %.
- Comparaciones A/B: bootstrap pareado por clip; se reporta la diferencia media y su
  IC. Si el IC cruza 0, no se declara ganador.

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

1. **Preparación del host:** sin otros jobs propios; registrar `loadavg`, temperatura y
   gobernador de CPU. No se cambia la configuración del sistema; solo se registra.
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
  "run_id": "2026-12-08T18-00-00Z",
  "host": {"cpu": "Ryzen 9 9900X", "ram_gb": 32, "kernel": "…", "os": "Ubuntu 24.04"},
  "gpu": [{"name": "R9700", "driver": "…", "rocm": "…", "vram_gb": 32}],
  "engine": {"id": "crispasr", "version": "v0.8.57", "binary_sha256": "…", "flags": ["…"]},
  "model": {"repo": "…", "revision": "…", "file": "…", "sha256": "…", "quant": "q8_0"},
  "runtime": {"python": "3.12", "torch": "…", "transformers": "…", "omp_threads": 12},
  "loadavg_start": [0.2, 0.3, 0.4],
  "temperature_c": 24
}
```

## 9. Formato de resultados

`benchmarks/<hito>/<run_id>/results.jsonl`, una línea por ejecución:

```json
{"run_id":"…","system":"S1","scenario":"short-es","clip_id":"fleurs_es_001",
 "audio_path_sha256":"…","audio_duration_s":12.4,"process_time_s":2.1,"rtf":0.169,
 "rtfx":5.9,"ttfs_s":1.9,"peak_rss_bytes":712000000,"peak_vram_bytes":null,
 "energy_j":null,"text":"…","reference":"…","wer":0.041,"cer":0.012,
 "word_timestamps":{"supported":true,"resolution_ms":10},
 "status":"ok","error_code":null}
```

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
