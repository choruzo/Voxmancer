# M2.13 — Backend hardening and validation

**Fecha:** 2026-12-10
**Base revisada:** `55ef99a`, `e6a9268`, `c9ccf37`
**Commits M2.13:** `03b421c`, `6eb0408` (publicados) y `255c4a1`.
**Commits M2.13b (R17–R22):** locales, pendientes del push autorizado.
**Estado:** bloqueantes R01–R05 y adicionales R06–R22 resueltos; M2 cerrado a
falta del push.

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
| M2-R07 | ✅ | R17: middleware ASGI cuenta bytes reales y corta cuerpos fragmentados sin `Content-Length`; `store_upload` mantiene el límite del fichero separado del overhead multipart. |
| M2-R08 | ✅ | `store_upload` y `extract_pcm` limpian parciales en error; el alta limpia el fichero si falla el commit; los jobs cancelados eliminan el WAV de trabajo. |
| M2-R09 | ✅ | R18: fuera de `test_mode` la app compara la revisión con los heads de Alembic y rechaza esquemas antiguos o desconocidos. |
| M2-R10 | ✅ | R20: `verify_key`/`hash_key` se ejecutan con `asyncio.to_thread` bajo un semáforo configurable; `test_argon2_verifications_are_bounded`. |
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
| Suite automatizada | ✅ 109 tests recogidos; 103 pasan + 6 integración omitidos por defecto; los 109 pasan con los artefactos reales configurados |
| E2E con motor real | ✅ |
| Migraciones verificadas | ✅ |
| AC-09 con evidencias | ✅ |
| OpenAPI versionado | ✅ `docs/openapi.json` |
| Documentación | ✅ ADRs y estado |
| Matriz requisito → implementación → prueba | ✅ este documento |
| Revisión final del diff | ✅ segunda revisión estática aceptada; R17–R22 resueltos |
| Push de M2 | ✅ autorizado por el propietario tras R17–R22 |

**M2 queda cerrado. El push se realiza tras actualizar este documento.**

## 10. Segunda revisión — hallazgos R17–R22

La segunda revisión aceptó la arquitectura de M2.13 y pidió seis correcciones
residuales antes del cierre y del push.

### M2-R17 — Límite efectivo del cuerpo HTTP — ✅

- `BodyLimitMiddleware` cuenta los bytes reales de `receive`, no solo
  `Content-Length`; un cuerpo fragmentado sin cabecera se corta al superar
  `max_upload_bytes + max_multipart_overhead_bytes`.
- El límite del fichero lo sigue aplicando `store_upload` sobre el tamaño real
  del contenido, de modo que el framing multipart no consume el presupuesto del
  audio.
- FastAPI convierte un fallo del parser en 400; el middleware sustituye esa
  respuesta por un 413 `payload_too_large` cuando el corte fue por límite.
- Evidencia: `test_declared_length_over_body_budget_is_rejected_early`,
  `test_chunked_body_without_content_length_is_cut_off`,
  `test_multipart_overhead_does_not_count_against_the_file_limit`,
  `test_upload_without_content_length_is_limited_and_cleaned`.
- Limpieza: los directorios `tmp/` y `audio/` quedan vacíos tras el rechazo; los
  ficheros espooleados por Starlette se cierran al fallar el parser.

### M2-R18 — Validación de la revisión Alembic — ✅

- `require_schema` compara `alembic_version.version_num` con los heads reales de
  `migrations/` (`ScriptDirectory.get_heads()`), no solo con la existencia de la
  tabla.
- Un esquema ausente, antiguo o con una revisión desconocida se rechaza con un
  error que muestra la revisión actual y la esperada y la acción (`alembic upgrade
  head`). La aplicación nunca modifica el esquema automáticamente.
- Evidencia: `test_startup_accepts_the_expected_head`,
  `test_startup_rejects_an_outdated_schema`,
  `test_startup_rejects_an_unknown_revision`,
  `test_app_requires_migrations_outside_test_mode`.

### M2-R19 — Apagado y procesos activos — ✅

- El scheduler ejecuta extracción e inferencia en hilos registrados
  (`_run_blocking`); cancelar una tarea asyncio no detiene el hilo, así que
  `stop()` espera a que los hilos terminen antes de devolver.
- Los workers inactivos se despiertan con un centinela; los activos reciben el
  token de cancelación. Un job activo termina como `failed` con
  `error_code=worker_restart`.
- La extracción FFmpeg pasa a `Popen` con grupo de proceso propio y atiende
  `cancel_event`; cancelar durante el preprocesamiento termina ffmpeg y elimina el
  WAV parcial.
- El lock de instancia solo se libera cuando `manager.active_processes == 0`. Si
  un hilo siguiera vivo, se registra el error y el lock queda retenido hasta que
  el proceso muera (el sistema lo libera al salir).
- Limitación: SIGKILL/reinicio abrupto no ejecuta el apagado ordenado; el
  siguiente arranque marca los jobs activos como `worker_restart` y limpia
  huérfanos. La cancelación dentro de una operación de ggml no es instantánea.
- Evidencia: `test_shutdown_with_active_job_fails_it_and_leaves_no_thread`,
  `test_run_controlled_cancels_the_whole_process_group`,
  `test_run_controlled_enforces_the_deadline`,
  `test_run_controlled_honours_an_already_set_cancel`.

### M2-R20 — Concurrencia de autenticación — ✅

- `auth_max_concurrent_ops` (4 por defecto) limita las verificaciones y los
  hashes Argon2 con un `asyncio.Semaphore` compartido; siguen ejecutándose en
  `asyncio.to_thread`, fuera del event loop.
- No hay caché de verificaciones: cada petición consulta la clave y respeta la
  revocación inmediata.
- Evidencia: `test_argon2_verifications_are_bounded` (6 peticiones concurrentes,
  máximo observado 1 con límite 1) y
  `test_auth_concurrent_requests_do_not_deadlock`.

### M2-R21 — Ciclo de vida de eventos terminales — ✅

- `_terminal_events` ya no es un `defaultdict` sin límite: cada espera registra
  un contador, cierra la carrera leyendo el estado persistido, y elimina la
  entrada en `finally` (éxito, timeout o desconexión).
- Un timeout devuelve 504 si el job no es terminal, en lugar de un 409 engañoso;
  el job continúa y puede consultarse.
- Evidencia: `test_terminal_events_do_not_grow`,
  `test_terminal_events_are_cleaned_after_a_timeout`.

### M2-R22 — Archivos de audio huérfanos — ✅

- `cleanup_orphans` se ejecuta en el arranque, antes de que el servidor acepte
  peticiones, y elimina temporales, WAV de trabajo sin artefacto y `.bin` de
  audio sin `AudioAsset` válido.
- Un fichero asociado a un job válido no se toca; un `unlink` fallido se registra
  y se reintenta en el siguiente arranque o barrido.
- `sweep` reintenta huérfanos con una ventana de gracia (`>= 60 s`) para no
  confundir una subida en curso con un huérfano.
- Evidencia: `test_startup_removes_orphan_audio_and_temp`,
  `test_cleanup_keeps_referenced_audio`,
  `test_cleanup_removes_audio_with_an_empty_reference`,
  `test_cleanup_retries_a_failed_orphan_unlink`,
  `test_sweep_removes_old_orphan_audio`.

### Pruebas de integración reales

Los seis tests marcados `integration` se ejecutaron con:

- CrispASR v0.8.57 (`/tmp/opencode/voxmancer-m1/bin/crispasr-linux-x86_64/crispasr`).
- Nano Q8_0 (`/tmp/opencode/voxmancer-m1/models/cohere-transcribe-2-nano-q8_0.gguf`).
- Audio español de FLEURS (`es_419-1664__row_000265.wav`).

Resultado: **10 tests de integración, 10 superados** (3 de CrispASR, 3 de
CLI/formatos y 4 de migraciones). Sin esos artefactos, los 6 que dependen de
CrispASR se omiten y quedan documentados como tales.

### Cierre

- `ruff check` y `ruff format --check`: limpios.
- `mypy --strict`: limpio (35 ficheros).
- `pytest`: 109 recogidos; 103 pasan + 6 integración omitidos por defecto; 109/109
  con artefactos reales.
- `alembic check`: sin operaciones nuevas.
- OpenAPI regenerado tras los cambios de contrato.
