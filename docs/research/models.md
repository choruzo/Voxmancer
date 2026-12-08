# Investigación: modelos Cohere Transcribe 2.0

Consultado: **2026-12-08**. Fuentes primarias: model cards de Hugging Face, documentación
de Transformers, repositorio vLLM del modelo y fichas GGUF de CrispASR. Las cifras de
rendimiento son **del proveedor** salvo que se indique lo contrario; no son mediciones
de Voxmancer.

## 1. Leyenda de estado

| Código | Significado |
|---|---|
| `C` | Confirmado en fuente primaria (documentación oficial del modelo o del motor). |
| `V` | Validado externamente por el proyecto upstream en hardware de la misma clase, no en el nuestro. |
| `E` | Experimental: soporte declarado, sin validación publicada en el dispositivo objetivo. |
| `P` | Pendiente de validación: sin evidencia suficiente; no asumir. |
| `N` | No soportado. |

## 2. Identidad y licencia

| Campo | Cohere Transcribe 2.0 | Cohere Transcribe 2.0 Nano |
|---|---|---|
| Repositorio | `CohereLabs/cohere-transcribe-2.0` | `CohereLabs/cohere-transcribe-2.0-nano` |
| Parámetros | ~2,15 B | ~0,45 B |
| Licencia | Apache-2.0 | Apache-2.0 |
| Arquitectura | Conformer encoder-decoder (FastConformer + Transformer decoder) | Ídem, encoder más pequeño |
| Pesos | `model.safetensors` bf16, 4 294,82 MB | `model.safetensors` bf16, 912,15 MB |
| Escalas FP8 | `fp8_scales.safetensors` (0,04 MB) para el encoder | `fp8_scales.safetensors` (0,02 MB) |
| Idiomas | 14 | 14 |
| Fecha de publicación | 2026-12-07 | 2026-12-07 |

Idiomas (códigos ISO-639-1): `ar`, `de`, `el`, `en`, `es`, `fr`, `it`, `ja`, `ko`,
`nl`, `pl`, `pt`, `vi`, `zh`.

Estado: `C` para todos los datos de la tabla (model cards).

## 3. Arquitectura

Datos de la model card, la documentación de Transformers y la ficha GGUF:

| Componente | 2.0 | 2.0 Nano |
|---|---|---|
| Entrada | waveform → log-Mel 128 bins, 25 ms ventana / 10 ms salto, 16 kHz mono | ídem |
| Submuestreo | 8× (tres convoluciones stride 2, SiLU) → frames de 80 ms | ídem |
| Encoder | 48 bloques FastConformer, d=1280, 8 cabezas, FFN SwiGLU 3840, RoPE, QK-RMSNorm, conv module (GLU, depthwise k=9, BatchNorm) | 24 bloques, d=768, FFN 2304 |
| Decoder | 8 capas, d=1024, GQA 8 query / 4 KV, head dim 128, SwiGLU 3072, RMSNorm, embedding atado | 4 capas, d=1024 |
| Vocabulario | BPE 16 384 | ídem |
| Cabecera de timestamps CTC | bloque 8 del encoder, 14 964 piezas + blank, frames de 80 ms | ídem |
| Cabecera de fronteras de palabra | bloque 24 + log-Mel, 4 bloques convolucionales dilatados (1,2,4,8), resolución 10 ms | bloque 18 |
| Chunk máximo | 35 s | 35 s |
| `max_position_embeddings` encoder | 5000 | 5000 |

El encoder es **bidireccional**: no hay atención causal ni caché de estados entre
ventanas. Esto explica la ausencia de streaming nativo y el coste de re-decodificar
una ventana completa en cada paso.

Estado: `C`.

## 4. Capacidades confirmadas

| Capacidad | Detalle | Estado |
|---|---|---|
| Transcripción offline | Audio de cualquier duración, troceado interno | `C` |
| 14 idiomas | Incluido español (`es`) | `C` |
| Detección de idioma | `language=None`; **no devuelve la etiqueta detectada** | `C` |
| Modo verbatim | Conserva muletillas y repeticiones (por defecto) | `C` |
| Modo clean | Elimina muletillas y repeticiones | `C` |
| Timestamps por palabra | 10 ms con transformers/CrispASR; 80 ms en vLLM | `C` |
| Alineación forzada | Alinear un texto dado a un audio, sin decodificar | `C` |
| Batch | Lista de audios, un idioma/modo por audio | `C` |
| Beam search | `num_beams` en `generate`; `-bs` en CrispASR | `C` |
| Puntuación y mayúsculas | El modelo las produce de forma nativa | `C` |
| Chino/japonés | Timestamps a nivel de token, no de palabra | `C` |

## 5. Limitaciones confirmadas

| Limitación | Implicación para Voxmancer | Estado |
|---|---|---|
| **Sin streaming nativo** | El modo directo debe ser VAD + segmentos + re-decodificación; jamás presentarlo como streaming del modelo. | `C` |
| **Sin prompting libre ni vocabulario personalizado** | No se puede sesgar hacia jerga con un prompt. Los "hotwords" de CrispASR no están disponibles para este backend. | `C` |
| **Sin diarización** | Requiere componente externo (M6). | `C` |
| Detección de idioma sin etiqueta | Con `auto`, no se puede mostrar "idioma detectado"; se muestra `null`. | `C` |
| Detección peor en clips < 4 s | +0,90 pp WER (2B) y +2,29 pp (Nano) en Common Voice < 3 s; conviene pasar idioma explícito y fusionar segmentos VAD < 4 s. | `C` |
| Timestamps evaluados solo en en/fr/nl | La precisión en español no está publicada; hay que medirla. | `C` (alcance), `P` (calidad es) |
| vLLM sirve timestamps de 80 ms | Para 10 ms hay que usar transformers o CrispASR. | `C` |
| Chunk máximo 35 s | La continuidad entre chunks depende del troceado en punto silencioso; hay que validar duplicaciones/pérdidas en fronteras. | `C` + `P` |
| Sin etiqueta de idioma detectado | Métrica de idioma no disponible en `auto`. | `C` |
| Sin traducción | No es un modelo de traducción; la API no debe ofrecer `translate`. | `C` |
| Sin control de estilo | Solo `verbatim`/`clean`. | `C` |

## 6. Troceado de audio largo

- El procesador de Transformers corta el audio en un punto silencioso **entre 30 y
  35 s** desde el inicio del chunk. `max_audio_clip_s` y `overlap_chunk_second` son
  ajustables en el feature extractor.
- La implementación de CrispASR corta en los 100 ms más silenciosos de los últimos 5 s
  de cada ventana de 35 s, y desplaza los tiempos para que sean continuos.
- La implementación Rust corta en el punto más silencioso de los últimos 5 s de cada
  chunk de 35 s.
- vLLM recibe el fichero completo y aplica su propio pipeline de audio; el chunking
  del modelo se gestiona dentro del motor.

Riesgo asociado: palabras cortadas o duplicadas en la frontera. Debe medirse con audio
con habla continua de 10–30 min y con pausas justo en la frontera.

Estado: `C` para el comportamiento documentado; `P` para la calidad en fronteras.

## 7. Formatos de pesos y cuantizaciones

### 7.1. Originales

| Formato | Tamaño 2B | Tamaño Nano | Uso |
|---|---|---|---|
| `safetensors` bf16 | 4 294,82 MB | 912,15 MB | transformers, referencia |
| `fp8_scales.safetensors` | 0,04 MB | 0,02 MB | `fast-gpu-asr` (GEMMs FP8) |
| Layout vLLM | mismo checkpoint | mismo checkpoint | repo `…-vllm` |

### 7.2. GGUF (CrispASR)

Publicados por `cstr`, Apache-2.0, con las cabeceras de timestamps a precisión completa.

**2B:**

| Fichero | Tamaño | Transcripciones exactas vs referencia | CER | Tiempos de palabra (10 ms) |
|---|---|---|---|---|
| F16 | 4,3 GB | 56/58 | 0,116 % | 922/942 (936) |
| **Q8_0** | 2,3 GB | 55/58 | 0,145 % | 915/942 (931 ≤10 ms) |
| Q6_K | 1,8 GB | 51/58 | 0,203 % | 900/942 (925) |
| Q5_K | 1,5 GB | 51/58 | 0,203 % | 877/942 (912) |
| Q5_0 | 1,5 GB | 51/58 | 0,242 % | 852/942 (895) |
| Q4_K-down-Q5_K | 1,31 GB | 41/58 | 0,455 % | 804/942 (866) |
| Q4_K | 1,25 GB | 37/58 | 0,475 % | 844/942 (906) |

**Nano:**

| Fichero | Tamaño | Exactas | CER | Tiempos |
|---|---|---|---|---|
| F16 | 919 MB | 56/58 | 0,019 % | 934/953 (951) |
| **Q8_0** | 504 MB | 55/58 | 0,048 % | 928/953 (948) |
| Q6_K | 398 MB | 48/58 | 0,135 % | 883/953 (911) |
| Q5_K | 339 MB | 51/58 | 0,222 % | 837/953 (871) |
| Q5_0 | 339 MB | 47/58 | 0,203 % | 880/953 (923) |
| Q4_K | 284 MB | 31/58 | 0,715 % | 767/953 (816) |

Lectura: **Q8_0 es el compromiso recomendado** por el autor. En Nano, Q4_K pierde
muchas transcripciones exactas en el set de paridad; no debe ser el valor por defecto
sin medir WER en nuestro dominio. Q4_K puede seguir siendo útil para el servicio CPU
permanente si el WER medido es aceptable; se decide en M1 (AC-06).

Aviso: el set de paridad son 58 clips (28 FLEURS × 2 modos + 1 clip con disfluencias),
no un benchmark amplio. No extrapolar a calidad global.

Estado: `V` (mediciones publicadas por el autor de los GGUF, en Metal/CUDA/T4 y CPU).

## 8. Rendimiento publicado (del proveedor, no nuestro)

### 8.1. Calidad

| Benchmark | 2.0 | Nano | Referencia |
|---|---|---|---|
| Open ASR Leaderboard, 9 sets (WER %) | 4,97 | 5,77 | whisper-large-v3: 8,24 |
| Open ASR Leaderboard, 7 sets | 4,39 | 5,22 | — |
| Far-field | 8,13 | 12,95 | — |
| Long-form, 6 sets | 7,77 | 8,20 | — |
| CHiME-6 | 13,26 | 14,92 | — |
| EdAcc (acentos) | 11,99 | 12,84 | — |
| FLEURS 14 idiomas (WER/CER) | 2,99 | 4,51 | — |
| FLEURS **español** | **2,06** | **2,68** | whisper-large-v3: 2,53 |
| SwitchLingua (code-switching) | 7,05 | 14,91 | — |
| HushBench (clips con salida) | 0,00 % | 0,61 % | — |
| Timestamps F1 (FA-Bench, 20 ms) | 71,0 | 71,4 | — |
| Timestamps F1 (Nyra, 50 ms) | 83,1 | 83,4 | — |

Los valores son ejecuciones del proveedor o del leaderboard, según la model card.
`es` es WER sobre FLEURS, no dominio técnico.

### 8.2. Throughput publicado

| Motor/hardware | 2B | Nano |
|---|---|---|
| vLLM, 1×H100, audio largo | 4 310 RTFx | 8 120 RTFx |
| vLLM, 1×H100, con timestamps 80 ms | 3 969 RTFx | 6 115 RTFx |
| Open ASR Leaderboard, 1×H200 (RTFx) | 8 718 | 20 472 |

No son extrapolables a la R9700 ni al B50. La latencia citada por Cohere para
`fast-gpu-asr` (0,14 s para 60 s de audio en una B200) es de NVIDIA y no aplica.

### 8.3. CPU (CrispASR, mediciones upstream)

| Modelo/quant | Hardware | Clip | Total | × tiempo real | RSS pico |
|---|---|---|---|---|---|
| 2B Q8_0 | x86 4 hilos (VPS compartida) | 25 s DE | 24,1 s | 1,0× | 2,7 GB |
| 2B Q4_K | ídem | 25 s | 18,7 s | 1,3× | 1,7 GB |
| Nano F16 | x86 AVX-512, 4 hilos | 25 s DE | 3,7 s | 6,8× | 1,08 GB |
| Nano Q8_0 | ídem | 25 s | 5,1 s | 4,9× | 0,68 GB |
| Nano Q4_K | ídem | 25 s | 2,7–3,2 s | 7,9–9,3× | 0,58 GB |

Son cifras de un VPS de 4 núcleos bajo carga, con ±20–30 % declarado. El 9900X
(12 núcleos, AVX-512) debería ser más rápido, pero **no lo hemos medido**.

### 8.4. CPU (implementación Rust, mediciones upstream)

| Modelo | Hardware | 312 s de audio | × tiempo real | RSS pico |
|---|---|---|---|---|
| Nano | M4 Pro, libtorch CPU | 3,98 s | 79× | 3,0 GB |
| Nano | Docker Ubuntu, CPU virtual | 13,0 s | 24× | 3,3 GB |
| 2B | M4 Pro, libtorch CPU | 11,6 s | 27× | 13,2 GB |

El port Rust necesita ~4 GB de RAM para Nano y ~13 GB para 2B, según su README
(libtorch expande bf16 a f32). Es una alternativa interesante para CPU, pero es un
proyecto joven y de un solo mantenedor principal; ver riesgos.

## 9. Ecosistema

| Integración | Soporte | Estado | Nota |
|---|---|---|---|
| `transformers` 5.27.0 | Oficial | `C` | Requiere Python ≥3.11; `torchaudio` para timestamps; no soporta el pipeline `automatic-speech-recognition`. |
| vLLM | Oficial (repo `…-vllm`) | `C` | Imagen `vllm/vllm-openai:cohere-asr-v2`; endpoint OpenAI; timestamps de 80 ms. |
| CrispASR | Tercero | `C`/`V` | GGUF, CLI, servidor OpenAI-compatible, 10 ms, CPU/CUDA/Metal/Vulkan. |
| `cohere_transcribe_rs` | Tercero (Second State) | `V` | Rust + libtorch (CPU) o MLX; servidor OpenAI; timestamps 10 ms. |
| `fast-gpu-asr` | Tercero | `E` | Batch offline NVIDIA, FP8, CUDA graphs; no aplica a ROCm/Intel. |
| `mlx-audio` | Tercero | `C` | Apple Silicon; fuera de nuestro objetivo. |
| NeMo | Referencia del autor | `C` | Usado para validar la paridad; no es una vía de despliegue nuestra. |

## 10. Implicaciones para Voxmancer

1. **El motor determina la resolución de timestamps.** La API debe exponer
   `resolution_ms` y no prometer 10 ms cuando se usa vLLM.
2. **El chunking de 35 s es del modelo.** Voxmancer no debe re-trocear por su cuenta
   sin evidencia; debe confiar en el motor y validar fronteras.
3. **No hay prompt de vocabulario.** La mejora de jerga técnica tendrá que venir de
   posprocesado (glosario, corrección) o de otro modelo, no de "hotwords" del modelo.
4. **La detección de idioma no es observable.** Para métricas de idioma hay que usar
   un detector externo o el idioma explícito.
5. **La calidad en español técnico es desconocida.** FLEURS `es` no cubre jerga IT;
   hay que construir un set propio con licencia clara (ver benchmark).
6. **Nano es el candidato natural para CPU permanente**; 2B para calidad. La decisión
   exacta (Q8_0 vs Q4_K, CrispASR vs Rust vs transformers) se toma en M1 con medidas.

## 11. Preguntas abiertas específicas

- ¿Cuál es el WER real en español técnico (jerga IT, acrónimos, nombres de producto)?
- ¿Cuánta degradación introducen las fronteras de chunk en habla continua?
- ¿La precisión de timestamps en español es comparable a en/fr/nl?
- ¿Q4_K de Nano es aceptable en nuestro dominio o solo Q8_0/F16?
- ¿El modo `clean` elimina información útil para actas (muletillas con valor)?
