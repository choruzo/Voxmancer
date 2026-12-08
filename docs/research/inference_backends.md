# Investigación: motores de inferencia

Consultado: **2026-12-08**. Se contrastan model cards, documentación oficial de cada
motor y repositorios upstream. Las cifras de rendimiento son de terceros y se citan
como tales.

Leyenda de estado: `C` confirmado en fuente primaria, `V` validado externamente,
`E` experimental, `P` pendiente de validación, `N` no soportado.

## 1. Resumen de candidatos

| Motor | Versión de referencia | Licencia | Dispositivos | Timestamps palabra | Batch | Servidor HTTP | Papel propuesto |
|---|---|---|---|---|---|---|---|
| `transformers` | 5.27.0 | Apache-2.0 | CPU, CUDA, ROCm, MPS, XPU (vía PyTorch) | 10 ms (con `torchaudio`) | `generate` por lote | No (se envuelve) | Referencia y validación |
| `vLLM` | 0.35.0 / imagen `cohere-asr-v2` | Apache-2.0 | NVIDIA, AMD ROCm, Intel XPU, CPU | 80 ms | Continuo | Sí, OpenAI | Motor GPU de calidad |
| `CrispASR` | v0.8.57 | MIT | CPU, Metal, CUDA, Vulkan (y builds HIP/SYCL) | 10 ms | No | Sí, OpenAI | Motor CPU/portátil |
| `cohere_transcribe_rs` | repo (no crates.io) | Apache-2.0 | Linux CPU (libtorch), Apple MLX | 10 ms | No | Sí, OpenAI | Candidato CPU alternativo |
| `fast-gpu-asr` | PR #2 | No verificada | NVIDIA | — | Sí (offline) | No | Descartado en MVP |
| `mlx-audio` | — | No verificada | Apple Silicon | — | — | — | Fuera de objetivo |
| NeMo | — | Apache-2.0 | NVIDIA | — | — | — | Solo referencia del autor |
| `llama.cpp` / `whisper.cpp` upstream | — | MIT | CPU/GPU | — | — | — | **No soporta** esta arquitectura |
| SGLang | — | Apache-2.0 | NVIDIA/AMD | — | — | Sí (OpenAI) | Evaluar en M4 |
| LiteLLM | — | MIT | — | — | — | Proxy | No es un motor; cliente objetivo |

## 2. `transformers` (implementación de referencia)

**Qué es.** Integración oficial de `CohereAsrV2ForConditionalGeneration` en
Transformers. Es la implementación contra la que se valida el resto.

**Confirmado:**

- Requiere Python ≥ 3.11; el código del modelo está en 5.27.0 (publicado el
  2026-12-07). Se puede fijar la versión en lugar de instalar `main`.
- `apply_transcription_request(audio, language=..., transcript_mode=...)` construye el
  prompt; el pipeline `automatic-speech-recognition` **no** funciona con este modelo.
- Audio > 35 s se trocea en chunks de 30–35 s en un punto silencioso; `max_audio_clip_s`
  y `overlap_chunk_second` son ajustables.
- Timestamps de 10 ms con `return_alignment_logits=True` +
  `align_word_timestamps`; requiere `torchaudio`.
- Timestamps de 80 ms con `return_word_timestamp_logits=True` (solo CTC).
- Alineación forzada de un texto existente con `get_alignment_logits` /
  `align_word_timestamps`.
- Batch de audios y de chunks; `num_beams` para beam search.
- `torch.compile` con caché estática en aceleradores soportados (ejemplo con CUDA).
- El entrenamiento no cubre las cabeceras de timestamps.

**Limitaciones operativas:**

- No hay servidor HTTP: hay que envolverlo (proceso propio) o escribirlo.
- Cargar el modelo en el mismo proceso que la API arrastra PyTorch y fija versiones.
- En CPU, el rendimiento depende de oneDNN/MKL y del número de hilos; el README del
  port Rust mide la referencia Python en CPU y muestra que es 1,4–5,8× más lenta que
  Rust según el caso.
- `device_map="auto"` reparte capas entre dispositivos si detecta varios; para
  controlar VRAM hay que fijar el dispositivo explícitamente.

**Papel:** motor de **referencia** para validar textos y timestamps, y baseline de
calidad en el benchmark. No es el camino de producción por su peso operativo.

Estado: `C` para la API; `V` para el rendimiento (mediciones del port Rust).

Fuente: model card y documentación de Transformers `cohere_asr_v2`.

## 3. `vLLM`

**Qué es.** Servidor de inferencia de alto throughput con API OpenAI. Cohere publica
`CohereLabs/cohere-transcribe-2.0-vllm` con los mismos pesos en el layout de vLLM,
una imagen Docker (`vllm/vllm-openai:cohere-asr-v2`), flags ajustados y ejemplos.

**Confirmado:**

- `POST /v1/audio/transcriptions` es compatible con el cliente OpenAI. vLLM ofrece
  además `/v1/audio/translations` y `/v1/realtime` (WebSocket); **no aplican a Cohere**,
  que no traduce y no tiene streaming nativo.
- `response_format`: `json`, `text`, `verbose_json`, `diarized_json`; `stream=true`
  para SSE. `diarized_json` solo tiene sentido en modelos con diarización; Cohere no
  la tiene, así que no se expone como capacidad del modelo.
- El repo de Cohere muestra `verbose_json` + `timestamp_granularities[]=word` y
  devuelve timestamps de 80 ms (cabecera CTC), no de 10 ms.
- Batching continuo; RTFx publicado en 1×H100: 4 310 (2B) y 8 120 (Nano) en audio
  largo.
- La imagen oficial de Cohere usa `--trust-remote-code`, `--max-num-seqs 1024`,
  `--max-num-batched-tokens 16384`, `--gpu-memory-utilization 0.9`, CUDA graphs hasta
  1024 y kernels C para RMSNorm/RoPE/SiLU. Son flags de throughput, no de un servicio
  compartido de una sola GPU.
- Límites de subida por variables: `VLLM_MAX_AUDIO_CLIP_FILESIZE_MB` (por defecto
  25 MB), `VLLM_MAX_AUDIO_DECODE_DURATION_S`, `VLLM_MAX_AUDIO_DECODE_BYTES`. La receta
  de Cohere los sube a 700 MB / 4000 s / 512 MiB.
- vLLM soporta NVIDIA CUDA, AMD ROCm (gfx1200/1201 incluidos) e Intel XPU. La imagen
  concreta de Cohere está construida y ajustada para NVIDIA.
- El backend `transformers` de vLLM requiere Transformers ≥ 5.23 para transcripción.

**No confirmado / experimental:**

- Que la implementación de Cohere ASR v2 funcione en ROCm o XPU con la misma imagen.
  Los kernels C, CUDA graphs y flags de compilación son específicos de CUDA; ROCm/XPU
  requerirían otra imagen y validación. Estado: `E` (ROCm) / `P` (XPU).
- Que `timestamp_granularities[]=word` esté disponible en todas las versiones de
  vLLM; está documentado en el repo del modelo, no en la guía genérica de vLLM.
  Verificar en M1.

**Riesgos operativos:**

- `--gpu-memory-utilization 0.9` en una GPU de 32 GB compartida reserva ~28,8 GB. **No
  usar** en Voxmancer; hay que dimensionar a modelo + caché y dejar margen.
- Imagen etiquetada por modelo, no por versión semántica: fijar por **digest**.
- `--trust-remote-code` ejecuta código del repositorio del modelo; aceptable con
  Cohere (Apache-2.0, repo oficial), pero debe ser una decisión consciente.
- El proceso puede tardar minutos en arrancar (compilación/captura de CUDA graphs).

**Papel:** motor GPU de calidad y throughput; adaptador HTTP en Voxmancer.

Estado: `C` en NVIDIA; `E` en ROCm; `P` en Intel XPU.

Fuentes: docs de vLLM (serving, speech-to-text, instalación ROCm/XPU), repo
`CohereLabs/cohere-transcribe-2.0-vllm`.

## 4. `CrispASR`

**Qué es.** Motor C++/ggml (fork de whisper.cpp) con 150 backends, CLI, servidor HTTP
compatible con OpenAI y bindings. Implementa `cohere_v2` (2B y Nano) con GGUF.

**Confirmado:**

- Licencia MIT; binarios Linux (`cpu`, `cuda`, `vulkan`, `hip`), Windows, macOS;
  compilaciones SYCL/CANN/MUSA disponibles según flags.
- Prioridad de backend automática: CUDA > Metal > Vulkan > CPU; se fuerza con
  `--gpu-backend`. Para Cohere, `COHERE_DEVICE=cpu|cuda|metal|vulkan`.
- `v0.8.57` (2026-12-07) es la última release; el repo tiene actividad diaria.
- Servidor: `crispasr --server -m modelo.gguf --port 8081`; endpoints `/inference`,
  `/v1/audio/transcriptions`, `/health`, `/progress`, `/load`, `/backends`; API keys
  por `CRISPASR_API_KEYS`; CORS opcional.
- OpenAI-compatible: `json`, `verbose_json`, `diarized_json`, `text`, `srt`, `vtt`;
  `stream=true` solo en backends con `CAP_STREAMING`.
- Límite de subida 512 MB; inferencia serializada por mutex. Con `--server-workers N`
  se carga **una copia del modelo por worker** (N× RAM/VRAM) y solo las peticiones
  "pure-ASR" con idioma explícito y sin posprocesado compartido corren en paralelo;
  `language=auto` y el aligner serializan. En CPU que ya satura memoria, N workers no
  suele dar speedup (documentado por el proyecto).
- `cohere_v2` declara: detección de idioma, timestamps nativos, timestamps de palabra,
  confianza por token, beam search, puntuación nativa. **No** declara streaming ni
  diarización para este backend.
- Timestamps de palabra a 10 ms; las cabeceras se mantienen a precisión completa en
  todos los GGUF.
- `COHERE_DEVICE` no incluye `hip`; un build HIP usaría el backend genérico, pero no
  hay validación publicada de Cohere en ROCm. Estado: `E`.
- No hay auto-descarga para `cohere_v2`: el GGUF se pasa por ruta.

**Limitaciones operativas:**

- Sin batching: un modelo, una inferencia a la vez. Para concurrencia, réplicas
  (procesos) con modelos cargados, lo que multiplica la RAM.
- Sin streaming para `cohere_v2`: `stream=true` se ignora; la respuesta es bufferizada.
- El servidor no expone métricas Prometheus nativas; Voxmancer mide por fuera
  (duración de la petición, RSS del proceso, etc.).
- Proyecto joven (creado 2026-03) y de un mantenedor principal; MIT permite fork si
  fuera necesario.
- El binario `-vulkan` **no** cae a CPU si falta el driver; elegir el binario correcto.

**Papel:** motor CPU/portátil por defecto; también GPU vía Vulkan/CUDA como alternativa
sin Python.

Estado: `C` en CPU/CUDA/Metal; `V` en CPU (mediciones publicadas); `E` en Vulkan/HIP
para esta arquitectura.

Fuentes: README, `docs/server.md`, `docs/streaming.md`, `docs/feature-matrix.md`,
fichas GGUF de `cstr`.

## 5. `cohere_transcribe_rs` (Second State)

**Qué es.** Port en Rust de la arquitectura `cohere_asr_v2`, con CLI y servidor
OpenAI-compatible. Backend libtorch (CPU) o MLX (Apple).

**Confirmado:**

- Apache-2.0; binarios Linux x86_64/aarch64 (libtorch) y macOS (MLX).
- Lee `config.json`, `processor_config.json`, `tokenizer.json`, `model.safetensors`
  del directorio del modelo.
- Idiomas, `auto`, `verbatim`/`clean`, timestamps de 10 ms, `max-tokens` por chunk,
  chunking de 35 s en el punto más silencioso de los últimos 5 s.
- Servidor: `/v1/audio/transcriptions` (json, text, verbose_json, srt, vtt) y
  `/health`; `timestamp_granularities[]=word`; peticiones serializadas por mutex.
- SRT/VTT del servidor contienen **una sola cue** para todo el fichero; Voxmancer
  tendría que generar subtítulos por segmento.
- Paridad publicada: transcripciones idénticas a la referencia en 16 clips (dos
  modelos) y 56/56 en el set FLEURS del repo; timestamps con una diferencia de 10 ms
  en una palabra (Nano).
- RAM: ~4 GB Nano, ~13 GB 2B (libtorch expande a f32).
- CPU (M4 Pro): Nano 79× tiempo real en 312 s; 2B 27×. Docker CPU virtual: Nano 24×.
- Proyecto joven (creado 2026-03, ~120 estrellas), un mantenedor principal.

**Limitaciones:**

- Solo CPU en Linux (libtorch); no hay backend GPU en Linux.
- No hay batching ni concurrencia real.
- No hay métricas; no hay gestión de VRAM.
- La rama 2B en CPU requiere 13 GB: cabe en 32 GB, pero compite con otros servicios.

**Papel:** candidato alternativo para el servicio CPU permanente, a comparar con
CrispASR en M1 (RSS, RTF, calidad y timestamps). No se adopta sin medir.

Estado: `V` (mediciones y paridad publicadas); `E` en nuestro hardware.

## 6. Descartados o fuera de alcance

| Motor | Motivo |
|---|---|
| `fast-gpu-asr` | Solo NVIDIA, FP8 y CUDA graphs; no aplica a R9700/B50. Útil como referencia de throughput, no como backend. |
| `mlx-audio` | Solo Apple Silicon; fuera del hardware objetivo. |
| NeMo | Implementación de referencia del autor; stack pesado y NVIDIA. No se despliega. |
| `llama.cpp` / `whisper.cpp` upstream | No implementan `cohere_asr_v2`; el soporte GGUF viene de CrispASR. |
| SGLang | Sin validación publicada de esta arquitectura; se evalúa en M4 si hay motivo. |
| LiteLLM | Es un proxy/gateway, no un motor. Se usa como **cliente** de compatibilidad. |
| `onnxruntime` con export propio | No hay export oficial; esfuerzo alto y sin garantía de paridad. |

## 7. Matriz de decisión

Criterios ponderados para el MVP (1–5):

| Criterio | transformers | vLLM | CrispASR | Rust port |
|---|---|---|---|---|
| Calidad/paridad | 5 | 5 | 4 (Q8_0) | 5 |
| Timestamps 10 ms | 5 | 2 (80 ms) | 5 | 5 |
| CPU permanente | 2 | 1 | 4 | 4 |
| GPU throughput | 2 | 5 | 3 | 1 |
| Aislamiento operativo | 2 | 4 | 4 | 4 |
| Madurez/ecosistema | 5 | 5 | 4 | 3 |
| Facilidad de integración | 3 | 4 | 4 | 4 |
| Licencia | 5 | 5 | 5 | 5 |

## 8. Recomendación

1. **CPU (servicio permanente):** CrispASR con Nano Q8_0 como opción por defecto a
   validar en M1. Comparar contra el port Rust y contra Q4_K en el mismo benchmark.
2. **GPU (calidad/throughput):** vLLM con la imagen de Cohere fijada por digest,
   presupuesto de VRAM explícito y flags reducidos. Validar ROCm antes de prometerlo.
3. **Referencia:** `transformers==5.27.0` en un proceso separado, solo para contraste
   y para generar baselines de calidad/timestamps.
4. **No adoptar en MVP:** fast-gpu-asr, mlx-audio, SGLang, NeMo como runtime.
5. **LiteLLM:** mantenerlo como cliente de compatibilidad (OpenAI provider con
   `api_base` propio), no como componente interno.

Esta recomendación es una propuesta; se confirma o se corrige con los resultados de M1.
