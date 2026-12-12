# Deuda experimental

**Fecha:** 2026-12-09. Tareas que no bloquean M2 pero sí cualquier afirmación que
dependa de ellas. Se revisan al cerrar cada hito.

Regla: no se extrapolan resultados de Nano a 2B ni de CPU a GPU. Una tarea de esta
lista no se considera resuelta sin su criterio de aceptación y su evidencia.

## Resumen

| ID | Tarea | Hito de resolución | Bloquea |
|---|---|---|---|
| D-01 | Ampliar clips y calcular IC bootstrap | M4 | Conclusiones de calidad estables |
| D-02 | Set técnico en español (Q-14) | M4 | Afirmaciones sobre jerga IT |
| D-03 | Evaluar Cohere Transcribe 2.0 (2B) | M4 / Fase B | Afirmaciones sobre 2B |
| D-04 | ROCm, Vulkan e Intel Arc | Fase B / M4 | Afirmaciones sobre GPU |
| D-05 | Medición de energía | M4 | Afirmaciones de eficiencia energética |
| D-06 | Validación sostenida de Voxmancer Live | M5 (cerrada con excepción) | Afirmaciones de integridad live |
| D-07 | Arquitectura de doble modelo (Nano + 2B) | M7 | Afirmaciones sobre doble modelo |
| D-08 | Utilización del presupuesto global con varios motores | M7 | Afirmaciones de eficiencia del scheduler |
| D-09 | Calidad de diarización | M6 | Afirmaciones sobre hablantes |
| D-10 | Evaluación de resúmenes y actas | M6 | Afirmaciones sobre calidad del LLM |
| D-11 | Solapamiento y deduplicación de cortes live | M6 | Afirmaciones sobre continuidad del texto |

## D-01 — Muestra de evaluación e intervalos de confianza

**Estado:** parcialmente resuelta. M1 usó 5 clips FLEURS es y la media no era estable.
M4-A ha generado un subconjunto reproducible de **40 clips FLEURS `es_419`** con
manifiesto, hashes y referencias de la fuente:
[docs/benchmarks/m4/dataset_README.md](benchmarks/m4/dataset_README.md). El bootstrap y
la comparación pareada se ejecutan con `tools/bench/m4.py`; hasta que existan resultados,
la tarea sigue abierta.

**Criterio de aceptación:**

- ≥ 30 clips de español, con mezcla de duración y hablantes.
- Bootstrap de 1 000 remuestreos, IC 95 % reportado por sistema.
- Comparaciones A/B pareadas por clip.
- Comando reproducible y JSONL con fingerprint.
- Informe con IC, no solo medias.

**Progreso (2026-12-10):** muestra de 40 clips generada y verificada; audio fuera de
Git. Pendiente: ejecutar el benchmark con bootstrap y publicar IC.

**Progreso (2026-12-10):** 40 clips FLEURS, 1 000 remuestreos y comparación pareada
Q8_0 vs Q4_K ejecutados; IC en `docs/benchmarks/m4.md` §M4-E02. La muestra general
D-01 queda cubierta; el dominio técnico sigue en D-02.

**Hito:** M4, antes del informe comparativo.

## D-02 — Conjunto técnico en español (Q-14)

**Estado:** parcial. Hay un complemento **sintético** (30 clips eSpeak NG,
`term_recall` 81–82 %, comandos Linux 55–58 %) y un conjunto **natural** de 60 clips
reales (CC0, Common Voice 17.0 `es` test, 384,02 s), documentado en
[docs/benchmarks/m4/natural_tech_README.md](benchmarks/m4/natural_tech_README.md).
El conjunto natural es **lectura de frases cortas (4–14 s)**, no conversación
espontánea IT, y sus 60 referencias están `pending_human_validation`. Se añadió un
conjunto separado de **conversación técnica real** (30 extractos de 12 s, Bricolabs
Podcast #07, CC BY-SA 4.0) y un procedimiento de revisión
(`tools/datasets/review_natural_tech.py`), pero sus referencias son **borradores de
ASR**. Por tanto D-02 sigue **abierta**: falta la revisión humana de ambos conjuntos
y, si se exige, ampliar a diálogos de 20–60 s con licencia compatible.

**Criterio de aceptación:**

- 30–60 clips de 20–60 s con terminología IT, fuente con licencia compatible.
- Transcripción humana revisada por una segunda persona; diff conservado.
- Glosario de 50–100 términos y métrica `term_recall`.
- Audio no público referenciado por hash; nada de datos personales.
- Informe de WER y term_recall por subgrupo.

**Hito:** M4. Puede empezar la recolección en M2/M3 sin bloquear.

## D-03 — Cohere Transcribe 2.0 (2B)

**Estado:** parcial. El 2B se midió en CPU con CrispASR Q4_K y Q8_0 sobre los mismos
clips que Nano (FLEURS 40 + técnico sintético 30); F16 no es viable en 11 GiB y queda
registrado como tal. Faltan GPU (M4-B) y la validación humana del set natural.

**Criterio de aceptación:**

- Mismo protocolo y clips que Nano (D-01). ✅
- WER/CER, RTF/RTFx, RSS/VRAM y timestamps. ✅ en CPU (VRAM no disponible)
- Comparación explícita Nano vs 2B, sin extrapolar. ✅
- En CPU y, cuando exista hardware, en GPU. 🔄 CPU hecho; GPU bloqueada

**Hito:** M4 / Fase B.

## D-04 — ROCm, Vulkan e Intel Arc

**Estado:** abierta. La R9700 es hardware futuro (ADR 0006).

**Criterio de aceptación:**

- Versiones exactas de driver/ROCm/Vulkan/oneAPI y del motor.
- Paridad de texto/tiempos con CPU en ≥ 3 clips.
- RTF/RTFx, VRAM y estabilidad en una ejecución de 10 min.
- Documentar fallos y bloqueos estructurales, no ocultarlos.
- Intel Arc solo exploratorio, sin soporte obligatorio.

**Hito:** Fase B (cuando exista hardware) / M4.

## D-05 — Energía

**Estado:** abierta. `turbostat` existe; no se instrumentó en M1.

**Criterio de aceptación:**

- Muestreo de `PkgWatt` (CPU) y potencia GPU (`rocm-smi`/`xpu-smi`) a ≥ 1 Hz.
- Julios por minuto de audio y por job; metodología documentada.
- Si una fuente no está disponible, `null` con motivo (nunca 0).

**Hito:** M4. No bloqueante.

## D-06 — Validación sostenida de Voxmancer Live

**Estado:** cerrada con excepción aceptada por el propietario (2026-12-11). La
sesión real de micrófono fue completa para el audio enviado (60/60, pausa
intencionada de 336,2 s) y el replay continuo de 10 min con Nano Q4_K se ejecutó,
pero tuvo 8 segmentos vacíos de 99 y es `completed_incomplete`. La excepción es
explícita (M5-AC11) y no se oculta: el sistema emite `segment_dropped`/`integrity`.
Siguen sin medirse WER/CER humano, RAM/CPU por sesión y la matriz Nano/2B (D-07).

**Criterio de aceptación:**

- Replay a velocidad real con habla continua, pausas, ruido, términos técnicos,
  interrupciones, desconexión, saturación, cancelación y jobs concurrentes.
- Sin duplicaciones artificiales ni pérdidas silenciosas; buffers acotados y
  liberación de recursos.
- Latencias de primer parcial y final medidas y reportadas, incluidas las que no
  cumplan los objetivos.
- WER/CER y diferencias de texto frente al archivo completo, separando segmentación
  de cuantización.
- Sesión real de ≥ 10 min con el motor real en el host actual.

**Hito:** M5. No bloquea la implementación, sí el cierre de M5.

## D-07 — Arquitectura de doble modelo (Nano + 2B)

**Estado:** abierta. Matriz L1–L5 definida en `docs/m5_plan.md` §9; no ejecutada.

**Criterio de aceptación:**

- Comparar Nano Q4_K/Q8_0 y 2B Q4_K como parciales y/o definitivos.
- Medir latencia al primer parcial, latencia al final, WER/CER, `term_recall`,
  estabilidad del parcial, RAM, CPU, throughput e impacto en jobs por archivo.
- No asumir que dos modelos mejoran el resultado; reportar también los casos peores.

**Hito:** M5.6 / M7. Experimental y no bloqueante para el cierre de M5.

## D-08 — Utilización del presupuesto global con varios motores

**Estado:** abierta. El orden global→motor de `inference_slot` garantiza el límite
global y evita deadlocks, pero puede retener un slot global mientras se espera a un
motor concreto. Con varios motores y límites por motor mayores que el global, otro
motor libre podría quedar ocioso.

**Criterio de aceptación:**

- Medir utilización y latencia con ≥ 2 motores y límites global/por motor distintos.
- Comparar el orden actual con per-engine→global o reservas por motor, sin romper el
  límite global ni la cancelación.
- Demostrar que cualquier cambio no introduce deadlock, starvation ni liberación
  anticipada de slots.
- No rediseñar solo por intuición: reportar el impacto medido.

**Hito:** M7. No bloquea M5; el comportamiento actual es correcto, solo posiblemente
subóptimo.

## D-09 — Calidad de diarización

**Estado:** abierta. El adaptador `sherpa-onnx` es opcional. M6.7 midió DER/JER en
conversaciones sintéticas hechas con voz natural CC0 (1–5 voces, sin solapamiento):
con número exacto el DER fue 0–10 % y la detección automática subdetectó hablantes
en 3+ voces. No hay aún reuniones reales consentidas ni habla solapada, así que
cualquier afirmación sobre «quién habla» en conversación espontánea sigue
bloqueada.

**Criterio de aceptación:**

- Conjunto sintético con solapamiento, pausas y ruido, con referencia conocida.
- Conjunto real consentido (reuniones propias) con etiquetas humanas.
- DER, confusión de hablantes y tasa de turnos sin hablante; caso peor incluido.
- Backend, versión y modelos registrados; nada de nombres ni embeddings biométricos.
- Herramienta: `tools/bench/m6_diarization_eval.py` (ver `docs/benchmarks/m6.md`).
- Si la calidad no es suficiente, se declara y se mantiene como experimental.

**Hito:** M6. No bloquea el contrato ni el pipeline; sí cualquier afirmación de
calidad.

## D-10 — Evaluación de resúmenes y actas

**Estado:** abierta. M6.7 validó el pipeline con Qwen3-1.7B y llama.cpp: esquema,
citas, Map/Reduce, detección de inyección y eliminación de fechas/responsables no
verificados funcionan; la cobertura de decisiones fue 1/4 en la reunión corta y 0
decisiones útiles en la larga. No hay revisión humana de reuniones propias.

**Criterio de aceptación:**

- Referencias humanas de reuniones propias consentidas (decisiones, tareas,
  responsables y fechas).
- Métricas de §9 de `m6_plan.md`: fidelidad, cobertura, responsables, fechas,
  omisiones, afirmaciones no sustentadas y trazabilidad.
- Resultados automáticos y revisión humana separados; ningún LLM como juez único.
- Herramienta: `tools/bench/m6_summary_eval.py` (ver `docs/benchmarks/m6.md`).
- Informe con el caso peor y con los fallos observados, no solo medias.

**Hito:** M6. No bloquea la implementación; sí cualquier afirmación de calidad.

## D-11 — Solapamiento y deduplicación de cortes live

**Estado:** abierta. El segmentador de M5 cierra a 25 s sin solapamiento; puede
partir una palabra. M6 evalúa 100–200 ms de solapamiento con deduplicación antes de
persistir o diarizar.

**Criterio de aceptación:**

- Medir la frecuencia de palabras partidas en el replay de 10 min.
- Comparar sin solapamiento y con solapamiento + dedup, sin duplicar texto.
- Demostrar que no se pierde audio ni se duplican timestamps.

**Hito:** M6. Experimental; no bloquea el cierre de M5 ni la persistencia opt-in.

## D-12 — Cancelación efectiva de diarización

**Estado:** resuelta en M6.8 (pendiente de revisión del propietario). El backend
`sherpa-onnx` se ejecuta en un proceso hijo controlado por Voxmancer: PID
registrado, timeout, `SIGTERM` al grupo y escalado a `SIGKILL`, espera efectiva a
la salida antes de liberar el presupuesto y directorio temporal propio. Un
resultado solo se lee si el hijo terminó con éxito y el JSON pasó la validación;
un proceso cancelado no deja resultado parcial.

**Evidencia:**
`tests/unit/test_diarization_process.py` cubre éxito, cancelación, timeout,
resultado parcial, caída, JSON inválido, recuperación posterior y la espera del
manager. La prueba de integración ejecuta sherpa-onnx real: un análisis correcto
y un timeout que elimina el proceso hijo; en ambos casos no quedan PIDs activos
ni directorios temporales.

**Comportamiento declarado:** la cancelación es terminación del proceso, no una
interrupción cooperativa del algoritmo. El coste de arranque del hijo se paga en
cada trabajo; no se declara streaming ni cancelación instantánea.

**Hito:** M6/M7.

## D-13 — Falsos positivos de la heurística de inyección

**Estado:** abierta. M6.7 descarta afirmaciones cuya única cita es una instrucción
dirigida al modelo. Es una heurística conservadora; faltan medidas de falsos
positivos/negativos con transcripciones reales.

**Criterio de aceptación:**

- Corpus con instrucciones legítimas (manuales, prompts citados) y maliciosas.
- Precisión/recall de la detección y revisión humana de los descartes.
- Mantener la revisión humana como requisito; no presentar la heurística como
  garantía.

**Hito:** M6/M7. Experimental.

## Revisión

- Al cerrar M2 se revisa si alguna tarea se ha adelantado o ha cambiado de prioridad.
- Un resultado de M1 no se reutiliza para M4 si cambia el motor, la cuantización o el
  host; se repite.
