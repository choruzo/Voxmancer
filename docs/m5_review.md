# Revisión M5 — M5.10 Live hardening and validation

- **Fecha:** 2026-12-11
- **Rama:** `feat/m5-live-transcription`
- **Base revisada:** `d6bb09f8758a7631230b3097a8a779169344913c`
- **Estado:** correcciones M5-R01…M5-R12 implementadas y verificadas en local;
  **M5 no se declara cerrado** y no se autoriza el merge.
- **Pendiente obligatorio:** M5-AC11, sesiones reales de ≥10 min con CrispASR,
  comparación archivo completo / final-only / partial+final y carga mixta real. Se
  ejecutará al final con audio y voz del propietario, como pidió.

> **Regla de honestidad.** No se ha ejecutado todavía la sesión real de 10 minutos ni
> la matriz Nano/2B. Todo resultado de esta página es de tests, motor falso o del
> replay real de 6 s ya documentado. No se presenta ningún dato como WER, CER ni
> streaming nativo.

## 1. Resumen

| Área | Antes | Después |
|---|---|---|
| Presupuesto | Semáforo por motor | Global + por motor, orden fijo, sin deadlock |
| Cancelación | Estado terminal inmediato | Solicitud ≠ finalización; espera al hilo y limpia después |
| Integridad | `completed` siempre | `completed` / `completed_incomplete` + `integrity` |
| Reloj | Los gaps comprimían la línea temporal | Gaps y pausas avanzan el reloj y quedan registrados |
| Métricas | RTF mezclado | RTF de motor, RTF por audio único, amplificación y latencias separadas |
| Tickets | Sin límite | Límite global/por principal y poda periódica |
| Origin | Solo host | Esquema + host + puerto; forwarded solo desde proxies de confianza |
| Cliente lento | Podía perder un final | Cola crítica, timeout de envío y cierre explícito |
| Frontend | Secuencia solo al enviar | Secuencia por frame capturado y límites de grabación |
| E2E | Solo jobs por archivo | Live con micrófono sintético, pausa, exportación y desconexión |

## 2. Hallazgos y resolución

### M5-R01 — Presupuesto global de inferencia

**Resuelto.** `JobManager.inference_slot(engine_id)` adquiere primero el semáforo
global (`VOXMANCER_MAX_CONCURRENT_INFERENCE`, 0 = `MAX_CONCURRENT_JOBS`) y después el
semáforo por motor. Jobs por archivo y sesiones Live usan exactamente la misma
función; no hay un scheduler paralelo. El orden de adquisición es fijo, así que no
hay deadlock entre motores.

Evidencia:

- `tests/unit/test_live_manager.py`: dos motores, límite global 1 → máximo observado 1.
- Mismo test con global 4 y por motor 1 → máximo por motor 1 y total 2.
- Cancelar un waiter no libera un slot que no tenía; el titular lo libera al salir.
- `test_blocking_cancellation_waits_for_the_thread`: cancelar la corrutina espera al
  hilo y deja `active_processes == 0`.

### M5-R02 — Ciclo de vida y cancelación

**Resuelto.** `disconnect` solicita cancelación (`_cancel_requested`, `_cancel_event`,
`_stop_requested`), despierta las colas y espera. La finalización se ejecuta en una
tarea independiente (`_finalize_inner`) que no se cancela si el endpoint WebSocket es
cancelado; el endpoint encarga la limpieza a `_cleanup_connection` cuando Starlette
cancela la tarea. Los temporales se borran **después** de que el `BlockingRunner`
espera al hilo y libera el slot. Un fallo de `unlink` se registra y no impide el resto
de la limpieza.

Evidencia:

- `test_disconnect_during_inference_waits_for_the_engine`: motor con 5 s de retardo,
  cancelación en <3 s, `CANCELLED`, `active_processes == 0` y sin WAV temporales.
- `tests/api/test_live_ws.py::test_disconnect_cleans_temporaries`: espera a que
  `active_sessions` y `pending_connections` lleguen a 0 y comprueba el directorio.
- `_run_blocking` espera al hilo ante `CancelledError`; ya no se libera un slot con el
  proceso del motor aún vivo.

### M5-R03 — Integridad de resultados

**Resuelto.** Estados terminales: `completed`, `completed_incomplete`, `failed`,
`cancelled`. El evento `completed` incluye `complete`, `result_status` e `integrity`
con segmentos esperados, completados, vacíos, fallidos, ausentes y pendientes, y
contadores de frames. Un fallo de parcial es recuperable; un fallo definitivo emite
`segment_dropped`, elimina el parcial obsoleto y marca la sesión incompleta. Un frame
rechazado o perdido también la marca incompleta. TXT/SRT/JSON exportan la advertencia.

Evidencia:

- `test_failed_final_marks_session_incomplete_and_drops_partial`.
- `test_empty_final_is_not_presented_as_complete`.
- `test_failed_final_is_reported_as_incomplete` (API/WebSocket).
- Reducer frontend: `segment_dropped` borra el parcial y `completed` incompleto pasa a
  estado `incomplete`; exportaciones añaden cabecera/NOTE.

### M5-R04 — Métricas de tiempo real

**Resuelto.** El evento `stats` y el resumen final separan:

| Campo | Definición |
|---|---|
| `engine_rtf` | tiempo de inferencia / audio inferido (incluye parciales) |
| `rtf_unique` | tiempo de inferencia / audio único aceptado |
| `work_amplification` | audio inferido / audio único |
| `work_amplification_vs_speech` | audio inferido / audio de segmentos de voz |
| `reprocessed_audio_s` | audio inferido − audio único |
| `inference_s`, `wall_s` | acumulado y pared de la sesión |
| `segment_lag_s` | reloj de audio − final del último definitivo |
| `queue_latency_s`, `queue_latency_max_s` | espera por el presupuesto compartido |
| `final_latency_s`, `final_latency_max_s` | cierre de segmento a definitivo |

Prometheus mantiene agregados por motor con contadores
(`voxmancer_live_inference_seconds_total`, `voxmancer_live_audio_inferred_seconds_total`,
`voxmancer_live_audio_unique_seconds_total`, `voxmancer_live_audio_lost_seconds_total`).
La gauge `voxmancer_live_rtf_sustained_ratio` se documenta como **última sesión**, no
como agregado. No se usa el audio reprocesado como denominador para afirmar tiempo
real.

### M5-R05 — Secuencia y reloj de audio

**Resuelto.** El reloj avanza con huecos: `Segmenter.advance()` mueve la posición,
cierra el segmento y descarta pre-roll. Un salto de secuencia registra un intervalo
`sequence_gap` con duración y avanza el reloj; un duplicado se rechaza sin moverlo. La
pausa se define así: el cliente sigue capturando y avanzando la secuencia, pero no
envía; el primer frame tras `resume` se interpreta como intervalo `paused` (no
pérdida) y avanza el reloj. Se distinguen `frames_received`, `accepted`, `processed`,
`rejected`, `duplicate` y `lost`.

Evidencia: `test_sequence_gap_advances_the_audio_clock`,
`test_pause_gap_is_recorded_as_paused_not_lost`; `docs/m5_plan.md` §3.4 actualizado.

### M5-R06 — Tickets WebSocket

**Resuelto.** `LiveTicketStore` tiene límite global (`live_max_pending_tickets`) y por
principal (`live_max_tickets_per_principal`); los usados no cuentan como pendientes.
`prune()` se ejecuta al emitir/consumir y cada 2 s desde el manager. Las conexiones
pendientes de `hello` están limitadas (`live_max_pending_connections`). Revocar una
clave no corta sesiones ya abiertas: el ticket es efímero y la sesión no reautentica;
se documenta y se puede cerrar la conexión/timeout.

Evidencia: `tests/unit/test_live_tickets.py` (límites, usados, poda);
`test_live_ws.py` (ticket de un solo uso y scope write).

### M5-R07 — Origin y seguridad

**Resuelto.** `origin_allowed` compara `scheme://host:port` normalizados, rechaza
paths/userinfo y acepta `null` solo si está en la lista. En directo se usa el esquema
WebSocket y `Host`; detrás de proxy solo se confía en `X-Forwarded-Proto/Host` si el
par está en `VOXMANCER_TRUSTED_PROXIES`. No se aceptan cabeceras forwarded de clientes
arbitrarios. La API key sigue fuera de la URL; el ticket viaja en el `hello`. Uvicorn
limita `ws_max_size` y el endpoint rechaza frames mayores que
`live_max_frame_bytes` antes de parsearlos.

Evidencia: `tests/unit/test_live_auth.py` (esquema/puerto, lista, proxy de confianza,
cliente sin Origin); `test_origin_is_validated`.

### M5-R08 — Clientes lentos y cola de eventos

**Resuelto.** Cola normal (1 024) para parciales/estadísticas/avisos y cola crítica
(256) para `final`, `segment_dropped`, `completed` y errores fatales. Si la cola
normal se llena se descartan parciales/estadísticas (política documentada); si la
crítica se llena o un `send_json` supera `live_send_timeout_s`, la sesión se cierra con
`client_slow`. No se pierden finales ni el terminal en silencio.

Evidencia: `test_terminal_events_are_not_dropped_by_a_full_normal_queue`;
`test_sender_aborts_when_a_send_times_out`.

### M5-R09 — Grabación local

**Resuelto.** Límites explícitos de 600 s y 64 MiB; al alcanzarlos la grabación se
detiene y avisa, conservando lo capturado hasta el límite. Sigue desactivada por
defecto. Los buffers y object URLs se liberan al iniciar una sesión nueva, al
desactivar la grabación, al completar, al cancelar y al abandonar la vista.

### M5-R10 — Secuencia del cliente

**Resuelto.** La secuencia se incrementa por **cada frame capturado**, antes de decidir
si se envía. La UI muestra `framesSent/framesCaptured` y cuenta los descartes por
backpressure local. La grabación local guarda audio capturado (incluido el que no se
envió por pausa/backpressure) y lo explica en la vista.

### M5-R11 — Captura real

**Parcial.** La captura de micrófono, selección de dispositivo, fin de pista y
liberación están cubiertos por E2E con un micrófono sintético y por el código de
`PcmCapture`. El audio de pestaña/pantalla sigue etiquetado **experimental** y no se
declara soporte universal de audio del sistema. La prueba con micrófono físico y voz
del propietario es parte de M5-AC11 (pendiente).

### M5-R12 — Pruebas E2E

**Resuelto en lo automatizable.** `web/e2e/live.spec.ts` usa un `AudioContext` sintético
(tono de 4 s + silencio) sin depender del micrófono del host y cubre: inicio, captura,
parcial, pausa, reanudación, definitivo, cierre ordenado, exportación TXT, grabación
local y desconexión con liberación de sesión. El backpressure del servidor se cubre
con tests unitarios de cola crítica y timeout de envío; provocarlo de forma fiable en
un navegador real requeriría un proxy que bloquee el socket y se deja como prueba
manual. El recorrido con CrispASR real queda para M5-AC11.

## 3. Matriz de criterios de aceptación

| Criterio | Estado | Evidencia |
|---|---|---|
| Presupuesto global compartido | ✅ | tests de presupuesto |
| Límite por motor conservado | ✅ | tests de presupuesto |
| Cancelación espera al motor | ✅ | test de desconexión |
| Sin tareas huérfanas en el caso normal | ✅ | drain + tests |
| Integridad completa/incompleta | ✅ | tests de sesión y API |
| Parcial obsoleto eliminado | ✅ | `segment_dropped` + reducer |
| Reloj con gaps/pausas | ✅ | tests de segmenter/sesión |
| Métricas separadas | ✅ | `stats`/`completed` + docs |
| Tickets y conexiones acotados | ✅ | tests de tickets |
| Origin completo y proxies | ✅ | tests de auth |
| Cliente lento sin pérdida silenciosa | ✅ | cola crítica + send timeout |
| Grabación acotada y liberada | ✅ | código + E2E |
| E2E Live | ✅ | Playwright (2 tests) |
| Sesión real ≥10 min CrispASR | ⏳ | pendiente M5-AC11 |
| Comparación archivo/Live real | ⏳ | pendiente M5-AC11 |
| Carga mixta real y fallos inyectados | ⏳ | pendiente M5-AC11 |
| Matriz Nano/2B L1–L5 | ⏳ | experimental, no bloqueante |
| Motor persistente `--server` | ⏳ | no adoptado; experimento no bloqueante |

## 4. Sesiones reales y comparación

Ya documentado en `docs/benchmarks/m5.md`:

- Replay real de 6 s con CrispASR Nano Q4_K a 1×: final 1,34 s, primer parcial 2,90 s,
  RTF 0,293. El objetivo de primer parcial < 2 s **no** se cumple y se mantiene.
- Texto Live idéntico al archivo completo en ese clip.
- Final-only: 1,09 s de latencia y mismo texto.

**Pendiente y no inventado:** sesión real de ≥10 min, WER/CER contra referencias
humanas (si existen), duplicaciones/omisiones, timestamps, frames perdidos, segmentos
fallidos, RTF de motor y por audio único, amplificación, latencias de parciales
sucesivos y definitivos, retraso acumulado, RAM/CPU y recursos residuales. Se usará el
mismo audio y configuración comparables y se registrarán percentiles con `n`.

## 5. Carga mixta y fallos

Cubierto en tests: presupuesto compartido, cancelación durante inferencia, cola llena,
timeout de envío, fallo de motor y fallo de almacenamiento (rama de error). **No** se
ha ejecutado todavía la carga mixta con CrispASR real (Live + job por archivo,
desconexión durante inferencia real, saturación controlada, recuperación y liberación
de procesos/temporales). Forma parte de M5-AC11 y no se declara completado.

## 6. Motor persistente experimental

No se adopta CrispASR `--server` en M5. No se ha medido arranque en caliente, RSS en
reposo, latencia de parciales/definitivos, cancelación por terminación controlada,
recuperación ante timeout ni coste de reinicialización. Se mantiene como experimento
posterior y **no bloquea** el cierre de M5 si el CLI cumple los criterios. Cualquier
adaptador persistente deberá preservar cancelación, timeout, concurrencia,
observabilidad y liberación de recursos de M2 (ADR 0015/0018).

## 7. Nano + 2B

No se ha ejecutado la matriz L1–L5. Sigue siendo experimental y no bloqueante. No se
añade arquitectura de doble modelo sin mediciones que la justifiquen.

## 8. Limitaciones y resultados negativos

- La sesión de 10 min existente usa el motor falso; valida protocolo, buffers,
  contadores y cierre, **no** calidad ni duplicación lingüística.
- El primer parcial real (2,90 s) no cumple el objetivo experimental < 2 s.
- El audio de pestaña/pantalla no es universal; depende del navegador y del sistema.
- La revocación de una API key no termina una sesión Live ya abierta.
- Un motor que ignore `cancel_event` y su timeout podría retrasar la liberación; se
  registra como error y no se finge limpieza.
- El backpressure de navegador real no está automatizado; sí el del servidor.
- No hay WER/CER propios de M5 ni referencias humanas nuevas.

## 9. Tareas trasladadas

| Tarea | Destino |
|---|---|
| Sesión real ≥10 min y comparación completa/Live | M5-AC11, con voz del propietario |
| Carga mixta real y fallos inyectados con CrispASR | M5-AC11 |
| Matriz Nano/2B L1–L5 | M5.6, experimental |
| CrispASR `--server` | M4.5/M7, experimental |
| Soak de 8 h y RSS sostenido | M7 |
| Q-14/Q-15 | Validación humana pendiente |
| M4-B GPU | Bloqueado por hardware R9700 |

## 10. Runbook de M5-AC11 (voz del propietario)

1. Servidor con CrispASR real, sin motor falso:

   ```bash
   VOXMANCER_ENGINE=crispasr-cli \
   VOXMANCER_CRISPASR_BIN="$VOXMANCER_CRISPASR_BIN" \
   VOXMANCER_CRISPASR_MODEL="$VOXMANCER_CRISPASR_MODEL" \
   VOXMANCER_HOST=127.0.0.1 VOXMANCER_PORT=8080 \
   .venv/bin/voxmancer serve
   ```

2. Abrir `http://127.0.0.1:8080/live`, elegir micrófono, Nano Q4_K, `es`,
   parciales activados, **sin pausar** durante la muestra.
3. Hablar al menos 10 minutos con voz continua, pausas naturales, silencios, ruido y
   terminología técnica. Activar grabación local solo si se quiere conservar el WAV.
4. Al detener, comprobar que el estado no sea `Completado con pérdidas`; exportar JSON
   (integridad + métricas) y TXT. Guardar el WAV local si se grabó.
5. Transcribir el mismo WAV como archivo completo con la misma configuración y
   comparar texto, duplicaciones, omisiones y timestamps. Si no hay referencia humana,
   el archivo completo es **solo consistencia**, no ground truth.
6. Repetir con final-only (`partials=false`) para comparar latencia y texto.
7. Registrar percentiles con su `n`, RTF de motor, RTF por audio único,
   amplificación, latencia de primer parcial y de parciales sucesivos, latencia de
   definitivos, retraso acumulado, frames perdidos, segmentos fallidos, RAM/CPU y
   recursos residuales. Nada se publica como WER/CER sin referencia válida.

La sesión se ejecutará al final, con el propietario, y sus resultados se añadirán a
`docs/benchmarks/m5.md` y a `docs/project_status.md` antes de pedir el merge.

## 11. Decisión

Se solicita al propietario revisar estas correcciones y autorizar M5-AC11 con su voz.
No se mergea a `main` ni se declara M5 cerrado hasta completar esa validación.
