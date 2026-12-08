# Estado del proyecto

**Última actualización:** 2026-12-08
**Hito actual:** M1 — Proof of Concept (en ejecución, CPU-only)
**M0:** cerrado y aprobado (2026-12-08)
**M2:** bloqueado hasta la revisión de los resultados de M1

## 1. Resumen

M0 está cerrado. El propietario aprobó Q-01 a Q-06 y autorizó el inicio de M1 con las
siguientes prioridades:

- CrispASR + Nano Q8_0 como candidato principal en CPU.
- Transformers como implementación de referencia.
- vLLM con esfuerzo limitado; **la R9700 es hardware futuro** y su evaluación se
  difiere a la Fase B.
- Intel Arc fuera del soporte obligatorio del MVP.
- Contrato OpenAI estricto: no se simulan capacidades que el modelo no posee.

El host donde se ejecuta M1 no es el host objetivo: es un Ryzen 7 7730U con 11 GiB de
RAM, GPU integrada y sin ROCm. Por tanto, M1 es **CPU-only** y sus cifras se etiquetan
como cotas de este equipo, no como rendimiento del 9900X/R9700.

## 2. Cierre de M0 — checklist

| Criterio | Evidencia | Estado |
|---|---|---|
| Cada capacidad etiquetada (confirmada/experimental/pendiente/no soportada) | `docs/research/models.md`, `inference_backends.md`, `hardware_compatibility.md` | ✅ |
| Matriz modelo × motor × hardware con estado y evidencia | `hardware_compatibility.md` §4 | ✅ (disponibilidad GPU anotada) |
| Arquitectura recomendada con alternativas y motivos | `architecture.md` §16, `adr/0001` | ✅ |
| Plan de M1 con criterios ejecutables | `roadmap.md` (M1, AC-01..AC-13) | ✅ |
| Aprobación del propietario | ADR 0002 (Q-01..Q-06) | ✅ 2026-12-08 |
| Decisiones registradas en ADR | ADR 0001–0005 | ✅ |
| Sin resultados inventados | Sin mediciones propias aún; cifras de terceros atribuidas | ✅ |

**M0 queda cerrado.** La limitación de hardware no invalida el cierre: M0 es
investigación y diseño; la validación experimental corresponde a M1 y a la Fase B.

## 3. Decisiones aceptadas

| ID | Decisión | Registro |
|---|---|---|
| D-01 | Monolito modular Python/FastAPI/SQLite | ADR 0003 |
| D-02 | Motores fuera de proceso, vía HTTP/CLI | ADR 0004 |
| D-03 | CrispASR + Nano Q8_0 como CPU principal (a validar) | ADR 0004 |
| D-04 | Transformers 5.27.0 como referencia | ADR 0004 |
| D-05 | vLLM en la R9700 cuando el hardware esté disponible | ADR 0002/0004 |
| D-06 | `/v1/audio/transcriptions` con contrato estricto | ADR 0005 |
| D-07 | Intel Arc fuera del soporte obligatorio | ADR 0002 |
| D-08 | Documentación en español; código/README/API en inglés | ADR 0002 |
| D-09 | Sin diarización, streaming ni traducción en MVP | ADR 0001/0002 |
| D-10 | Validación GPU diferida a Fase B (R9700 futura); M1/M2 CPU-only | ADR 0006 |

## 4. Hallazgos de la investigación

### 4.1. Confirmado

- Cohere Transcribe 2.0 (2,15 B) y Nano (0,45 B), Apache-2.0, 14 idiomas.
- Chunk máximo de 35 s; audio largo troceado en puntos silenciosos.
- Timestamps de palabra a 10 ms (CTC + fronteras) o 80 ms (solo CTC, vLLM).
- **Sin streaming nativo, sin prompting libre, sin diarización.**
- Detección de idioma sin etiqueta; peor en clips < 4 s.
- Pesos bf16: 4,29 GB / 0,91 GB; GGUF desde 1,25 GB / 284 MB.
- `transformers==5.27.0` incluye `cohere_asr_v2`; vLLM tiene imagen propia; CrispASR
  soporta GGUF; el port Rust existe pero es joven.

### 4.2. Experimental / pendiente

- Cohere ASR v2 en vLLM sobre ROCm (hardware futuro, imagen CUDA).
- CrispASR `cohere_v2` en Vulkan/SYCL/HIP.
- Precisión de timestamps en español.
- WER en español técnico.
- Calidad de Q4_K en nuestro dominio.

### 4.3. Correcciones

- `llama.cpp` upstream no implementa esta arquitectura; el GGUF es de CrispASR.
- LiteLLM es un gateway, no un motor.
- vLLM no da 10 ms para este modelo.
- Los flags de Cohere para vLLM reservan el 90 % de la GPU.
- El host actual no es el host objetivo; la R9700 es hardware futuro.

## 5. Entorno de ejecución

| Componente | Actual (M1) | Objetivo (futuro) |
|---|---|---|
| CPU | Ryzen 7 7730U, 8C/16T, AVX2 | Ryzen 9 9900X, AVX-512 |
| RAM | 11 GiB | 32 GB DDR5 |
| GPU | Radeon integrada, sin ROCm | R9700 32 GB + B50 16 GB |
| Python | 3.14 del sistema; 3.11 disponible | 3.12 objetivo |
| ffmpeg | Disponible | ≥ 6.1 |

Consecuencia: no se pueden validar RTF/RSS del host objetivo desde aquí. Se registra
como riesgo R-23 y se repetirá en Fase B.

## 6. Estado de M1

| Tarea | Estado |
|---|---|
| Scaffolding del proyecto | ✅ (`pyproject.toml`, `src/voxmancer`, tests, ruff/mypy) |
| Configuración y registro de motores | ✅ básico (`config.py`, `engines/base.py`) |
| Pipeline de audio | ✅ (`audio/probe.py`, `audio/extract.py` + tests) |
| Adaptador CrispASR | ✅ (CLI, 10 ms, errores normalizados + test de integración) |
| Servidor de referencia Transformers | ✅ CLI de referencia (`tools/reference/transcribe.py`) |
| Normalización/validación | ✅ (`transcripts/validate.py` + tests) |
| CLI | ✅ (`voxmancer transcribe`, formatos json/txt/srt/vtt/md) |
| Arnés de benchmark | ✅ (`tools/bench/run.py`, fingerprint, WER/CER) |
| Benchmark CPU | ✅ 3 clips, 5 repeticiones (`docs/benchmarks/m1.md`) |
| Contraste y WER | ✅ texto idéntico 3/3, WER agregado 2,33 % |
| Informe M1 | ✅ preliminar (`docs/benchmarks/m1.md`) |
| GPU (vLLM/ROCm) | ⏸️ Diferido a Fase B (R9700 futura) |

### 6.1. Primeros resultados (host actual, no el objetivo)

| Métrica | Valor |
|---|---|
| Inferencia Nano Q8_0 (CPU, 4 hilos) | 11,5–13,0× tiempo real (RTF 0,077–0,087) |
| Tiempo de pared por clip (incluye carga) | 1,34 s / 1,47 s / 2,56 s |
| RSS pico | ~1,0 GB |
| WER agregado (3 clips FLEURS es) | 2,33 % (2 errores / 86 tokens) |
| Paridad con Transformers | texto 3/3 idéntico; 100 % de palabras ≤ 20 ms |
| Transformers fp32 (referencia) | ~1,0× tiempo real, ~3,18 GB RSS |
| Q4_K vs Q8_0 | mismo WER, 585 MB vs 1 007 MB, RTFx equivalente |

Detalle, limitaciones y crítica: [docs/benchmarks/m1.md](benchmarks/m1.md).

### 6.2. Pendiente para cerrar M1

- AC-09 (cancelación ≤ 5 s): pertenece al gestor de jobs; se implementa en M2. En M1
  no hay servicio que cancelar.
- Ampliar la muestra de clips y calcular IC bootstrap (AC-03 estricto).
- Repetir en el host objetivo cuando exista (Fase B).
- Validación de red AC-08: cubierta por test del proceso de la app; los adaptadores
  HTTP de M2 tendrán su propio test contra un servidor local.

## 7. Bloqueos

| Bloqueo | Impacto | Responsable |
|---|---|---|
| R9700 no disponible | Sin validación GPU | Propietario (cuando exista) |
| Host de 11 GiB / sin AVX-512 | Cifras no representativas | M1/Fase B |
| Dataset técnico en español | Calidad real desconocida | M4 (preparar en M1) |

## 8. Evidencias consultadas

| Tema | Fuente |
|---|---|
| Model card 2.0 / Nano | Hugging Face `CohereLabs/cohere-transcribe-2.0{,-nano}` |
| API Transformers | `huggingface.co/docs/transformers/main/en/model_doc/cohere_asr_v2` |
| vLLM Cohere | `CohereLabs/cohere-transcribe-2.0-vllm` |
| GGUF | `cstr/cohere-transcribe-2.0-GGUF`, `cstr/cohere-transcribe-2.0-nano-GGUF` |
| CrispASR | `github.com/CrispStrobe/CrispASR` |
| Rust port | `github.com/second-state/cohere_transcribe_rs` |
| vLLM ASR/ROCm/XPU | `docs.vllm.ai` |
| ROCm/R9700 | `rocm.docs.amd.com`, `amd.com` |
| B50 | `intel.com` (ARK y datasheet) |
| LiteLLM | `docs.litellm.ai/docs/audio_transcription` |

## 9. Historial

| Fecha | Cambio |
|---|---|
| 2026-12-08 | M0 creado y commiteado (`dc38a14`), push a `origin/main`. |
| 2026-12-08 | Q-01..Q-06 aprobadas; ADR 0002–0005; M0 cerrado; M1 iniciado. |
| 2026-12-08 | Confirmado que la R9700 es hardware futuro; M1 pasa a CPU-only. |
| 2026-12-08 | M1 core: audio, adaptador CrispASR, exportadores, CLI y benchmark; primer resultado CPU. |
