# Cierre de M6 — funcionalidades avanzadas

**Fecha:** 2026-12-12
**Estado:** cierre de ingeniería aprobado por el propietario con **M6-AC13
parcial**. La integración se realiza con un merge commit que conserva la
historia; el SHA de merge y el nuevo HEAD de `main` se registran en
[project_status.md](project_status.md).
**Rama revisada:** `feat/m6-7-hardening-review` (base `f460762`, 16 commits
sobre `main` `1d33c2c`).
**Evidencias:** [m6_review.md](m6_review.md), [benchmarks/m6.md](benchmarks/m6.md),
[m6_plan.md](m6_plan.md), ADR 0020–0026.

## 1. Alcance entregado

| Bloque | Entrega |
|---|---|
| M6.0 | Plan, requisitos FR-80..FR-91, NFR-17..20, riesgos R-33..R-39 y ADR 0020–0026 |
| M6.1 | Diarización local opcional (`sherpa-onnx`), adaptador sintético restringido a desarrollo, etiquetas `S1..Sn` |
| M6.2 | Análisis LLM opcional por API OpenAI-compatible, Map/Reduce por presupuesto, esquema, citas y procedencia |
| M6.3 | Lotes, prioridad, aging, cancelación y persistencia Live opt-in idempotente |
| M6.4 | Búsqueda FTS5 con filtros, snippets, `matched_field` y reconstrucción del índice |
| M6.5 | Plantillas declarativas y exportaciones TXT/JSON/SRT/VTT/MD/HTML |
| M6.6 | Validación con motores reales y E2E; referencias humanas pendientes |
| M6.7 | Hardening M6-R01…R22: admisión, cancelación, artefactos, retención, privacidad, grounding, diarización y evaluación |
| M6.8 | M6-R23 cancelación efectiva de diarización, M6-R24 no-starvation, M6-R25 temporales atómicos |

## 2. Matriz de aceptación

| Criterio | Estado | Evidencia |
|---|---|---|
| M6-AC01 Alcance y diseño | ✅ | `m6_plan.md`, ADR 0020–0026, `m6_review.md` |
| M6-AC02 Diarización conserva el texto ASR | ✅ | tests y recorrido real |
| M6-AC03 Sin proveedor externo obligatorio | ✅ | desactivado por defecto; `trust_env=False` |
| M6-AC04 LLM configurable e intercambiable | ✅ | cliente OpenAI-compatible + llama.cpp real |
| M6-AC05 Ciclo de vida propio sin slot ASR | ✅ | pools separados y tests de concurrencia |
| M6-AC06 Transcripciones largas / Reduce | ✅ | dos bloques reales y tests de presupuesto |
| M6-AC07 Esquema y citas, sin inventar | ✅ con límites | se eliminan fechas/responsables no citados; revisión humana obligatoria |
| M6-AC08 Lotes, prioridad y FIFO | ✅ | cola deduplicada con aging y garantía de no-starvation |
| M6-AC09 Persistencia Live explícita | ✅ | idempotencia, integridad y E2E Live→LLM |
| M6-AC10 Búsqueda FTS5 | ✅ | triggers, filtros, `matched_field`, backfill |
| M6-AC11 Plantillas y exportaciones | ✅ | HTML escapado, hablantes y citas |
| M6-AC12 Privacidad y borrado | ✅ | TTL=0, purga de derivados, borrado y tests |
| M6-AC13 Evaluación automática y humana | 🟡 parcial | motores reales y métricas automáticas; falta referencia humana de reuniones propias (D-09/D-10) |
| M6-AC14 Documentación y estado | ✅ | este documento, `project_status.md`, `benchmarks/m6.md` |

## 3. Evidencia de validación

- Backend: **587 tests superados / 10 omitidos**; frontend **63**; Playwright
  **10 superados / 2 omitidos**; `ruff`, `ruff format`, `mypy`, `tsc`, build y
  `alembic check` limpios; `uv lock --check` e integridad SQLite correctos.
- Motores reales: CrispASR 0.8.57, `sherpa-onnx` 2.0.4 (1/2/3/5 voces),
  llama.cpp b11934 con Qwen3-1.7B, FTS5 y recorrido E2E completo.
- Cancelación de diarización: proceso hijo con PID, timeout, `SIGTERM`→`SIGKILL`,
  espera a la salida y ausencia de procesos/temporales residuales.
- Los números medidos y sus condiciones están en `docs/benchmarks/m6.md`; no se
  extrapolan a otro hardware.

## 4. Limitaciones aceptadas (abiertas)

- **D-09:** diarización de conversaciones naturales, ruido y habla solapada; no
  hay referencias humanas de reuniones reales.
- **D-10:** calidad factual de actas; la cobertura de un modelo de 1,7 B no es
  aceptable para uso real.
- **D-13:** límites de la heurística de detección de prompt injection.
- **Diarización de una hora no validada:** el límite operativo sigue siendo
  configurable y conservador.
- **Resultados negativos de Qwen3-1.7B:** se mantienen documentados; no se
  presenta como modelo recomendado para actas.
- **Q-14 y Q-15** siguen abiertas.
- **M5-AC11** mantiene su excepción documentada.
- **M4-B** sigue bloqueado por el hardware objetivo.

La diarización automática y la calidad de las actas **no se presentan como
plenamente validadas**. Las funciones experimentales están marcadas como tales
en la API, la UI y la documentación.

## 5. Integración

- Un único PR: `feat/m6-7-hardening-review` → `main`.
- La rama contiene los commits originales de M6, por lo que no se integra
  primero `feat/m6-advanced-features`.
- Merge con historia conservada (merge commit); sin force push.
- Ambas ramas se conservan hasta confirmar la integración.
- El SHA de merge y el nuevo HEAD de `main` quedan en `docs/project_status.md`.
