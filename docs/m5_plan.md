# Plan de M5 — Voxmancer Live (transcripción incremental segmentada)

- **Estado:** implementado (2026-12-11); validación sostenida y revisión del
  propietario en curso.
- **Hito:** M5, tras el cierre de M4-A y la integración del PR #3.
- **Rama:** `feat/m5-live-transcription`.
- **Relacionado:** `docs/architecture.md`, `docs/observability.md`,
  `docs/benchmark_protocol.md`, `docs/m4_closure.md`, ADR 0004 (motores fuera de
  proceso), ADR 0015 (CLI persistente), ADR 0016 (protocolo live), ADR 0017 (VAD),
  ADR 0018 (presupuesto de ejecución), ADR 0019 (integridad, reloj y seguridad).

> **Regla de honestidad.** Cohere Transcribe 2.0 **no tiene streaming nativo**. M5
> implementa **transcripción incremental segmentada**: VAD sobre audio continuo,
> segmentos cerrados y llamadas al modelo por segmento; los resultados parciales son
> redecode de una ventana y son reemplazables. No se anuncia ni se etiqueta como
> streaming del modelo, ni se inventan latencias o WER. Los objetivos de latencia son
> objetivos experimentales hasta que exista evidencia medida.

## 1. Objetivo y alcance

Permitir dictado y transcripción en directo desde el navegador con:

1. captura de micrófono (y audio de pestaña/pantalla cuando el navegador lo permita);
2. VAD y segmentación con buffers acotados;
3. protocolo WebSocket versionado con autenticación efímera;
4. resultados **final-only** (modalidad predeterminada) y **partial + final** (opcional);
5. integración con el scheduler y el presupuesto de ejecución existente;
6. UI Live con nivel, VAD, estado, provisionales, definitivos, timestamps y exportación;
7. un cliente Linux nativo con PipeWire/PulseAudio solo si el navegador no cubre los
   escenarios reales (Q-27);
8. observabilidad y un reproductor de audio reproducible para validar sin operador.

### 1.1. No objetivos

- No se afirma streaming nativo del modelo.
- No se cambia el motor por defecto ni se adopta el servidor persistente sin
  garantías equivalentes.
- No se inicia M6 ni se publica M5 sin revisión.
- No se guarda audio ni transcripción en el servidor por defecto; la grabación
  opcional es local al navegador y se descarga solo por acción del usuario.
- No se modifican drivers, kernel, frecuencias ni servicios del host.
- No se usan claves API de larga duración en URLs.
- No se declaran latencias p95 como resultados hasta medirlas con el protocolo.

## 2. Arquitectura

```
Navegador
  getUserMedia / getDisplayMedia
    -> AudioContext + AudioWorklet (captura)
    -> resampler a 16 kHz mono
    -> frames PCM s16le (20–200 ms) + cabecera de secuencia
    -> WebSocket /api/v1/live  (texto JSON + binario)
                                      |
API FastAPI                           v
  POST /api/v1/live/tickets  -> ticket efímero de un solo uso
  WebSocket /api/v1/live     -> LiveSessionManager
                                      |
                         LiveSession (una por conexión)
                           - estado y límites
                           - cola de audio acotada
                           - VAD + segmentador
                           - cola de segmentos acotada
                           - inferencia (hilo) con cancelación
                           - parciales opcionales (redecode)
                           - eventos JSON al cliente
                                      |
                         JobManager.engine_slot(engine)
                                      |
                         CrispASR CLI (proceso por llamada)
```

- Una sesión live y un job por archivo comparten el **mismo semáforo de motor**, de
  modo que el presupuesto de M2 sigue siendo global. No hay un camino de inferencia
  que lo evite.
- La inferencia se ejecuta en un hilo con `cancel_event` y timeout, igual que los
  jobs. Cerrar la sesión marca el token y espera a que el proceso hijo termine.
- No se persiste la sesión en SQLite. El resultado final se entrega al cliente y vive
  en su memoria; la UI permite copiar/exportar. Esto evita retención implícita de
  conversaciones privadas.

## 3. Protocolo WebSocket v1

### 3.1. Transporte y autenticación

- Endpoint: `GET /api/v1/live` con upgrade a WebSocket.
- La conexión se acepta y el **primer mensaje de texto** debe ser `hello` en un plazo
  de `VOXMANCER_LIVE_HELLO_TIMEOUT_S` (5 s). Si no llega, se cierra con `4408`.
- El `ticket` se obtiene antes por REST:

  ```http
  POST /api/v1/live/tickets
  Authorization: Bearer <clave con scope write>
  ```

  Respuesta: `{ "ticket": "...", "expires_at": "...", "protocol_version": 1 }`.
- El ticket es aleatorio (32 bytes), **de un solo uso**, ligado al principal, con TTL
  corto (30 s por defecto). Se guarda su SHA-256, nunca el token en claro.
- **La clave API no viaja en la URL ni en el WebSocket.** El ticket viaja en el cuerpo
  del primer mensaje y se redacta en logs. Esto evita el patrón `?token=` en logs de
  proxy.
- Se valida `Origin`: lista explícita en `VOXMANCER_LIVE_ALLOWED_ORIGINS`; si está
  vacía, se permite el mismo origen y las conexiones sin `Origin` (clientes locales).
  Un origen distinto se rechaza con `4403`.
- TLS: la aplicación no termina TLS. En red se exige `wss://` mediante proxy inverso;
  el runbook lo documenta. Sin TLS, el ticket y el audio viajan en claro.

### 3.2. Mensajes del cliente

`hello` (texto):

```json
{
  "type": "hello",
  "protocol": "voxmancer.live",
  "version": 1,
  "ticket": "...",
  "config": {
    "engine": "crispasr-cli",
    "model": "cohere-transcribe-2.0-nano",
    "language": "es",
    "partials": false,
    "frame_ms": 100
  }
}
```

- `sample_rate` es fijo **16 000 Hz**, `channels` **1**, `format` **s16le**. Cualquier
  otro valor se rechaza con `unsupported_config`.
- `frame_ms` admite 20–200 ms en múltiplos de 20.
- `engine`/`model`/`language` se validan contra las capacidades declaradas; no se
  infieren del nombre.

Audio binario: cabecera de 8 bytes little-endian + PCM.

```
uint32 sequence      // 0, 1, 2, ... por sesión
uint32 flags         // bit 0: discontinuidad; resto reservado (0)
int16  samples[]     // mono, 16 kHz, little-endian
```

- Cada frame contiene un número entero de tramas VAD de 20 ms (320 muestras).
- `sequence` debe incrementarse en 1. Un salto produce `warning: sequence_gap` y
  cierra el segmento actual para no empalmar audio discontinuo. Un duplicado o
  retroceso produce `warning: sequence_duplicate` y se rechaza.
- `flags & 1` fuerza el cierre del segmento actual antes de procesar el frame.

Control (texto): `{"type":"pause"}`, `{"type":"resume"}`, `{"type":"stop"}`,
`{"type":"ping","id":123}`.

### 3.3. Mensajes del servidor

| Tipo | Contenido |
|---|---|
| `ready` | `session_id`, versión, configuración efectiva, límites, parámetros VAD |
| `state` | `state` (`active`/`paused`/`stopping`), `vad` (`speech`/`silence`), `audio_clock_s` |
| `partial` | `segment_id`, `revision`, `text`, `start_s`, `end_s`, `segments` (timestamps globales) |
| `final` | `segment_id`, `revision`, `text`, `start_s`, `end_s`, `segments`; inmutable salvo edición explícita |
| `warning` | `code`, `message`, `details`; no fatal |
| `error` | `code`, `message`, `fatal` |
| `stats` | frames, audio recibido/procesado, buffer, cola, RTF sostenido, parciales |
| `pong` | eco de `id` |
| `segment_dropped` | `segment_id`, `reason`; un definitivo no existirá y el parcial se retira |
| `completed` | texto, segmentos, duración, `complete`, `result_status`, `integrity` y métricas de sesión |

- `partial` es **reemplazable**: misma `segment_id`, `revision` creciente. El cliente
  sustituye el texto de ese segmento, no lo concatena.
- `final` es **inmutable** para esa `segment_id` y descarta cualquier parcial anterior.
- Los timestamps son relativos al **reloj global de la sesión** (muestras recibidas /
  16 000), no al inicio del segmento.
- Los eventos de error usan códigos estables: `protocol_version`, `bad_message`,
  `ticket_invalid`, `ticket_expired`, `ticket_used`, `ticket_limit`,
  `origin_denied`, `session_limit`, `connection_limit`, `unsupported_config`,
  `frame_too_large`, `sequence_gap`, `sequence_duplicate`, `buffer_overflow`,
  `inference_backlog`, `engine_error`, `engine_timeout`, `storage_error`,
  `empty_segment`, `session_timeout`, `session_state`, `client_slow`,
  `internal_error`. Los segmentos definitivos perdidos se comunican además con
  `segment_dropped`.

### 3.4. Reloj, secuencia y reconexión

- El reloj de audio avanza con el audio aceptado **y** con los huecos explícitos. Un
  hueco de secuencia cierra el segmento, avanza el reloj por los frames perdidos y
  registra un intervalo `sequence_gap`; los timestamps posteriores no se comprimen y el
  cliente recibe el aviso con la duración perdida.
- En pausa el cliente sigue capturando y avanzando la secuencia, pero no envía. El
  primer frame tras `resume` se interpreta como intervalo `paused`, no como pérdida;
  también avanza el reloj. Los intervalos desconocidos viajan en `integrity`.
- La primera modalidad no ofrece reanudación transparente: una desconexión cierra la
  sesión y libera recursos. El cliente puede reconectar creando una sesión nueva; el
  audio perdido durante la caída no se recupera. La UI lo dice explícitamente.
- La métrica `live_reconnections_total` cuenta reconexiones declaradas por el cliente
  (`hello` con `reconnect: true`); no se simula una reanudación que no existe.

## 4. Máquina de estados de sesión

```
CREATED --hello válido--> READY --primer frame--> ACTIVE
   |                        |                      |  ^
   |                        |                      v  |
   |                        |                   PAUSED
   |                        |                      |
   +------------------------+----------------------+--> STOPPING --> COMPLETED
   |                                                       |        \--> COMPLETED_INCOMPLETE
   +------------------------------------------------------> FAILED
   +------------------------------------------------------> CANCELLED (desconexión)
```

- `ACTIVE`: acepta audio; VAD y segmentación activos.
- `PAUSED`: cierra el segmento actual, deja de aceptar audio (`session_state`), el
  micrófono puede seguir adquirido en el cliente pero no se envían frames.
- `STOPPING`: drena la cola de audio, cierra el segmento, espera la inferencia y emite
  `completed` (íntegro o `COMPLETED_INCOMPLETE` con `integrity`).
- `CANCELLED`: desconexión o cierre del servidor; solicita cancelación, espera al hilo
  del motor, libera el slot y solo entonces borra buffers y temporales.
- `FAILED`: error fatal (límite, motor irrecuperable, cliente lento).
- Transiciones inválidas devuelven `session_state` y se cuentan como error de
  protocolo.

## 5. Límites de recursos

Todos configurables por `VOXMANCER_LIVE_*`; los valores son cotas, no promesas de
rendimiento.

| Límite | Defecto | Comportamiento |
|---|---:|---|
| Sesiones simultáneas | 2 | `session_limit` al crear la tercera |
| Duración máxima | 3 600 s | `session_timeout` fatal al superar |
| Frame máximo | 200 ms (6 400 B PCM) | `frame_too_large`, se rechaza |
| Buffer de audio | 30 s | `buffer_overflow`, se rechaza el frame y se avisa |
| Cola de segmentos | 4 | Espera al procesador; si el buffer se llena, avisa y aplica el límite anterior |
| Cola de eventos normales | 1 024 | Parciales/estadísticas se descartan bajo presión |
| Cola de eventos críticos | 256 | `final`, `segment_dropped`, `completed`, error fatal |
| Envío al cliente | 5 s | `client_slow` fatal si no puede entregarse |
| Mensaje de control | 64 KiB | `bad_message` |
| Frame binario máximo | 64 KiB | `frame_too_large` antes de parsear |
| Ticket | 30 s, un uso; 128 global, 8 por principal y 256 consumidos | `ticket_expired`/`ticket_used`/`ticket_limit` |
| Conexiones pendientes de hello | 16 | cierre `4429` |
| Hello | 5 s | cierre `4408` |
| Timeout de inferencia | `VOXMANCER_INFERENCE_TIMEOUT_S` | `engine_timeout` |
| Silencio máximo de sesión | sin límite propio | la sesión sigue activa; el usuario decide |

**Nunca se descarta audio en silencio.** Un frame rechazado produce un `warning`
(agrupado para no inundar), se cuenta en `frames_rejected` y se refleja en `stats`.
Si la sobrecarga persiste por encima de la gracia configurada, la sesión termina con
`error: overloaded` en vez de fingir que transcribe.

## 6. VAD y segmentación

### 6.1. Decisiones

- VAD de **energía con suelo de ruido adaptativo** como implementación base, sin
  dependencias nuevas y con CPU despreciable. Es determinista y testeable.
- **Silero V5 ONNX** está implementado como adaptador opcional
  (`VOXMANCER_LIVE_VAD=silero`, extra `voxmancer[silero]`). No es la dependencia por
  defecto; el VAD de energía sigue disponible. La comparación de 10 min está en
  ADR 0017 y `docs/benchmarks/m5/vad-10min-20261211.json`.
- La interfaz `Vad` es un protocolo: el adaptador no cambia el segmentador.

### 6.2. Parámetros

| Parámetro | Defecto | Efecto |
|---|---:|---|
| Umbral absoluto | 0,006 RMS | separa voz de silencio; ver ADR 0017 |
| Silero | probabilidad 0,5; ventana 512 muestras | adaptador opcional; decisión cada 20 ms reutilizando la última ventana |
| Suelo de ruido | adaptativo ×3 | evita falsos positivos en ruido estacionario |
| Voz mínima | 120 ms | confirma onset; el pre-roll conserva las primeras sílabas |
| Silencio mínimo | 500 ms | cierra el segmento |
| Pre-roll | 300 ms | no pierde el inicio de la frase |
| Post-roll | 300 ms | no corta la última sílaba |
| Segmento máximo | 25 s | respeta el chunk de 35 s del modelo con margen |
| Solapamiento | 0 ms | evita duplicar palabras; un corte puede partir una palabra y se documenta |

- El segmento empieza con el pre-roll, de modo que la confirmación de onset no
  descarta las primeras sílabas.
- Al llegar a 25 s se cierra el segmento y, si el habla continúa, el siguiente empieza
  en el frame siguiente sin solapamiento. No se pierde audio; puede partirse una
  palabra.
- El flush de `stop` cierra el segmento activo aunque el silencio no haya llegado al
  mínimo.
- Los segmentos con menos de `min_speech_ms` confirmados no se envían al motor; son
  ruido, no voz. No se presentan como texto.

## 7. Inferencia incremental

### 7.1. Final-only (modalidad predeterminada)

`VOXMANCER_LIVE_PARTIALS_DEFAULT=false` y `LiveConfig.partials=false`. La UI parte con
la casilla desmarcada; partial+final se activa por sesión y sigue siendo experimental.

- Cada segmento cerrado se escribe como WAV 16 kHz mono en `data/work/live/`, se
  transcribe con el motor y se elimina el temporal.
- Los timestamps del motor se desplazan por `segment_start_s`.
- Es la modalidad por defecto para validación y la primera que debe cumplir los
  criterios.

### 7.2. Partial + final (experimental)

- Cada `VOXMANCER_LIVE_PARTIAL_INTERVAL_MS` (1 200 ms), si hay voz activa y el
  segmento lleva ≥ 1 s, se envía al motor una **copia** del audio acumulado del
  segmento.
- Solo hay un parcial en vuelo por sesión; si el anterior no terminó, se omite el
  siguiente. No se encola un backlog de parciales.
- `revision` aumenta por segmento. El cliente reemplaza el texto del parcial.
- El `final` del segmento descarta los parciales y no se vuelve a emitir parcial para
  ese `segment_id`.
- Coste: duplica llamadas al motor durante el habla. Se mide y se documenta; puede
  desactivarse por sesión (`partials=false`).

### 7.3. Casos límite

- **Silencios largos:** no generan segmentos; la sesión sigue.
- **Habla continua:** cortes por máximo de 25 s, sin solapamiento.
- **Corte en mitad de palabra:** posible; se declara y se mide su frecuencia.
- **Resultados tardíos:** si llega un final de un segmento ya cancelado, se descarta y
  se cuenta; no se envía texto de una sesión cerrada.
- **Reconexión:** sesión nueva; sin recuperación de audio perdido.
- **Cancelación:** token de cancelación, espera al proceso y limpieza de temporales.

## 8. Integración con el scheduler

- `LiveSession` adquiere `JobManager.inference_slot(engine_id)` alrededor de cada
  llamada al motor: primero el presupuesto global y después el semáforo por motor. Es
  el mismo camino que usan los jobs por archivo.
- El orden global→motor puede infrautilizar otro motor mientras se espera a uno
  ocupado; se documenta como deuda D-08 y no se rediseña en M5.
- Consecuencia: un job largo puede retrasar un segmento live. Se mide
  `live_queue_latency_seconds` y se emite `warning: inference_backlog` si supera el
  umbral; no se finge baja latencia.
- No se implementa prioridad estricta ni preempción en v1. Se evalúa en M5.6/M7:
  prioridad interactiva, cuotas por sesión y prevención de starvation. Cualquier
  cambio debe conservar cancelación, timeout, métricas y recuperación.
- Las colas son acotadas. Si el sistema no puede seguir el ritmo en tiempo real, lo
  dice y aplica backpressure; no usa colas ilimitadas.

## 9. Experimento de doble modelo (M5.6)

Arquitectura **experimental**, no bloqueante para el cierre de M5. Configuraciones:

| ID | Parciales | Definitivos | Hipótesis |
|---|---|---|---|
| L1 | Nano Q4_K | Nano Q4_K | línea base de coste mínimo |
| L2 | Nano Q8_0 | Nano Q8_0 | calidad de referencia |
| L3 | — | 2B Q4_K | mejor calidad, mayor latencia y RSS |
| L4 | Nano Q4_K | 2B Q4_K | parciales rápidos, consolidación mejor |
| L5 | Nano Q4_K | 2B Q4_K (revisión posterior) | dictado + revisión diferida |

Métricas: latencia al primer parcial, latencia al final, WER/CER, `term_recall`,
estabilidad del parcial (cambios por segmento), RSS, CPU, RTF sostenido, throughput e
impacto en jobs por archivo. **No se asume que dos modelos mejoren el resultado**; se
mide.

## 10. Observabilidad

Métricas nuevas, con etiquetas de cardinalidad acotada (`engine` como máximo):

- `voxmancer_live_sessions_active` (gauge)
- `voxmancer_live_sessions_total{status}`
- `voxmancer_live_frames_total{result}` (`accepted`, `rejected`, `duplicate`, `gap`)
- `voxmancer_live_audio_received_seconds_total`
- `voxmancer_live_audio_processed_seconds_total`
- `voxmancer_live_buffer_seconds` (máximo entre sesiones, sin etiqueta de sesión)
- `voxmancer_live_vad_latency_seconds`
- `voxmancer_live_queue_latency_seconds{engine}`
- `voxmancer_live_first_partial_seconds{engine}` (desde inicio de sesión)
- `voxmancer_live_voice_first_partial_seconds{engine}` (desde primera voz)
- `voxmancer_live_inference_start_delay_seconds{engine}` (cierre → inicio de motor)
- `voxmancer_live_final_latency_seconds{engine}`
- `voxmancer_live_rtf_sustained_ratio{engine}`
- `voxmancer_live_partials_total`
- `voxmancer_live_segments_discarded_total{reason}`
- `voxmancer_live_reconnections_total`
- `voxmancer_live_protocol_errors_total{code}`

No se usan `session_id`, rutas, textos ni nombres de dispositivo como etiquetas. Los
logs no incluyen audio, transcripciones ni el ticket.

## 11. Interfaz Voxmancer Live

Ruta `/live`, nueva entrada de navegación. Controles:

- fuente: micrófono o audio de pestaña/pantalla (experimental; depende del navegador);
- dispositivo de entrada y nivel;
- modelo, idioma y modo de parciales;
- iniciar, pausar, reanudar, detener;
- estado de conexión, VAD, duración y reloj de audio;
- texto provisional visualmente diferenciado y texto definitivo;
- timestamps por segmento;
- copiar todo, exportar TXT/SRT/JSON;
- grabación **local opcional**, desactivada por defecto: se guarda en memoria del
  navegador y solo se descarga si el usuario lo pide; nunca se sube al servidor.

La UI no simula actividad VAD ni progreso: el indicador refleja eventos del servidor y
el nivel se calcula del PCM real. Tema claro y oscuro, teclado y `aria-live` para el
texto final.

## 12. Privacidad y seguridad

- Audio y transcripciones no se persisten por defecto ni se registran en logs.
- El ticket es efímero, de un solo uso y ligado al principal; no se acepta la clave API
  en la URL.
- `Origin` validado y TLS exigido en red mediante proxy.
- Temporales de segmentos en `data/work/live/`, con nombre generado y borrado en
  `finally`; nunca en el árbol servido estáticamente.
- Límites de tamaño, duración, frames y sesiones antes de procesar.
- La grabación es local al navegador y opt-in; no hay endpoint de subida de grabación.
- No se publican conversaciones privadas en benchmarks ni en Git.

## 13. Criterios de aceptación

| ID | Criterio | Evidencia |
|---|---|---|
| M5-AC01 | Protocolo v1 versionado, documentado y probado (hello, audio, control, eventos, errores) | tests de protocolo + doc |
| M5-AC02 | Ticket efímero de un solo uso, Origin y cierre correcto | tests API/WS |
| M5-AC03 | VAD y segmentación con pre-roll, silencio, máximo y flush; sin pérdida silenciosa | tests sintéticos + replay |
| M5-AC04 | Final-only funcional con timestamps globales y sin duplicados | replay + test WS |
| M5-AC05 | Partial + final reemplazable por `segment_id`/`revision`; final inmutable | test WS |
| M5-AC06 | Buffers y colas acotados; rechazo explícito y `stats` coherentes | tests de límites |
| M5-AC07 | Cancelación, timeout y liberación de recursos al desconectar | tests + inspección de temporales |
| M5-AC08 | Presupuesto de motor compartido con jobs por archivo; latencia de cola medida | test de integración |
| M5-AC09 | UI Live con captura, VAD, provisionales/definitivos, exportación y grabación opt-in | tests web + build |
| M5-AC10 | Métricas de M5 expuestas con cardinalidad acotada | test de `/metrics` |
| M5-AC11 | Replay real a velocidad real y sesión de ≥ 10 min con CrispASR sin pérdidas silenciosas; comparar archivo completo, final-only y partial+final | `tools/bench/live_replay.py`, UI Live y `m5_review.md` §10 |
| M5-AC12 | Documentación, ADR, riesgos y estado actualizados | docs |

Objetivos experimentales (no resultados hasta medirlos): p95 del primer parcial
< 2 s y p95 del final < 3 s desde el cierre del segmento. Se reportan aunque no se
cumplan.

## 14. Validación

- Reproductor `tools/bench/live_replay.py`: lee un WAV, envía frames a 20–200 ms a
  velocidad de tiempo real por WebSocket, registra latencias y texto, y escribe
  `summary.json`.
- Escenarios: habla continua, pausas naturales, ruido, términos informáticos,
  conversaciones largas, interrupciones, desconexión, saturación, cancelación y jobs
  simultáneos por archivo.
- Sesiones reales de al menos 10 minutos con el motor real, además de las pruebas con
  el motor falso para CI.
- Comparación con la transcripción del archivo completo (WER/CER y diferencias de
  texto), separando el efecto de la segmentación del de la cuantización.

## 15. Riesgos y preguntas abiertas

| ID | Riesgo | Mitigación |
|---|---|---|
| M5-R01 | La latencia por segmento no cumple tiempo real en CPU | medir, backpressure explícito, perfiles y modelo Nano |
| M5-R02 | El corte a 25 s parte palabras | medir frecuencia; evaluar solapamiento con dedup en M6 |
| M5-R03 | Parciales duplican carga y llegan tarde | un parcial en vuelo, intervalo configurable, off por sesión |
| M5-R04 | Un job largo bloquea el semáforo | medir cola; evaluar prioridad en M5.6/M7 |
| M5-R05 | `getDisplayMedia` no captura audio del sistema en todos los SO | etiquetar experimental; documentar PipeWire/PulseAudio futuro |
| M5-R06 | Tickets en logs de proxy | ticket en primer mensaje, redacción y TLS; revisar proxy |
| M5-R07 | El VAD de energía falla con ruido no estacionario | umbral adaptativo, pruebas con ruido, adaptador Silero futuro |
| M5-R08 | El modelo no es streaming | nombrar «incremental segmentada» en UI, API y docs |

Preguntas abiertas: Q-16 (prioridad interactiva vs. jobs), Q-17 (solapamiento y dedup
de palabras), Q-18 (captura de audio del sistema en Linux), Q-19 (persistencia
opcional de sesiones).

## 16. Estado de implementación (2026-12-11)

- Protocolo v1, tickets, VAD/segmentador, sesión, manager, métricas y endpoints REST
  implementados en `src/voxmancer/live/` y `src/voxmancer/api/live_ws.py`.
- UI `/live` con AudioWorklet, resampler, nivel, VAD, parciales/definitivos, copia,
  exportación TXT/SRT/JSON y grabación local opt-in.
- Replay reproducible en `tools/bench/live_replay.py`; validación en
  [benchmarks/m5.md](benchmarks/m5.md).
- Suite: **491 backend passed / 8 skipped**, **61 web passed**, ruff/format/mypy
  limpios. E2E Live: 2 pruebas Playwright con micrófono sintético.
- Validación: sesión de 10 min con motor falso; replay real de 6 s idéntico al
  archivo completo; micrófono real de 600 s con pausa intencionada (`complete`,
  336,2 s `paused`); replay continuo de 10 min con 91/99 finales y 8 vacíos
  (`completed_incomplete`); final-only y partial+final con texto idéntico; un job de
  61,4 s concurrente y desconexión durante inferencia real.
- M5.10: presupuesto global, cancelación esperada, integridad, reloj con gaps/pausas,
  tickets/origin, cola crítica, límites de grabación y E2E Live. Ver
  [m5_review.md](m5_review.md).
- Pendiente: WER/CER con referencia humana, RAM/CPU por sesión, matriz de doble modelo
  L1–L5, audio de pestaña/pantalla y decisión de cierre del propietario.

## 17. Entregables

- `src/voxmancer/live/` (protocolo, VAD, segmentador, sesión, tickets, manager).
- `src/voxmancer/api/live_ws.py` y endpoints REST asociados.
- Métricas y tests backend.
- `web/src/pages/LivePage.tsx`, worklet, utilidades de audio y tests.
- `tools/bench/live_replay.py` y resultados de validación.
- `docs/m5_plan.md`, ADR 0016–0018, `docs/observability.md`, `docs/architecture.md`,
  `docs/project_status.md` y README actualizados.
