# ADR 0026 — Políticas de hardening de M6.7

**Estado:** Proposed
**Fecha:** 2026-12-12
**Relacionado:** ADR 0020–0025, M6-R01…R22, `docs/m6_review.md`

## Contexto

La revisión del propietario sobre `feat/m6-advanced-features` aceptó la
arquitectura de M6 pero exigió endurecer admisión, cancelación, retención,
privacidad del transporte, grounding y evaluación. Varias decisiones no estaban
cubiertas por los ADR 0020–0025.

## Decisiones

1. **Admisión y deduplicación.** La admisión de análisis es atómica dentro del
   único proceso que posee el `InstanceLock`. Se apoya en un `asyncio.Lock` y en
   un índice único parcial de SQLite (`uq_analysis_active`). El límite de
   pendientes es `analysis_max_pending`; el de activos,
   `analysis_max_active` (0 = suma de concurrencias por tipo).
2. **Fairness.** La cola de análisis aplica aging acotado: +1 prioridad efectiva
   cada `analysis_aging_interval_s`, máximo `analysis_aging_max_bonus`. No se
   añaden cuotas por usuario ni por lote.
3. **Pools separados.** Diarización y LLM tienen cola, workers y concurrencia
   independientes. Un backlog de LLM no bloquea diarización y viceversa.
4. **Artefactos.** Se escriben en temporal, se verifica SHA-256, se hace
   `fsync`, se reemplazan con `os.replace` y se confirman en una transacción.
   Un artefacto sin fila es huérfano y se limpia; un resultado fallido o
   cancelado nunca se expone como éxito.
5. **Retención.** TTL=0 significa expiración inmediata. Al expirar una
   transcripción se eliminan sus análisis, artefactos, instrucciones
   personalizadas y entradas de índice; un análisis activo protege su fuente.
6. **Privacidad LLM.** `trust_env=False`; el proxy solo se usa si se configura
   explícitamente; las redirecciones se rechazan; el modo remoto exige
   `VOXMANCER_LLM_ALLOW_REMOTE`. No se afirma privacidad extremo a extremo
   cuando un proxy o LiteLLM puede reenviar.
7. **Grounding.** Las citas se validan contra el bloque de Map y contra los
   `segment_ids` realmente aportados en Reduce. Una cita válida no se presenta
   como prueba semántica. Responsables y fechas no verificados se eliminan con
   aviso. Las afirmaciones cuya única cita es una instrucción dirigida al modelo
   se descartan mediante una heurística conservadora.
8. **Diarización.** Se usa un buffer NumPy; `num_speakers` es exacto,
   `max_speakers` no se mapea a `num_clusters` (se avisa) y el backend sintético
   solo se habilita en desarrollo/pruebas. La cancelación de un `process`
   bloqueante no se declara efectiva.
9. **Live.** El job persistido tiene id determinista por `session_id` y una
   columna única; reintentos y finalizaciones concurrentes son idempotentes.
10. **Evaluación.** El mapeo de hablantes usa asignación húngara; DER y JER se
    documentan con collar, solapamiento y región de evaluación explícitos.

## Consecuencias

- Se añaden columnas e índices mediante `c4d8f1a2b3e5`.
- El operador puede limitar la cola y ajustar el aging sin reiniciar la
  arquitectura.
- La heurística de inyección puede producir falsos positivos; se documenta y se
  mantiene la revisión humana.
- La cancelación de diarización sigue siendo una deuda (D-12).
- La calidad de actas con modelos pequeños no se declara aceptable (D-10).

## Alternativas descartadas

- Cola ilimitada: viola M6-R01.
- Mapear `max_speakers` a `num_clusters`: semántica distinta, produce resultados
  engañosos.
- Confiar en `HTTP_PROXY` del entorno: fuga silenciosa de transcripciones.
- Usar otro LLM como juez único: prohibido por el propietario.
- Declarar cancelación efectiva solo por cancelar la corrutina: falso para un
  backend bloqueante.
