# ADR 0022 — Ciclo de vida propio para trabajos derivados

- **Estado:** Propuesto (pendiente de aprobación del propietario)
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m6_plan.md` §2 y §4.4, ADR 0020, ADR 0021,
  ADR 0018 (presupuesto live), `docs/architecture.md` §14

## Contexto

Diarización y análisis LLM son operaciones largas sobre un job ya transcrito. Si
reutilizaran el ciclo de vida y el semáforo de los jobs ASR:

- una espera de 60 s al LLM retendría un slot de motor y bloquearía transcripciones;
- la cancelación de un resumen podría matar una transcripción ajena;
- la retención y la UI de jobs mezclarían estados de naturaleza distinta;
- reintentar un resumen sobrescribiría el resultado ASR.

Alternativas:

1. **Dentro del mismo `Job`** con un estado `analyzing`: simple, pero contamina la
   máquina de estados, el contrato de resultados y el presupuesto.
2. **Tabla y manager propios** (`analysis_jobs` + `AnalysisManager`): más código,
   pero separa garantías y permite presupuestos distintos.
3. **Servicio externo**: descartado por privacidad y porque introduce un servicio
   obligatorio.

## Decisión

1. Se crea `analysis_jobs` con `kind` (`diarization` | `llm`), `profile`, `status`
   (`queued`/`running`/`succeeded`/`failed`/`cancelled`), `priority`,
   `progress`, `cancel_requested`, `config_json`, `result_json` (nullable),
   `error_code`, `error_message` y timestamps. FK a `jobs.id` con `ON DELETE
   CASCADE`.
2. Cada derivado referencia **un** job de origen. Varios derivados del mismo job
   conviven (por ejemplo, diarización + resumen) y cada uno tiene su resultado.
3. `AnalysisManager` tiene su cola, un semáforo por tipo
   (`ANALYSIS_CONCURRENCY`, `LLM_CONCURRENCY`) y **no** comparte el semáforo de
   motores ASR. La CPU de diarización puede competir con el ASR a nivel de sistema
   operativo; se mitiga con concurrencia 1 por defecto y métricas de latencia, no
   reservando slots de motor.
4. Cancelación cooperativa: marcar la fila, cancelar la tarea HTTP o señalar el
   token del hilo de diarización; el estado terminal solo se escribe cuando el
   trabajo dejó de usar recursos. Un resultado parcial nunca se persiste como
   `succeeded`.
5. Timeout propio (`ANALYSIS_TIMEOUT_S`) con código estable. Los reintentos se
   limitan a errores transitorios de transporte/5xx y se documentan.
6. Los derivados se excluyen del agregado de jobs, del RTF de ASR y de las métricas
   `voxmancer_jobs_*`; tienen su propia familia de métricas. Así las cifras de M2–M5
   siguen siendo comparables.
7. La UI muestra los derivados como sección del job, no como jobs independientes.
8. El resultado grande puede vivir como artefacto; `result_json` guarda el
   resultado estructurado pequeño y su procedencia.

## Consecuencias

### Positivas

- Un LLM lento no bloquea transcripciones ni sesiones live.
- Cancelación y timeout aislados; el job ASR permanece intacto.
- Presupuestos y métricas separados y explicables.
- El modelo de datos deja claro qué es original y qué es derivado.

### Negativas

- Más tablas, endpoints y estados que mantener.
- Dos schedulers en el proceso; el lock de instancia sigue siendo único.
- La contención de CPU entre diarización y ASR debe medirse, no ignorarse.

### Neutras

- Los derivados usan la retención de artefactos; el texto original conserva la suya.
- No se añade dependencia nueva: tabla y manager en el proceso actual.

## Verificación

- Test de que un LLM falso lento no retrasa un job ASR concurrente.
- Test de cancelación de un derivado sin tocar el job de origen.
- Test de cascada al borrar el job.
- Test de que las métricas de jobs ASR no cambian cuando hay derivados.
- Test de reinicio: los derivados `running` quedan `failed`/`queued` de forma
  consistente y no se duplican resultados.
