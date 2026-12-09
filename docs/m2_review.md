# M2.13 — Backend hardening and validation

**Fecha:** 2026-12-09
**Base revisada:** `55ef99a`, `e6a9268`, `c9ccf37`
**Commits M2.13:** `03b421c` y `6eb0408` (locales; **no publicados**)
**Estado:** correcciones bloqueantes resueltas, adicionales implementadas o
justificadas; pendiente de revisión final del propietario.

## 1. Entorno de validación

| Componente | Valor |
|---|---|
| CPU | AMD Ryzen 7 7730U, 8C/16T, AVX2 |
| RAM | 11 GiB |
| GPU | Radeon integrada; sin ROCm (no es el host objetivo) |
| SO | Ubuntu, Linux 7.0.0-48-generic |
| Python | 3.11.15 |
| CrispASR | v0.8.57, git `328e046a`, binario CPU x86_64 |
| Modelo | Cohere Transcribe 2.0 Nano GGUF Q8_0, SHA-256 `190d17c4…e9037` |
| SQLite | WAL, esquema Alembic `f679f2e146ce` |

## 2. Hallazgos bloqueantes

### M2-R01 — Unificación del camino de inferencia — ✅

- `/v1/audio/transcriptions` crea el job, lo encola y espera su estado terminal;
  ya no existe `process_now` ni inferencia fuera del scheduler.
- Ambas APIs usan `manager.admission_lock`, la misma cola y los mismos semáforos.
- La espera no mantiene una transacción abierta: se cierra la sesión de creación
  antes de esperar y se abre una sesión corta para leer el resultado.
- Timeout HTTP: 504 `request_timeout` con el `job_id`; el job sigue en la cola.
- Desconexión: el job continúa; el cliente puede consultarlo por `/api/v1/jobs/{id}`.
- Evidencia: `test_openai_requests_share_scheduler`,
  `test_both_apis_share_the_queue`, `test_per_engine_concurrency_cap`.

### M2-R02 — Timeout y liberación efectiva — ✅

- `Transcriber` exige `supports_cancellation` y
  `transcribe_controlled(request, cancel_event, timeout_s)`.
- CrispASR usa `Popen` con grupo de proceso propio; en cancelación/timeout envía
  SIGTERM al grupo, espera 2 s y SIGKILL; siempre hace `wait()`.
- El semáforo del motor se libera **después** de que el hilo de inferencia retorna;
  no se usa `wait_for(to_thread(...))`.
- `EngineCancelledError` y `EngineTimeoutError` distinguen cancelación de timeout.
- Evidencia: `test_timeout_frees_engine_slot`, cancels en queued/preprocessing/running/
  postprocessing, y E2E real: job cancelado, `pgrep crispasr` vacío y un job posterior
  completado (slot liberado).
- Limitación: motores futuros sin contrato de cancelación son rechazados al registrar.

### M2-R03 — Recuperación y secuencia de eventos — ✅

- `JobEvent` tiene `UNIQUE(job_id, seq)` (modelo y migración `f679f2e146ce`).
- La migración renumera duplicados por `id` antes de crear la restricción; no se
  pierden eventos. Test: `test_upgrade_preserves_duplicate_recovery_events`.
- `_recover_interrupted` usa la misma `_transition_cas` que el resto; ya no asigna
  `seq=1`.
- Los trabajos `queued` se recuperan ordenados por `queued_at, created_at, id`.
- Test: `test_event_sequences_are_unique_after_recovery`, `test_restart_marks_running_job_failed`.

### M2-R04 — Atomicidad de transiciones — ✅

- Reclamación con `UPDATE jobs SET status='preprocessing' WHERE id=? AND status='queued'`;
  solo un worker puede obtener `rowcount=1`.
- Cambio de estado + evento en la misma transacción.
- Cancelación con CAS desde el estado actual; no se permite volver a `running` o
  `completed` desde `cancelling`.
- Borrado de job con `DELETE ... WHERE status IN (terminal)` y comprobación de
  `rowcount`.
- Lock de instancia (`data/.scheduler.lock`, `flock`) impide dos schedulers sobre la
  misma base de datos.
- Garantía real: SQLite serializa escritores y el MVP soporta **una instancia** del
  scheduler. Documentado en `docs/architecture.md`/`docs/m2_plan.md`.
- Evidencia: tests de cancelación en las cuatro fases, admisión concurrente,
  recuperación y migración.

### M2-R05 — Retención y privacidad — ✅

- Audio y artefactos de jobs activos están exentos (audio por `audio_id`, artefactos
  por `job_id`).
- Si `unlink` falla, no se borra la referencia; se reintenta en el siguiente barrido.
  Test: `test_retention_keeps_reference_when_unlink_fails`.
- WAV normalizado caduca como máximo al mismo tiempo que el audio original.
- `cleanup_orphans` elimina temporales y WAV de trabajo sin fila de artefacto al
  arrancar.
- Consistencia FS/DB: primero se elimina el fichero y solo después se olvida la
  referencia; si el commit falla, el siguiente barrido reintenta (fichero ausente
  cuenta como éxito).
- `TTL=0` significa expiración inmediata; los negativos son inválidos (ADR 0007).
- No se registra contenido sensible; los logs solo contienen IDs/recuentos.

## 3. Hallazgos adicionales

| ID | Estado | Resolución / evidencia |
|---|---|---|
| M2-R06 | ✅ | Admisión bajo `asyncio.Lock`; `test_admission_is_atomic` (1×202, 4×429). |
| M2-R07 | ✅ | Middleware ASGI rechaza `Content-Length` excesivo antes del multipart; `store_upload` cuenta bytes reales sin cabecera (`test_upload_without_content_length_is_limited_and_cleaned`). |
| M2-R08 | ✅ | `store_upload` y `extract_pcm` limpian parciales en error; el alta limpia el fichero si falla el commit; los jobs cancelados eliminan el WAV de trabajo. |
| M2-R09 | ✅ | Fuera de `test_mode` la app exige `alembic_version`; no hay `create_all` en producción. Test `test_app_requires_migrations_outside_test_mode`. |
| M2-R10 | ✅ | `verify_key`/`hash_key` se ejecutan con `asyncio.to_thread`. Sin test de carga; validado por inspección y por la suite concurrente. |
| M2-R11 | ✅ | El motor fake exige `VOXMANCER_ALLOW_FAKE_ENGINE=true`; test `test_fake_engine_must_be_explicit`. |
| M2-R12 | ✅ | Columnas `engine_version`, `device`, `language_detected`, `word_resolution_ms`, `warnings_json`; migración y test `test_metadata_roundtrip`. |
| M2-R13 | ✅ | `temperature` debe ser finita y exactamente 0; test con `-1`, `nan`, `inf`. |
| M2-R14 | ✅ | TTL 0 = inmediato; negativos inválidos; tests de settings y retención. |
| M2-R15 | ✅ | Recuperación FIFO por `queued_at, created_at, id`. |
| M2-R16 | ✅ | Semáforo por motor con `max_concurrency` de capacidades; test `test_per_engine_concurrency_cap`. |

## 4. Revisión adicional

- **Métricas:** `voxmancer_jobs_total` usa etiquetas reales de motor/modelo; RTF e
  inferencia solo se observan tras una ejecución real. `/metrics` exige `read` cuando
  la auth está activa; `/health` y `/ready` siguen públicos.
- **Permisos de directorios:** `data/`, `audio/`, `work/`, `artifacts/` y `tmp/` se
  crean con modo `0700`.
- **TLS:** no se implementa TLS en el proceso; se documenta que un despliegue en red
  debe ir detrás de un proxy inverso con TLS. La API escucha en loopback por defecto.
- **Múltiples instancias:** no soportado; `flock` en `data/.scheduler.lock` impide el
  arranque accidental de un segundo scheduler sobre la misma base de datos.
- **Idempotencia de subidas:** no implementada en M2.13 (no había contrato aprobado);
  se pospone a M3/M4 con clave de idempotencia y hash. Documentado como limitación.
- **SSE/progreso intermedio:** no implementado; el estado se consulta por polling.

## 5. Pruebas de regresión

| # | Escenario | Cobertura |
|---|---|---|
| 1 | 10 OpenAI concurrentes con max=1 | `test_openai_requests_share_scheduler` (10; el semáforo limita a 1) |
| 2 | APIs combinadas concurrentes | `test_both_apis_share_the_queue` |
| 3 | Saturación de cola | `test_admission_is_atomic` |
| 4 | Cancelación queued/preprocessing/running/postprocessing | 4 tests en `test_lifecycle.py` / `test_jobs.py` |
| 5 | Timeout con motor aún ejecutándose | `test_timeout_frees_engine_slot` |
| 6 | Proceso hijo termina | E2E real + `pgrep -ax crispasr` vacío |
| 7 | Reinicio con jobs activos y eventos | `test_restart_marks_running_job_failed` |
| 8 | Reinicio durante cancelación | `test_restart_during_cancellation` |
| 9 | Sin secuencias duplicadas | `test_event_sequences_are_unique_after_recovery` + migración |
| 10 | Retención durante job activo | `test_retention_does_not_delete_active_artifact` |
| 11 | Fallo de `unlink` | `test_retention_keeps_reference_when_unlink_fails` |
| 12 | Desconexión durante subida | `test_cancelled_upload_is_cleaned` |
| 13 | Subida excesiva sin Content-Length | `test_upload_without_content_length_is_limited_and_cleaned` |
| 14 | Arranque con BD vacía | `test_app_requires_migrations_outside_test_mode` |
| 15 | Migración de BD M2 existente | `test_upgrade_preserves_duplicate_recovery_events` |
| 16 | Auth concurrente sin bloquear loop | `test_auth_concurrent_requests_do_not_deadlock` |
| 17 | Fidelidad de metadatos | `test_metadata_roundtrip` |
| 18 | Cliente real + LiteLLM | E2E manual: `litellm.transcription` → 200 y texto correcto |

Los 18 escenarios tienen cobertura automatizada o evidencia E2E registrada. El
escenario 6 (proceso hijo) se valida en la prueba real con `pgrep`; el 18 con LiteLLM.

## 6. Validación end-to-end con CrispASR real

Servicio: `voxmancer serve` en `127.0.0.1:8100`, auth obligatoria, migración
`f679f2e146ce`, motor `crispasr-cli`, Nano Q8_0, 4 hilos.

| Paso | Resultado |
|---|---|
| `/health` | 200 `{"status":"ok"}` |
| `/ready` | 200, motor `crispasr-cli` v0.8.57 |
| Sin API key | 401 |
| Subida y job | 202, `queued` → `completed` |
| Resultado | texto correcto, 1 segmento, 15 palabras, 10 ms |
| Export SRT | 200, cue `00:00:00,690 --> 00:00:06,090` |
| `/metrics` con key | 200, `voxmancer_jobs_total`, `voxmancer_rtf` |
| OpenAI verbose_json | 200, 15 palabras |
| LiteLLM (`litellm.transcription`) | 200, mismo texto |
| Cancelación en ejecución | 202 → `cancelling` → `cancelled`, sin proceso `crispasr` |
| Cancelación en cola | 202 → `cancelled`; el primer job completó |
| Job posterior tras cancelar | `completed` (slot liberado) |
| Reinicio del servicio | resultado persistido 200 |
| Borrado manual | 204; consulta posterior 404 |

## 7. Migraciones

- `d91037c3549a` — esquema inicial M2.
- `f679f2e146ce` — metadatos de motor, `warnings_json`, deduplicación de eventos y
  `UNIQUE(job_id, seq)`.
- `alembic upgrade head` y `alembic check` limpios.
- Test de migración con eventos duplicados: preserva ambos y renumera 1,2.

## 8. AC-09

AC-09 se considera **evaluado y superado** en M2.13 con estas evidencias:

1. cancelación de job en cola → `cancelled` inmediato;
2. cancelación de job en ejecución → `cancelling` → `cancelled`;
3. proceso hijo `crispasr` inexistente después de la cancelación;
4. un job posterior se ejecuta y completa, demostrando liberación del slot;
5. timeout de motor termina el proceso y libera el slot (`test_timeout_frees_engine_slot`).

Limitación documentada: la cancelación es cooperativa y el proceso se termina con
SIGTERM/SIGKILL; no hay cancelación instantánea dentro de una operación de ggml.

## 9. Criterios de cierre

| Criterio | Estado |
|---|---|
| Bloqueantes resueltos | ✅ R01–R05 |
| Adicionales implementadas | ✅ R06–R16 |
| Suite automatizada | ✅ 90 tests recogidos; 84 pasan + 6 integración omitidos |
| E2E con motor real | ✅ |
| Migraciones verificadas | ✅ |
| AC-09 con evidencias | ✅ |
| OpenAPI versionado | ✅ `docs/openapi.json` |
| Documentación | ✅ ADRs y estado |
| Matriz requisito → implementación → prueba | ✅ este documento |
| Revisión final del diff | 🔄 pendiente del propietario |

**No se publica M2.13 ni se inicia M3 hasta la revisión.**
