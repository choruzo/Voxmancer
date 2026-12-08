# Estado del proyecto

**Última actualización:** 2026-12-08
**Hito actual:** M0 — investigación y diseño
**Puerta:** aprobación del propietario antes de iniciar M1
**Código funcional:** no existe todavía (a propósito)

## 1. Resumen

M0 está documentado y listo para revisión. Se ha investigado el modelo, sus formatos,
límites y ecosistema; se han identificado tres motores viables (CrispASR, vLLM,
transformers) y dos alternativas (port Rust, fast-gpu-asr); se ha definido una
arquitectura de monolito modular con motores fuera de proceso; y se ha fijado un
protocolo de benchmark con criterios de aceptación.

No hay mediciones propias todavía. Todo rendimiento citado en los documentos es de
terceros y está etiquetado como tal. M1 existe precisamente para producir las primeras
medidas en el hardware objetivo.

## 2. Entregables de M0

| Documento | Estado | Contenido |
|---|---|---|
| `README.md` | ✅ | Presentación, estado, principios, índice |
| `AGENTS.md` | ✅ | Reglas de trabajo para agentes |
| `docs/requirements.md` | ✅ | FR/NFR con criterios de aceptación y trazabilidad |
| `docs/architecture.md` | ✅ | Arquitectura, módulos, API, datos, alternativas |
| `docs/roadmap.md` | ✅ | M0–M7 y plan detallado de M1 |
| `docs/research/models.md` | ✅ | Modelo, arquitectura, formatos, límites, cifras |
| `docs/research/inference_backends.md` | ✅ | Motores, licencias, plataformas, decisión |
| `docs/research/hardware_compatibility.md` | ✅ | CPU/ROCm/Vulkan/SYCL, matriz y plan |
| `docs/benchmark_protocol.md` | ✅ | Métricas, datasets, normalización, ejecución |
| `docs/open_questions.md` | ✅ | Decisiones pendientes y bloqueantes |
| `docs/risks.md` | ✅ | Registro de riesgos con mitigaciones |
| `docs/project_status.md` | ✅ | Este documento |
| `docs/adr/0001-project-scope.md` | ✅ | ADR de alcance (propuesto) |

## 3. Hallazgos principales

### 3.1. Confirmado

- Cohere Transcribe 2.0 (2,15 B) y Nano (0,45 B), Apache-2.0, 14 idiomas, español
  incluido.
- Arquitectura FastConformer encoder-decoder con RoPE, QK-Norm, SwiGLU y RMSNorm;
  decoder con GQA.
- Chunk máximo de 35 s; audio largo se trocea en puntos silenciosos (30–35 s).
- Timestamps de palabra a 10 ms con las cabeceras CTC + fronteras; 80 ms si solo se usa
  la CTC (vLLM).
- **No hay streaming nativo**, ni prompting libre, ni diarización.
- La detección de idioma no devuelve etiqueta.
- Pesos bf16: 4,29 GB (2B) y 0,91 GB (Nano). GGUF desde 1,25 GB / 284 MB.
- Ecosistema: transformers 5.27.0, vLLM (imagen propia), CrispASR (GGUF), port Rust,
  fast-gpu-asr (NVIDIA).
- ROCm soporta oficialmente la R9700 (`gfx1201`); vLLM soporta ROCm y nombra
  `gfx1200/1201`.
- Intel valida PyTorch XPU en Arc Pro B50; ggml SYCL soporta Arc B-Series.

### 3.2. Experimental / pendiente

- Cohere ASR v2 en vLLM sobre ROCm (la imagen de Cohere es CUDA).
- CrispASR `cohere_v2` en Vulkan (R9700/B50) y en SYCL/HIP.
- Cohere ASR v2 en vLLM XPU (B50).
- Precisión de timestamps en español (solo evaluada en en/fr/nl por el autor).
- WER en español técnico (no hay dataset público adecuado).
- Calidad de Q4_K en nuestro dominio.
- Comportamiento en fronteras de chunk con habla continua.

### 3.3. Correcciones respecto a supuestos habituales

- `llama.cpp`/`whisper.cpp` upstream **no** implementan esta arquitectura; el soporte
  GGUF es de CrispASR, que es un fork.
- LiteLLM no es un motor de inferencia: es un gateway/cliente.
- vLLM no da timestamps de 10 ms para este modelo; da 80 ms.
- El endpoint de transcripción de OpenAI no admite `timestamp_granularities` en todos
  los motores; hay que validarlo por motor.
- El modo GPU no puede asumir VRAM exclusiva: los flags de Cohere reservan el 90 % de la
  GPU.

## 4. Decisiones propuestas

| ID | Decisión | Estado |
|---|---|---|
| D-01 | Monolito modular Python/FastAPI/SQLite en el MVP | Propuesta (Q-03) |
| D-02 | Motores fuera de proceso, vía HTTP | Propuesta |
| D-03 | CrispASR + Nano Q8_0 como CPU por defecto (a validar) | Propuesta (Q-07) |
| D-04 | vLLM como GPU de calidad, imagen por digest | Propuesta (Q-04) |
| D-05 | transformers solo como referencia/validación | Propuesta (Q-02) |
| D-06 | Implementar `/v1/audio/transcriptions` como superficie de primera clase | Propuesta (Q-06) |
| D-07 | Intel Arc fuera del MVP, solo exploratorio | Propuesta (Q-05) |
| D-08 | Documentación en español, README en inglés | Propuesta (Q-01) |
| D-09 | Sin diarización, streaming ni traducción en el MVP | Propuesta (ADR 0001) |

## 5. Evidencias consultadas

Fuentes primarias consultadas el 2026-12-08:

| Tema | Fuente |
|---|---|
| Model card 2.0 | `huggingface.co/CohereLabs/cohere-transcribe-2.0` |
| Model card Nano | `huggingface.co/CohereLabs/cohere-transcribe-2.0-nano` |
| API de transformers | `huggingface.co/docs/transformers/main/en/model_doc/cohere_asr_v2` |
| Layout y flags de vLLM | `huggingface.co/CohereLabs/cohere-transcribe-2.0-vllm` |
| GGUF 2.0 | `huggingface.co/cstr/cohere-transcribe-2.0-GGUF` |
| GGUF Nano | `huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF` |
| CrispASR | `github.com/CrispStrobe/CrispASR` (README, server, streaming, feature matrix) |
| Port Rust | `github.com/second-state/cohere_transcribe_rs` |
| vLLM (serving/ASR) | `docs.vllm.ai` (online serving, speech-to-text, instalación) |
| vLLM ROCm/XPU | `docs.vllm.ai` (GPU installation) |
| ROCm y R9700 | `rocm.docs.amd.com` (system requirements, GPU specs) |
| R9700 specs | `amd.com` (product page) |
| B50 specs | `intel.com` (Arc Pro B-Series) |
| PyTorch XPU | `intel.com` (PyTorch prerequisites) |
| llama.cpp SYCL | `github.com/ggml-org/llama.cpp` (docs/backend/SYCL.md) |
| LiteLLM transcripción | `docs.litellm.ai/docs/audio_transcription` |

## 6. Bloqueos

| Bloqueo | Impacto | Responsable |
|---|---|---|
| Aprobación de M0 (Q-01..Q-06) | No se inicia M1 | Propietario |
| Validación de ROCm para vLLM/Cohere | Camino GPU incierto | M1 |
| Dataset técnico en español | Calidad real desconocida | M4 (preparar en M1) |
| PSU/airflow con dos GPUs | Despliegue | Propietario (M7) |

## 7. Próximos pasos (tras aprobación)

1. Resolver Q-01..Q-06 y actualizar `docs/open_questions.md` con las respuestas.
2. Scaffolding de M1 (tarea 1 del plan).
3. Descargar y verificar los pesos (revisión + sha256) con autorización.
4. Ejecutar la línea base CPU con CrispASR y el servidor de referencia.
5. Producir `docs/benchmarks/m1.md` y actualizar este documento.

## 8. Historial

| Fecha | Cambio |
|---|---|
| 2026-12-08 | Creación del conjunto documental de M0; investigación inicial; ADR 0001 propuesto. |

## 9. Cómo verificar este estado

```bash
# El repositorio solo contiene documentación en este punto.
ls docs docs/research docs/adr

# Comprobar que no hay código funcional ni commits de M1.
git log --oneline

# Revisar los enlaces y afirmaciones de los documentos.
# (Las fuentes están citadas en cada fichero; no hay resultados propios todavía.)
```
