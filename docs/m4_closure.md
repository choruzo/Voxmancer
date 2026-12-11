# Cierre de M4-A — aprobación del propietario

- **Fecha de aprobación:** 2026-12-11.
- **Rama revisada:** `feat/m4-a-evidence` hasta `07770ff`.
- **Estado:** M4-A **cerrado**. M4-B sigue **bloqueado** por ausencia de hardware
  R9700. M5 puede comenzar en `feat/m5-live-transcription`.
- **Base documental:** [m4_final_report.md](m4_final_report.md),
  [m4_review.md](m4_review.md), [benchmarks/m4.md](benchmarks/m4.md) y
  [project_status.md](project_status.md).

## 1. Decisiones aprobadas

Se aprueba el cierre de ingeniería de M4-A y se aceptan sus limitaciones y deuda
experimental documentadas:

- Resultados de los benchmarks CPU del host 7730U.
- Márgenes de no inferioridad y metodología estadística (bootstrap pareado, IC 95 %).
- Observabilidad avanzada y contraste independiente (13/13 métricas de tolerancia).
- Investigación del crecimiento de RSS: escalón temprano y meseta, sin fuga Python
  lineal demostrada.
- Perfiles de ejecución Eco, Balanced, Quality Lite, Quality y Benchmark.
- Mantenimiento del CLI de CrispASR mediante ADR 0015.
- Procedimiento de validación humana del corpus (`review_natural_tech.py`).
- Preparación del host objetivo 9900X/R9700 (procedimiento, sin mediciones).
- Reproducción autenticada mediante Range y token de un solo job (ADR 0014).
- Resultados declarados: 417 tests backend y 40 tests frontend.

## 2. Limitaciones aceptadas

1. Se conserva el veredicto histórico `stable=False` del soak de dos horas y su
   umbral predeclarado. No se reevalúa a posteriori.
2. No se declara demostrada la ausencia absoluta de fugas de memoria. La evidencia
   disponible descarta una fuga Python lineal en la ventana medida.
3. La validación de ocho horas se traslada a M7.
4. La causa exacta de los cuatro hilos efectivos de CrispASR permanece abierta.
5. Q-14 sigue abierto hasta la revisión humana de las referencias.
6. Q-15 sigue abierto hasta disponer de referencias temporales válidas.
7. M4-B queda pendiente de hardware real; no se declara soporte GPU.
8. Los resultados del 7730U no se extrapolan al Ryzen 9900X ni a la R9700.

## 3. Perfiles

- Se aprueban **Eco, Balanced, Quality Lite, Quality y Benchmark** como perfiles
  seleccionables.
- **No se cambia el comportamiento predeterminado global**: un trabajo concurrente
  para instalaciones desconocidas.
- **Balanced (dos trabajos)** queda como perfil recomendado explícitamente para
  hardware comparable al host de desarrollo; no es el default automático.
- Las mediciones del 7730U no se convierten en requisitos universales.
- `threads=4` sigue siendo una constante de benchmark, no un eje de ajuste
  recomendado.

## 4. Corrección documental obligatoria

La afirmación genérica «2B/Whisper no viables en este host» se corrige:

- **No viables medidos:** 2B en F16/BF16 sin cuantizar (no cabe en 11 GiB) y Whisper
  mediante Transformers en BF16 (guarda de memoria).
- **Sí ejecutados:** 2B Q4_K y Q8_0 con CrispASR, y faster-whisper INT8.

La limitación es de configuración y memoria, no una imposibilidad de la familia 2B ni
de Whisper en general.

## 5. Excepciones y tareas pendientes

| ID | Tarea | Estado | Responsable / hito |
|---|---|---|---|
| Q-14 | Validación humana de 60 referencias naturales + 30 de conversación | Abierto | Propietario; no bloquea M5 |
| Q-15 | Referencias temporales válidas para timestamps | Abierto | M7 / datos |
| M4-B | Validación GPU R9700/ROCm | Bloqueado | Hardware futuro |
| M4-R14 | Causa de los 4 hilos fijos de CrispASR | Abierto, acotado | Investigación futura |
| M4-AC11 | Soak de 8 h | Trasladado a M7 | M7 |
| M4-R07 | `ffmpeg_rss_bytes` no capturado por vida corta | Aceptado como `unavailable` | Revisar si se alarga la ventana |
| D-02 | Corpus técnico espontáneo validado | Abierto | M5/M7 |
| Host | Baseline 9900X/R9700 | Pendiente | Fase B |

Ninguna de estas excepciones invalida el cierre de ingeniería de M4-A; todas están
registradas para que no se presenten como resueltas.

## 6. Integración

- PR de `feat/m4-a-evidence` hacia `main`, con revisión del diff completo.
- Sin force push; se conserva la trazabilidad de los commits.
- Comprobado: sin secretos, rutas privadas, pesos de modelo ni audio en el diff.
- Checks finales antes de integrar: `ruff`, `ruff format --check`, `mypy`, `pytest`,
  `alembic check`, typecheck/test/build web.

Integración completada: **PR #3** (https://github.com/choruzo/Voxmancer/pull/3),
merge `c869e7a68a3eac27f4e261d3b9fb7ebe8bb859d4` en `main`. Registro en
[project_status.md](project_status.md).
