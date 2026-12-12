# ADR 0023 — Lotes y prioridades en el scheduler

- **Estado:** Propuesto (pendiente de aprobación del propietario)
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m6_plan.md` §5, FR-34, ADR 0018, R-37,
  `docs/architecture.md` §14

## Contexto

El scheduler de M2 es FIFO con `asyncio.Queue`; `jobs.priority` existe en la base de
datos pero no se usa. M6 necesita procesar lotes (varios jobs de una misma carga) y
permitir que un trabajo interactivo o urgente adelante a un lote de mantenimiento,
sin romper las garantías de M2: claim at-most-once, cancelación, límite global y
observabilidad.

Alternativas:

1. **Mantener FIFO** y añadir solo el concepto de lote: mínimo cambio, pero la
   prioridad seguiría siendo decorativa y FR-34 quedaría a medias.
2. **Cola de prioridad en memoria** reconstruida al arrancar desde SQLite: cambio
   contenido y suficiente para un proceso único (garantizado por el lock de
   instancia).
3. **Scheduler basado en polling de la base de datos**: más simple de razonar entre
   reinicios, pero introduce latencia y carga de escritura/lectura continua.
4. **Prioridad estricta con preempción**: descartada; matar un motor a mitad de un
   job no es seguro ni aporta valor en CPU.

## Decisión

1. La cola de jobs pasa a **prioridad + FIFO**. Mayor `priority` primero; dentro de
   la misma prioridad, `queued_at` y luego `id`/secuencia de llegada. La
   implementación es una cola propia en memoria (heap + condición), reconstruida al
   arrancar desde los jobs `queued`, con la misma semántica de `task_done` y parada.
2. `priority` es un entero acotado `-10..10` (0 por defecto). Se valida en la API y
   en la base de datos; no hay prioridad infinita ni clases ocultas.
3. **Sin preempción.** Un job en ejecución termina o se cancela explícitamente. Un
   job de prioridad alta espera a que se libere un slot, igual que hoy.
4. Un **lote** (`batches`) agrupa jobs ya creados y les asigna nombre, prioridad y
   estado agregado. No cambia el contrato del job: `batch_id` es una referencia
   opcional y la prioridad efectiva se copia al job en el momento de crear el lote.
5. `POST /api/v1/batches` exige que todos los jobs estén activos (`queued`,
   `preprocessing`, `running` o `postprocessing`), sin lote y sin cancelación en
   curso; si alguno no cumple, la operación es atómica y devuelve
   `batch_invalid_job`. Los jobs ya en ejecución se agrupan y cuentan, pero la
   prioridad solo reordena los que siguen en cola. Límite de jobs por lote
   configurable (`BATCH_MAX_JOBS`, 500 por defecto).
6. Cancelar un lote cancela solo sus jobs no terminales; los terminados y sus
   resultados se conservan.
7. El estado del lote se deriva de sus jobs (`queued` mientras haya pendientes,
   `running` si alguno corre, `completed`/`failed`/`cancelled` cuando todos
   terminan), con contadores persistidos para no recorrer la tabla en cada lectura.
8. Las sesiones Live **no** entran en esta cola: conservan su camino interactivo y
   su presupuesto de ADR 0018. La prioridad de un job Live persistido se aplica solo
   a reprocesos derivados.

## Consecuencias

### Positivas

- FR-34 se cumple de verdad y los lotes tienen semántica clara.
- La prioridad es explícita, acotada y visible; no hay starvation silenciosa.
- El cambio es local al scheduler; el contrato de jobs no cambia.
- La recuperación tras reinicio mantiene el orden por prioridad y fecha.

### Negativas

- Una cola en memoria añade código y tests que antes no existían.
- Con un solo worker una prioridad alta no adelanta a un job ya en ejecución.
- El estado agregado del lote requiere mantener contadores coherentes ante
  cancelaciones y fallos.

### Neutras

- El límite global y por motor de M2 se mantiene sin cambios.
- Las métricas nuevas se añaden sin alterar las existentes.

## Verificación

- Test de orden: prioridad 10 antes que 0, y FIFO dentro de la misma prioridad.
- Test de reinicio: la cola reconstruida respeta prioridad y `queued_at`.
- Test de cancelación de lote: solo afecta a jobs no terminales.
- Test de atomicidad: un lote con un job no válido no crea nada.
- Test de límite y de validación de prioridad.
- Medición de espera por prioridad para detectar inversión o starvation.
