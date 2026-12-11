# Revisión M5 — M5.10 Live hardening and validation

- **Fecha:** 2026-12-11
- **Rama:** `feat/m5-live-transcription`
- **Base revisada:** `65b7f5d3c019e74cab1b68fc57aa5e0bb5cd536d`; correcciones R13–R16 posteriores
- **Estado:** correcciones M5-R01…M5-R16 implementadas; M5-AC11 ejecutado con voz
  real, replay continuo de 10 min, comparación de modos, carga mixta, desconexión
  durante inferencia real y comparación Silero/energía. Final-only es la modalidad
  predeterminada. **M5 se cierra con la excepción de integridad documentada**; el PR
  se integra solo después de los checks finales.
- **Resultado de M5-AC11:** la sesión de micrófono fue completa para el audio enviado;
  el replay continuo de 10 min tuvo 8 segmentos vacíos y es `completed_incomplete`.
  No hay WER/CER por falta de referencia humana; el archivo completo es solo
  consistencia.

> **Regla de honestidad.** La sesión real de 10 minutos, la comparación de modos, la
> carga mixta y la comparación Silero/energía ya se ejecutaron; la matriz Nano/2B
> sigue sin ejecutar. No se presenta ningún dato como WER, CER ni streaming nativo.
> El replay continuo de energía tuvo pérdidas explícitas (8 segmentos vacíos) y se
> reporta tal cual; M5-AC11 no se reclasifica.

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
Los consumidos se guardan en un `OrderedDict` acotado
(`live_max_consumed_tickets`, 256 por defecto): el total de entradas está acotado y
los ciclos repetidos de emisión/consumo no crecen sin límite. Un token reciente
reutilizado devuelve `ticket_used`; uno desalojado sigue rechazándose como
`ticket_invalid`. `prune()` se ejecuta al emitir/consumir y cada 2 s desde el manager.
Las conexiones pendientes de `hello` están limitadas (`live_max_pending_connections`).
Revocar una clave no corta sesiones ya abiertas: el ticket es efímero y la sesión no
reautentica; se documenta y se puede cerrar la conexión/timeout.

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

**Resuelto para micrófono; parcial para audio de pantalla.** El propietario realizó una
sesión real desde Chrome con el micrófono reSpeaker XVF3800: 600 s de WAV local, 2 720
frames aceptados, 60 segmentos completados, 0 pérdidas y `integrity=complete`. La
pausa intencionada se registró como 336,2 s `paused`, no como pérdida. El audio de
pestaña/pantalla sigue etiquetado **experimental** y no se declara soporte universal
del sistema.

### M5-R12 — Pruebas E2E

**Resuelto en lo automatizable.** `web/e2e/live.spec.ts` usa un `AudioContext` sintético
(tono de 4 s + silencio) sin depender del micrófono del host y cubre: inicio, captura,
parcial, pausa, reanudación, definitivo, cierre ordenado, exportación TXT, grabación
local y desconexión con liberación de sesión. El backpressure del servidor se cubre
con tests unitarios de cola crítica y timeout de envío; provocarlo de forma fiable en
un navegador real requeriría un proxy que bloquee el socket y se deja como prueba
manual. Además se hizo un recorrido real manual con Chrome + micrófono y un replay
real de 10 min; la E2E automatizada con CrispASR real no se añade porque depende de
dispositivo y modelo locales.

### M5-R13 — Almacén de tickets

**Resuelto.** Los tickets pendientes se eliminan al consumirse; se conserva un
`OrderedDict` acotado de digests consumidos (`live_max_consumed_tickets`, 256). El
total de entradas está acotado y no crece con ciclos repetidos. La reutilización
reciente devuelve `ticket_used`; la de un digest desalojado devuelve
`ticket_invalid`, que sigue rechazando el uso. Prueba:
`test_repeated_issue_and_consume_keeps_the_store_bounded` (500 ciclos, cota 8).

### M5-R14 — Segmentos vacíos

**Investigado y documentado, sin reclasificar.** Los 8 segmentos vacíos del replay
continuo se revisaron con `tools/bench/review_live_empties.py`:
`docs/benchmarks/m5/empty-segments-review.md`. La evidencia objetiva (RMS, pico,
cobertura de palabras del archivo completo, fracción de voz de Silero) apunta a
ruido/voz de fondo, no a silencio; el ID 43 tiene energía y pico altos. Ninguno se
etiqueta como silencio automáticamente y la etiqueta humana queda pendiente. El
resultado sigue siendo `completed_incomplete`.

### M5-R15 — Presupuesto compartido

**Documentado, sin rediseño.** Adquirir el semáforo global antes del de motor puede
retener un slot global mientras se espera a un motor ocupado, dejando otro motor
ocioso. No se ha demostrado un defecto funcional: el límite global se respeta y no
hay deadlock. Se registra como deuda D-08 en `docs/experimental_debt.md` y ADR 0018;
cualquier cambio requiere medición multimotor.

### M5-R16 — Latencia interactiva

**Resuelto.** Se separan `first_partial_from_session_s` (incluye silencio inicial),
`first_partial_from_voice_s` (desde la primera voz), `inference_start_delay_s`
(cierre → inicio de motor, incluye cola), `inference_local_delay_s` (slot adquirido →
inicio de motor), `queue_latency_s` y `final_latency_s` (cierre → definitivo). El
silencio inicial no se atribuye al motor. Se añadieron
`voxmancer_live_voice_first_partial_seconds` y
`voxmancer_live_inference_start_delay_seconds`; el `stats`/`completed` y la UI
muestran la separación.

## 2.1. Modalidad predeterminada

Se adopta **Final-only** como modalidad predeterminada (`live_partials_default=false`,
`LiveConfig.partials=false`). En el replay de 10 min:

| Métrica | Final-only | Partial+final |
|---|---:|---:|
| Inferencia | 84,8 s | 276,9 s |
| RTF único | 0,141 | 0,462 |
| p95 del definitivo | 1,43 s | 2,45 s |
| Texto final | idéntico | idéntico |

Partial+final sigue disponible y se activa por sesión. Los resultados son del host y
audio evaluados; no se extrapolan.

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
| Tickets y conexiones acotados | ✅ | tests de tickets; total pendientes+consumidos acotado |
| Revisión de segmentos vacíos | ✅ | `empty-segments-review.md`; etiqueta humana pendiente |
| Latencia interactiva separada | ✅ | `stats`/`completed` + métricas nuevas |
| Final-only por defecto | ✅ | settings/protocolo/UI; partials opt-in |
| Silero opcional y comparado | ✅ (no adoptado) | 10 min; menos vacíos pero peor consistencia y más CPU/RSS |
| Origin completo y proxies | ✅ | tests de auth |
| Cliente lento sin pérdida silenciosa | ✅ | cola crítica + send timeout |
| Grabación acotada y liberada | ✅ | código + E2E |
| E2E Live | ✅ | Playwright (2 tests) |
| Sesión real ≥10 min CrispASR | ✅ | micrófono 600 s + replay continuo 600 s; replay `completed_incomplete` por 8 vacíos |
| Comparación archivo/Live real | ✅ | 6 s idéntico; 10 min 16,1 % global / 9,4 % presentación; sin ground truth |
| Carga mixta real y desconexión | ✅ | job de 61,4 s durante Live; cierre 0,15 s tras `stop`, sin procesos/temporales |
| Matriz Nano/2B L1–L5 | ⏳ | experimental, no bloqueante |
| Motor persistente `--server` | ⏳ | no adoptado; experimento no bloqueante |

## 4. Sesiones reales y comparación

Ya documentado en `docs/benchmarks/m5.md`:

- Replay real de 6 s con CrispASR Nano Q4_K a 1×: final 1,34 s, primer parcial 2,90 s,
  RTF 0,293. El objetivo de primer parcial < 2 s **no** se cumple y se mantiene.
- Texto Live idéntico al archivo completo en ese clip.
- Final-only: 1,09 s de latencia y mismo texto.

**Ejecutado el 2026-12-11 con Nano Q4_K, español:**

- Micrófono real con pausa intencionada: 600 s de WAV, 272 s enviados, 336,2 s
  pausados, 60/60 segmentos, `complete`, RTF único 0,833, amplificación 3,09×.
- Replay continuo de 10 min: 6 000 frames, 91 finales, 209 parciales, 8 vacíos,
  0 rechazos/perdidos, p95 final 2,45 s, primer parcial 6,82 s, RTF único 0,462,
  amplificación 1,61×, cola máxima 1,40 s.
- Final-only: mismo texto exacto, p95 final 1,43 s, RTF único 0,141, sin parciales.
- Archivo completo: 768 tokens frente a 796 del Live; edición normalizada 16,1 %
  global y 9,4 % en la presentación; inicio 48/48. Sin referencia humana no se
  declara WER/CER.
- Carga mixta: un job por archivo de 61,4 s terminó durante el replay; cola máxima
  0,807 s.
- Desconexión durante una inferencia final real de 20 s: 0,15 s tras `stop`; sin
  sesión activa, temporales ni proceso `crispasr`.

**Medido después:** RSS de API y motor, CPU del host, VAD offline y comparación
Silero/energía (§7.1). **No medido:** WER/CER con referencia humana, matriz Nano/2B y
audio de pestaña/pantalla. Los percentiles se reportan con su `n`; no se inventan.

## 5. Carga mixta y fallos

**Ejecutado con CrispASR real:**

- Un job por archivo de 61,4 s se ejecutó durante el replay final-only; terminó
  correctamente y el Live siguió activo. La latencia de cola máxima del Live fue
  0,807 s (el presupuesto global serializó ambos caminos).
- Un segundo job de 6,0 s también terminó durante el replay partial+final.
- La desconexión durante una inferencia final real de 20 s dejó `active_sessions=0`,
  sin temporales y sin proceso `crispasr` residual 2 s después.

Cubierto en tests: presupuesto compartido, cancelación, cola llena, timeout de envío,
fallo de motor y rama de error de almacenamiento. **No ejecutado:** inyección real de
fallo de almacenamiento, saturación sostenida con recuperación y reinicio del servicio
durante una sesión. Se mantiene como deuda de validación, no como resultado.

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

## 7.1. Silero V5 frente al VAD de energía (10 min)

Misma muestra de 600 s, Nano Q4_K, final-only. Silero V5 ONNX se ejecutó con el extra
opcional `voxmancer[silero]`; el VAD de energía sigue siendo el predeterminado.

| Métrica | Energía | Silero |
|---|---:|---:|
| Segmentos / finales / vacíos | 99 / 91 / 8 | 70 / 67 / 3 |
| Voz detectada offline | 302,48 s | 298,44 s |
| Cobertura de palabras (referencia) | 0,9942 | 0,9990 |
| Falsos positivos candidatos | 84,41 s | 79,32 s |
| CPU del VAD | 0,966 s (RTF 0,00161) | 2,922 s (RTF 0,00487) |
| Inferencia live | 85,1 s | 74,7 s |
| RTF único | 0,142 | 0,125 |
| Final mediana / p95 / máx | 0,99 / 1,43 / 1,62 s | 1,17 / 2,08 / 3,71 s |
| Tokens del texto | 796 | 1.058 |
| Edición normalizada vs archivo completo | 16,1 % | 47,5 % |
| API RSS máximo | 98,9 MB | 147,9 MB |
| Motor RSS máximo / medio | 607,2 / 311,5 MB | 582,5 / 330,8 MB |
| CPU host media / máx | 0,08 / 0,36 | 0,19 / 0,95 |

Silero genera menos segmentos y vacíos, pero su texto es más largo, con inserciones y
repeticiones en conversación cruzada; dos de sus tres vacíos (31 y 32) solapan voz del
archivo completo y tienen 62–63 % de frames de voz para Silero, así que son candidatos
a voz omitida, no a ruido. **No se adopta Silero como predeterminado** ni se elige por
reducir vacíos. Queda disponible como adaptador opcional. El archivo completo no es
ground truth y no hay referencia humana; no se declara WER/CER.

## 8. Limitaciones y resultados negativos

- El replay continuo de 10 min es `completed_incomplete`: 8 segmentos vacíos de 99.
  La sesión de micrófono fue completa para el audio enviado, pero incluyó una pausa
  intencionada de 336,2 s y solo 272 s de audio enviado.
- El primer parcial real (2,90 s en 6 s; 6,82 s en 10 min) no cumple el objetivo
  experimental < 2 s.
- La grabación local está limitada a 600 s; en la sesión de micrófono el WAV perdió
  los últimos ~5 s respecto al cierre Live, que llegó a 10:05.
- La conversación cruzada y las voces lejanas producen falsos positivos de VAD y
  segmentos vacíos; no se ha ajustado el umbral a este caso.
- El texto Live de energía y el archivo completo difieren un 16,1 % global y un 9,4 %
  en la presentación; sin referencia humana no se puede atribuir a error real.
- Silero reduce vacíos (8→3) pero empeora la consistencia (16,1 %→47,5 %) y sube CPU
  media (0,08→0,19) y RSS de API; no se adopta.
- El audio de pestaña/pantalla no es universal; depende del navegador y del sistema.
- La revocación de una API key no termina una sesión Live ya abierta.
- Un motor que ignore `cancel_event` y su timeout podría retrasar la liberación; se
  registra como error y no se finge limpieza.
- El backpressure de navegador real no está automatizado; sí el del servidor.
- No hay WER/CER propios de M5 ni referencias humanas nuevas.

## 9. Tareas trasladadas

| Tarea | Destino |
|---|---|
| WER/CER con referencia humana válida | M5.6/M7, si existe referencia |
| RAM/CPU por sesión y recursos residuales sostenidos | M7 |
| Fallo real de almacenamiento/saturación con recuperación | M5.11/M7 |
| Audio de pestaña/pantalla en más navegadores | M5.11 |
| Matriz Nano/2B L1–L5 | M5.6, experimental |
| CrispASR `--server` | M4.5/M7, experimental |
| Soak de 8 h y RSS sostenido | M7 |
| Q-14/Q-15 | Validación humana pendiente |
| M4-B GPU | Bloqueado por hardware R9700 |

## 10. Runbook de M5-AC11 (ejecutado)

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

La sesión ya se ejecutó con el propietario: micrófono real con pausa intencionada y
replay continuo de 10 min con el WAV resultante. Los resultados están en
`docs/benchmarks/m5.md` §6.3–§6.6 y en `docs/project_status.md`.

## 11. Decisión

La revisión final acepta el cierre de ingeniería de M5 con la **excepción explícita**
de M5-AC11: la sesión de micrófono fue completa para el audio enviado, pero el replay
continuo de energía es `completed_incomplete` por 8 segmentos vacíos. El sistema los
comunica con `segment_dropped`/`integrity`, no los oculta. Se mantienen como
limitaciones la ausencia de WER/CER humano, la matriz Nano/2B, el motor persistente y
el audio de sistema experimental. No se hace force push. El PR se abre tras los
checks finales y se integra si las regresiones están verdes.

Integración completada: **PR #4**
(https://github.com/choruzo/Voxmancer/pull/4), merge
`9925dc9c0a23c3590389229850b87ecdb22e44e2` en `main`, sin force push.
