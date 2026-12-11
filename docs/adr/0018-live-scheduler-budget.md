# ADR 0018 — Presupuesto de ejecución compartido para live y jobs por archivo

- **Estado:** Aceptado
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m5_plan.md` §5, §8; ADR 0004 (motores fuera de proceso),
  ADR 0013 (perfiles), ADR 0015 (motor persistente), `docs/m2_review.md`

## Contexto

M2 estableció un scheduler con una garantía central: el número de procesos de motor
en vuelo está acotado por un semáforo por motor, y una cancelación no libera el slot
hasta que el proceso hijo termina. M5 añade llamadas cortas y repetidas desde sesiones
interactivas. Si live tuviera su propio semáforo, el límite real de procesos se
duplicaría y se rompería el presupuesto de memoria que M4 midió (cada proceso CrispASR
carga su propia copia de los pesos).

A la vez, una sesión live no puede crear colas ilimitadas: si el motor no sigue el
ritmo del audio, el sistema debe decirlo y aplicar backpressure, no acumular audio
privado ni descartarlo en silencio.

## Decisión

1. **Un único semáforo por motor** (`JobManager.engine_slot(engine_id)`) protege tanto
   los jobs por archivo como los segmentos live. El límite es el ya configurado
   (`VOXMANCER_MAX_CONCURRENT_JOBS` y `crispasr_max_concurrency`); live no lo amplía.
2. **Una llamada live = una llamada al motor** con el mismo contrato de cancelación,
   timeout, proceso hijo y observabilidad que un job.
3. **Colas acotadas en todos los niveles**: audio (30 s por defecto), segmentos (4) y
   eventos (1 024). Un frame rechazado genera `warning` y se cuenta; nunca se descarta
   audio en silencio.
4. **Backpressure explícito.** Si la cola de audio se llena, el servidor rechaza
   frames nuevos con `buffer_overflow` y lo comunica en `stats`. Si la situación
   persiste, la sesión termina con `overloaded` en lugar de fingir que transcribe.
5. **Sin prioridad estricta ni preempción en v1.** Un job largo puede retrasar un
   segmento live; se mide `live_queue_latency_seconds` y se avisa con
   `inference_backlog`. La prioridad interactiva, las cuotas por sesión y la
   prevención de starvation se evalúan en M5.6/M7 con evidencia.
6. **Cierre ordenado.** `stop` drena audio, cierra el segmento, espera la inferencia y
   emite `completed`; una desconexión marca cancelación, espera al proceso y limpia
   temporales. No se libera el slot antes de que el proceso haya terminado.
7. **No se adopta el servidor persistente de CrispASR** en M5 por latencia. Se puede
   investigar de nuevo (ADR 0015) solo si conserva o sustituye con garantías
   equivalentes cancelación, timeout, concurrencia, observabilidad, recuperación y
   liberación de recursos.

## Consecuencias

### Positivas

- El presupuesto de memoria medido en M4 sigue siendo válido.
- No hay un camino de inferencia que evite los controles de M2.
- La sobrecarga es visible y medible, no silenciosa.
- La cancelación y el timeout tienen la misma semántica en ambos modos.

### Negativas

- La latencia live depende de los jobs por archivo; un job largo puede bloquear un
  segmento.
- El usuario puede recibir `overloaded` en hardware insuficiente.
- Sin prioridad, la experiencia interactiva es peor bajo carga mixta.

### Neutras

- Una arquitectura persistente futura tendría que reproducir este contrato, no
  evitarlo.

## Alternativas consideradas

| Alternativa | Motivo de rechazo |
|---|---|
| Semáforo separado para live | Duplica el número de procesos y el RSS; rompe el presupuesto de M4. |
| Cola ilimitada de segmentos | Retiene audio privado y oculta la sobrecarga. |
| Descartar frames viejos en silencio | Pierde audio sin avisar; viola el criterio de M5. |
| Prioridad estricta con preempción | No hay mecanismo de preempción en el CLI; matar un job en curso rompe su contrato. |
| Servidor persistente sin cancelación | ADR 0015: no conserva las garantías de M2. |

## Verificación

- Test de integración: un job largo ocupa el slot y un segmento live espera; la
  latencia de cola se registra y no se supera el número de procesos.
- Test de límites: buffer lleno → `buffer_overflow`, contadores y `stats` coherentes;
  saturación persistente → `overloaded`.
- Test de cancelación: desconectar durante una inferencia mata el proceso, libera el
  slot y no deja temporales.
- Replay con un job por archivo concurrente.

## Referencias

- `docs/m5_plan.md` §5 y §8.
- ADR 0013, ADR 0015, `docs/m2_review.md`.
