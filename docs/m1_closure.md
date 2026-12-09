# Cierre de M1 — auditoría y resumen

**Fecha:** 2026-12-09
**Hito:** M1 — Proof of Concept
**Resultado:** cerrado con criterios obligatorios satisfechos, AC-09 trasladado a M2 y
deuda experimental registrada.
**Host de la auditoría:** Ryzen 7 7730U, 8C/16T, 11 GiB RAM, sin GPU discreta (no es el
host objetivo; ver ADR 0006).

## 1. Alcance validado

- Transcripción de ficheros locales en CPU con CrispASR + Cohere Transcribe 2.0 Nano
  Q8_0.
- Segmentos y timestamps de palabra a 10 ms.
- Contraste con la implementación de referencia `transformers==5.27.0`.
- CLI con salida JSON/TXT/SRT/VTT/Markdown.
- Benchmark reproducible con WER/CER, RTF/RTFx, RSS y fingerprint.

Fuera de M1: API HTTP, cola de trabajos, cancelación, GPU, 2B, diarización y streaming.

## 2. Estado de los criterios de aceptación

| ID | Tipo | Estado | Evidencia |
|---|---|---|---|
| AC-01 | M | **Superado** | `tests/integration/test_cli_and_formats.py::test_cli_writes_valid_json`; JSON válido, exit 0 |
| AC-02 | M | **Superado** | Test parametrizado MP3/M4A con duración ±50 ms; tests de audio WAV/ffprobe |
| AC-03 | M | **Superado** | 5 clips FLEURS es, WER agregado 4,62 % (6/130), `docs/benchmarks/m1.md` |
| AC-04 | M | **Superado** | 10 ms, monotonía y límites validados en tests y en el adaptador |
| AC-05 | M | **Superado** | 5 repeticiones idénticas por clip + test de determinismo |
| AC-06 | M | **Superado** | RTF 0,077–0,087; RSS ~1,0 GB; por debajo de 1,0 en este host |
| AC-07 | M | **Superado** | `fingerprint.json`, comando de reproducción, re-ejecución con texto/palabras idénticos |
| AC-08 | M | **Superado (proceso)** | Test que prohíbe sockets en el proceso de la app; adaptadores HTTP se prueban en M2 |
| AC-09 | M | **Trasladado a M2** | Aprobado por el propietario; no superado ni eliminado. Ver ADR 0010 |
| AC-10 | M | **Superado** | `docs/benchmarks/m1.md` con método, resultados, desviaciones y decisión |
| AC-11 | S | **Superado** | Texto idéntico 3/3; 85 palabras, 100 % ≤ 20 ms (máx. 10 ms) |
| AC-12 | S | **Diferido (Fase B)** | Requiere R9700; hardware futuro, ADR 0006 |
| AC-13 | S | **Pendiente (no bloqueante)** | `turbostat` disponible, no instrumentado en M1 |

Criterios obligatorios restantes: todos superados salvo AC-09, trasladado con
aprobación explícita. M1 puede cerrarse.

> **Actualización 2026-12-09:** AC-09 se evaluó y superó en M2.13 con evidencia de
> cancelación en cola y en ejecución, terminación del proceso hijo y liberación del
> slot. Ver [docs/m2_review.md](m2_review.md) §8.

## 3. Pruebas y verificaciones ejecutadas

| Verificación | Resultado |
|---|---|
| `pytest` (sin artefactos) | 40 pasan, 6 integración omitidos |
| `pytest` con binario/GGUF/audio reales | **46 pasan** |
| `ruff check` | limpio |
| `ruff format --check` | limpio |
| `mypy --strict src/voxmancer` | limpio (15 ficheros) |
| Enlaces internos de documentación | 0 roto |
| Reproducibilidad benchmark clip 1 | texto y palabras idénticos; RTF 0,0872 vs 0,0885 (1,5 %) |
| Historial Git: ficheros pesados | ninguno > 1 MB; sin WAV/MP3/GGUF/safetensors |
| Historial Git: secretos | sin claves, tokens ni claves privadas; sin `.env` |
| Licencias | inventario en `docs/licenses.md` |

## 4. Resultados de referencia (host actual)

| Métrica | Valor |
|---|---|
| CrispASR Nano Q8_0, 4 hilos | RTF 0,077–0,087 (≈11,5–13,0× tiempo real) |
| RSS pico | ~1,0 GB |
| WER agregado (5 clips FLEURS es) | 4,62 % (6/130) |
| WER por clip | 0 %, 0 %, 3,92 %, 13,04 %, 4,76 % |
| Transformers Nano fp32 | ~1,0× tiempo real, ~3,18 GB RSS |
| Paridad texto/tiempos | 3/3 clips, 85 palabras, 100 % ≤ 20 ms |
| Q4_K (3 clips) | mismo WER que Q8_0, RSS 585 MB, RTFx equivalente |

Los errores incluyen sustituciones reales (`aproximarse a un` → `aproximar sus`) y
nombres propios (`Bennet`/`Bennett`, `cypha`/`sifa`). No se ocultan en el informe.

## 5. Desviaciones y límites

1. **Host distinto del objetivo:** sin AVX-512, 11 GiB, sin GPU. Las cifras no se
   extrapolan (ADR 0006).
2. **Muestra de 5 clips:** suficiente para el PoC, insuficiente para IC estables; el
   rango 0–13 % muestra la varianza.
3. **Q4_K solo en 3 clips:** el contraste de cuantización es preliminar.
4. **AC-09 trasladado:** M1 no tiene cola ni cancelación; se implementa en M2.
5. **AC-12/AC-13:** GPU futura y energía sin instrumentar.
6. **Python 3.11 en el host:** el objetivo es 3.12; el código y los tests son
   compatibles con 3.11+.

## 6. Dependencias y licencias

Resumen (detalle en `docs/licenses.md`):

- Runtime Python: **sin dependencias externas** (solo stdlib).
- CrispASR: MIT; Cohere Transcribe 2.0/Nano: Apache-2.0.
- FFmpeg del sistema: se usa como proceso; no se redistribuye. Revisar build
  LGPL/GPL antes de empaquetar.
- Desarrollo: pytest, ruff, mypy, hatchling (MIT).
- Referencia (no runtime): torch (BSD-3), transformers (Apache-2.0), soundfile
  (BSD-3), libsndfile/soxr (LGPL-2.1).
- Datos: FLEURS CC-BY-4.0 (atribución).

## 7. Decisión de cierre

M1 se declara **cerrado**. El código, los tests y los resultados son reproducibles en
el host actual; las limitaciones están documentadas. Se autoriza el commit y push del
cierre de M1. **M2 no se publica sin revisión.**

## 8. Reproducción

```bash
# Tests sin artefactos
PYTHONPATH=src .venv/bin/python -m pytest -q

# Tests de integración (binario + GGUF + audio)
VOXMANCER_TEST_CRISPASR_BIN=/path/crispasr \
VOXMANCER_TEST_GGUF=/path/model.gguf \
VOXMANCER_TEST_AUDIO=/path/spanish.wav \
PYTHONPATH=src .venv/bin/python -m pytest -q

# Benchmark
PYTHONPATH=src .venv/bin/python tools/bench/run.py \
  --binary /path/crispasr --model /path/model.gguf \
  --audio /path/clip.wav --language es --threads 4 --reps 5 \
  --reference-text "..." --out benchmarks/m1/...
```
