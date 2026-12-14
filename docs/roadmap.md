# Roadmap

Estado: `M0` — propuesta. Los hitos se cierran con evidencias, no con fechas. Cada
hito tiene criterios de salida verificables; un hito no se abre hasta que el anterior
está aprobado.

## Resumen

| Hito | Objetivo | Salida |
|---|---|---|
| M0 | Investigación, requisitos, arquitectura y riesgos | Documentos revisados y aprobados; ADR 0001 aceptada |
| M1 | Proof of concept: Nano transcribiendo en CPU, con medición | Informe de PoC + primer benchmark reproducible |
| M2 | Backend, API y abstracción de inferencia | API REST + adaptadores + exports + tests |
| M3 | Interfaz web | Flujo completo de subida, visualización y descarga |
| M4 | Observabilidad y optimización | `/metrics`, benchmark comparativo, perfiles |
| M5 | Transcripción en directo (segmentada) | VAD + WebSocket + parciales/definitivos |
| M6 | Funcionalidades avanzadas | Diarización, lotes, LLM local (opcional) |
| M7 | Distribución | Docker/Compose, despliegue nativo, CI/CD, releases |

## M0 — Investigación y diseño (cerrado)

### Objetivo

Reducir la incertidumbre técnica antes de escribir código: qué puede hacer realmente
el modelo, qué motores lo ejecutan, en qué hardware, con qué límites y a qué coste.

### Entregables

- [x] `README.md`, `AGENTS.md`
- [x] `docs/requirements.md`
- [x] `docs/architecture.md`
- [x] `docs/roadmap.md`
- [x] `docs/research/models.md`
- [x] `docs/research/inference_backends.md`
- [x] `docs/research/hardware_compatibility.md`
- [x] `docs/benchmark_protocol.md`
- [x] `docs/open_questions.md`
- [x] `docs/risks.md`
- [x] `docs/project_status.md`
- [x] `docs/adr/0001-project-scope.md`

### Criterios de salida

1. Cada afirmación de capacidad está etiquetada como confirmada, experimental,
   pendiente o no soportada, con fuente primaria.
2. Existe una matriz modelo × motor × hardware con estado y evidencia.
3. La arquitectura recomendada tiene alternativas descartadas y motivos.
4. El plan de M1 tiene criterios de aceptación ejecutables.
5. El propietario aprueba el alcance, el stack y el plan de M1.

### Puerta

**No se escribe código funcional hasta la aprobación de M0.** Las preguntas
bloqueantes están en `docs/open_questions.md` (Q-01..Q-05).

---

## M1 — Proof of Concept

**Estado: cerrado (2026-12-09).** Auditoría en [docs/m1_closure.md](m1_closure.md).
Nano Q8_0 transcribió 5 clips FLEURS es a ~11,5–13× tiempo real en el host actual, con
1 GB de RSS y WER agregado 4,62 %. AC-09 se trasladó a M2; GPU y 2B a Fase B/M4.

### Objetivo

Demostrar, con medidas propias, que Cohere Transcribe 2.0 Nano transcribe un fichero
local en CPU con calidad y latencia aceptables. M1 valida supuestos, no construye
producto.

### Alcance

Dentro:

- Ejecución de **Nano** en CPU mediante CrispASR (GGUF Q8_0) y mediante la
  implementación de referencia de `transformers` como contraste.
- Transcripción de ficheros locales WAV/MP3/M4A con segmentos y timestamps de palabra.
- Medición de RTF/RTFx, latencia, RSS y energía CPU con el protocolo oficial.
- Comparación de textos/timestamps entre motores.
- CLI mínima (`voxmancer transcribe`) y arnés de benchmark.
- Registro de la limitación de hardware y del plan de Fase B (R9700 futura).

Fuera:

- API HTTP, base de datos de jobs, UI, Docker, autenticación.
- Modelo 2B en producción (solo como contraste si el tiempo lo permite).
- Streaming, VAD, diarización, lotes.
- Optimizaciones de cuantización propias o fine-tuning.
- **vLLM/ROCm y Vulkan**: se evalúan cuando la R9700 esté disponible (Fase B/M4), no en
  este host.

### Dependencias

| Dependencia | Estado | Nota |
|---|---|---|
| `transformers==5.27.0` | Disponible | Incluye `cohere_asr_v2`; requiere Python ≥ 3.11 y `torchaudio` para timestamps. |
| Pesos `CohereLabs/cohere-transcribe-2.0-nano` | Apache-2.0 | 912 MB (bf16). Descarga explícita y verificada. |
| CrispASR `v0.8.57` | MIT | Binario Linux; GGUF Q8_0 504 MB. |
| GGUF `cstr/cohere-transcribe-2.0-nano-GGUF` | Apache-2.0 | Q8_0 recomendado por el autor; F16 para contraste. |
| `ffmpeg`/`ffprobe` | Sistema | Versión mínima a fijar en M1 (>= 6.1 recomendado). |
| Audio de prueba con ground truth | Público | FLEURS `es_419` (CC-BY-4.0) y clips del repo del modelo. |

### Plan de trabajo

| # | Tarea | Salida | Est. orientativa |
|---|---|---|---|
| 1 | Scaffolding: `pyproject.toml`, `uv`, `ruff`, `mypy`, `pytest`, layout `src/voxmancer` | Repo ejecutable, `pytest` verde | 0,5 j |
| 2 | Configuración y registro de motores (sin API) | `config.py`, `engines/base.py`, `registry.py` | 0,5 j |
| 3 | Pipeline de audio: `ffprobe`, extracción 16 kHz mono, duración, hash, límites | `audio/` + tests con 3 formatos | 0,5 j |
| 4 | Adaptador CrispASR (HTTP y CLI) | `engines/crispasr.py` + fixtures HTTP | 1 j |
| 5 | Adaptador de referencia `transformers` (proceso separado, `tools/reference_server`) | `engines/reference.py` + script | 1 j |
| 6 | Normalización de resultados y validación temporal | `transcripts/` + tests | 0,5 j |
| 7 | CLI `voxmancer transcribe` (salida JSON/TXT/SRT) | `cli.py` | 0,5 j |
| 8 | Arnés de benchmark v0 (manifiesto, repeticiones, RSS, energía) | `tools/bench/` | 1 j |
| 9 | Ejecución del benchmark CPU (nano Q8_0, nano F16, reference fp32) | `benchmarks/m1/*.jsonl` + informe | 1 j |
| 10 | Contraste de calidad y timestamps entre motores | Tabla de diferencias + WER | 0,5 j |
| 11 | Informe M1, limitación de hardware y plan de Fase B | `docs/benchmarks/m1.md` + status | 0,5 j |

Estimación total orientativa: **7–9 jornadas efectivas**. Es una estimación, no un
compromiso; se ajusta tras la primera tarea. La evaluación GPU no suma aquí porque
requiere hardware futuro.

### Criterios de aceptación

Los criterios `M` son obligatorios para cerrar M1; `S` son deseables y, si no se
cumplen, deben justificarse.

| ID | Tipo | Criterio | Verificación |
|---|---|---|---|
| AC-01 | M | `voxmancer transcribe --model nano --engine crispasr --language es archivo.wav` produce JSON válido con `text`, `segments` y metadatos de motor, y termina con código 0. | Ejecución registrada en el informe. |
| AC-02 | M | WAV, MP3 y M4A del mismo audio se normalizan a 16 kHz mono y su duración coincide con la original ±50 ms. | Test automático con `ffprobe`. |
| AC-03 | M | El texto no está vacío en los 5 clips FLEURS `es_419` de prueba y el WER calculado con el normalizador del protocolo queda registrado (no se exige umbral; se exige medición). | `benchmarks/m1/quality.jsonl` + tabla. |
| AC-04 | M | Con CrispASR Q8_0, cada palabra tiene `start`/`end`, `resolution_ms=10`, y los tiempos son monótonos y dentro de la duración. | Test sobre 3 clips. |
| AC-05 | M | El mismo audio produce texto idéntico en dos ejecuciones greedy con el mismo motor y versión. | Test de reproducibilidad. |
| AC-06 | M | RTF/RTFx y RSS pico medidos para nano Q8_0 en CPU con 25 s de audio; si RTF > 1,0 se documenta como bloqueo y se proponen alternativas (hilos, Q4_K, otro motor) antes de cerrar M1. | Informe con cifras y entorno. |
| AC-07 | M | El benchmark genera un fingerprint de entorno (CPU, kernel, versión de motor, SHA del modelo, flags) y es re-ejecutable con un comando. | `tools/bench/run.py --manifest ...`. |
| AC-08 | M | Durante una transcripción no hay conexiones salientes distintas del motor local configurado. | Test que intercepta `socket.connect`. |
| AC-09 | — | **Diferido a M2.** Cancelación de un job: M1 no tiene gestor de jobs ni servicio HTTP. Se valida con el endpoint `/cancel` y el worker. | Fuera de M1. |
| AC-10 | M | Informe `docs/benchmarks/m1.md` con metodología, resultados, desviaciones y decisión recomendada sobre el motor CPU por defecto. | Revisión del propietario. |
| AC-11 | S | Timestamps de CrispASR y del servidor de referencia coinciden en ≥ 95 % de palabras dentro de 20 ms en 3 clips. | Comparador en el arnés. |
| AC-12 | — | **Diferido.** vLLM en la R9700: hardware futuro, no forma parte de M1. Se evaluará en Fase B con criterio propio. | Fuera de M1. |
| AC-13 | S | Consumo energético de CPU medido con `turbostat` (PkgWatt) durante el benchmark; si no está disponible, se documenta la limitación. | JSON de energía o nota. |

### Salida de M1

- `docs/benchmarks/m1.md` con resultados propios y comparación con cifras upstream
  (atribuidas).
- Decisión registrada: motor CPU por defecto y cuantización por defecto. La viabilidad
  GPU queda pendiente del hardware futuro (Fase B).
- Lista de supuestos de M0 confirmados, corregidos o refutados.
- Actualización de `docs/project_status.md` y de los riesgos.

---

## M2 — Backend y abstracción de inferencia

**Estado: cerrado (2026-12-10).** Plan: [docs/m2_plan.md](m2_plan.md);
revisión: [docs/m2_review.md](m2_review.md).

**Objetivo:** convertir el PoC en un servicio con API, cola persistente y exports.

Alcance:

- FastAPI, SQLite, cola de jobs, workers, cancelación, reintentos.
- `/v1/audio/transcriptions` compatible y `/api/v1/jobs`.
- Adaptadores CrispASR y vLLM estables; registro de capacidades.
- Exportadores TXT/JSON/SRT/VTT/Markdown.
- Tests de contrato y de integración con motores falsos.
- OpenAPI versionado.

Salida: API funcional con tests; job de 2 h completado; cancelación verificada;
contrato OpenAI validado con el cliente oficial.

## M3 — Interfaz web

**Estado: cerrado y publicado (2026-12-10) en `2ef4a80`.** Evidencia:
[docs/m3_validation.md](m3_validation.md); hallazgos residuales:
[docs/m3_review.md](m3_review.md).

**Objetivo:** flujo completo sin tocar la API a mano.

Alcance:

- SPA (React + TypeScript + Vite) servida por la API.
- Drag & drop, selección de modelo/idioma/motor, progreso, cancelación.
- Visor de transcripción editable, reproductor sincronizado, historial.
- Descarga de exports; estado del servicio.
- Accesibilidad AA e i18n es/en.

Salida: un usuario completa subida → transcripción → edición → descarga sin errores;
auditoría de accesibilidad sin violaciones críticas.

## M4 — Observabilidad y optimización

**Estado: M4-A con evidencia ejecutada, pendiente de revisión final; M4-B bloqueado
por hardware.** Plan: [docs/m4_plan.md](m4_plan.md). Informe y hallazgos:
[docs/m4_review.md](m4_review.md), [docs/benchmarks/m4.md](benchmarks/m4.md).

**Objetivo:** saber qué cuesta cada transcripción y comparar motores/hardware.

Alcance:

- `/metrics` completo, dashboards Grafana de referencia.
- Benchmark comparativo: 2B, Nano, Whisper large-v3-turbo; CPU, ROCm, Vulkan.
- WER/CER en español (FLEURS, Common Voice, técnico), ruido y acentos.
- Perfiles de ejecución (hilos, batch, VRAM), guía de tamaño.
- Límites de admisión y presupuesto de VRAM.

Salida: informe comparativo reproducible; decisiones de despliegue por perfil.

## M5 — Transcripción en directo (segmentada)

**Estado:** cerrado e integrado en `main` con el merge `9925dc9` (PR #4,
2026-12-11). Excepción documentada: M5-AC11 continuo es `completed_incomplete` por 8
segmentos vacíos. Plan: [m5_plan.md](m5_plan.md), revisión:
[m5_review.md](m5_review.md).

**Objetivo:** micrófono y audio del sistema con resultados parciales honestos.

Alcance:

- Captura, VAD, segmentación, re-decodificación.
- WebSocket con parciales/definitivos etiquetados.
- Grabación opcional.
- Medición de latencia hasta primer parcial y de RTF sostenido.

Restricción: el modelo no tiene streaming nativo; la UI y la API deben decirlo.

Salida: sesión de 10 min con latencia acotada y sin duplicar texto; documentación de
la diferencia entre "parcial" y "definitivo".

## M6 — Funcionalidades avanzadas

**Estado:** cerrado en ingeniería el 2026-12-12 con M6-AC13 parcial. Rama de
revisión `feat/m6-7-hardening-review` integrada en `main` mediante el PR #6
(merge `a4f2b27`). Cierre y límites: [m6_closure.md](m6_closure.md); plan y
contratos: [m6_plan.md](m6_plan.md); ADR 0020–0026.

**Objetivo:** diarización local, análisis LLM opcional, lotes con prioridad,
persistencia explícita de sesiones Live, búsqueda y exportaciones avanzadas, con
datos derivados tratados como sensibles.

Alcance:

- Diarización post-proceso, CPU-capable, etiquetas `S1..Sn` (no identidades).
- LLM vía API compatible con OpenAI/LiteLLM, desactivado por defecto, con citas a
  segmentos y validación de esquema.
- Lotes, prioridades y cancelación; persistencia Live opt-in.
- Búsqueda FTS5 y plantillas/exportaciones con hablantes y resumen.
- Evaluación con referencias verificables y revisión humana separada.

Suborden: 0 diseño/contratos, 1 diarización, 2 LLM, 3 lotes/prioridades y
persistencia Live, 4 búsqueda, 5 plantillas/exportes, 6 validación integral.

Restricción: ningún servicio externo obligatorio; sin GPU obligatoria; sin
publicar audios ni textos privados.

Salida: funcionalidades implementadas con tests, migración, documentación y
evidencia; revisión del propietario antes de cualquier merge.

## M7 — Distribución

**Estado:** autorizado el 2026-12-12. Plan: [m7_plan.md](m7_plan.md).

- Docker/Compose con motores fijados por digest.
- Instalación nativa documentada (sin tocar el sistema del usuario).
- CI/CD, releases versionadas, pruebas de integración.
- Guía de hardware y presupuesto de VRAM.

### Ampliación de distribución posterior a M7

El 2026-12-14 el propietario solicitó los [instaladores Docker](installers.md)
para Linux x86_64 y Windows x64, con una interfaz web temporal y estados de
instalación (NFR-01, NFR-06 y NFR-15). El contenedor sigue ejecutando Linux
amd64. La validación en Docker Desktop para Windows queda separada de la
validación del motor en Linux. Véase [ADR 0029](adr/0029-docker-installers.md).

## M8 — Inteligencia y proveedores de IA

Autorizado el 2026-12-14. FR-92..FR-97. Configuración de proveedores compatibles
con OpenAI, descubrimiento de modelos, elección por grabación, consentimiento,
consumo, apuntes, instrucciones, conversación con citas navegables y seguimiento
de tareas con plazos relativos. Se conserva la
transcripción local. La validación factual D-10 requiere revisión humana.
