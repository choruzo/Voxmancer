# ADR 0016 — Protocolo WebSocket v1 para transcripción incremental segmentada

- **Estado:** Aceptado
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m5_plan.md` §3–§5, ADR 0008 (API keys), ADR 0014
  (token de reproducción), ADR 0017 (VAD), ADR 0018 (presupuesto de ejecución)

## Contexto

Cohere Transcribe 2.0 no tiene streaming nativo. La única forma honesta de ofrecer
directo es capturar audio continuo, detectar voz, cerrar segmentos y transcribirlos
con el mismo motor por archivo. El navegador necesita enviar audio de baja latencia y
recibir resultados provisionales y definitivos sin exponer la clave API en una URL.

Los WebSocket del navegador no permiten cabeceras `Authorization` personalizadas. Las
opciones habituales son: clave en query string (queda en logs y historial), cookies
(no existen en este producto), o un ticket efímero obtenido por REST y enviado en el
primer mensaje. La última evita credenciales de larga duración en URLs y permite un
control de origen explícito.

## Decisión

1. **Un solo endpoint** `/api/v1/live`, versión de protocolo `voxmancer.live` v1.
2. **Ticket efímero** por REST (`POST /api/v1/live/tickets`, scope `write`), aleatorio
   de 32 bytes, hash SHA-256 en memoria, TTL 30 s y **un solo uso**. Se envía en el
   primer mensaje `hello`, nunca en la URL ni en una cabecera de larga duración.
3. **Texto para control y binario para audio.** El binario lleva una cabecera
   little-endian `<uint32 sequence, uint32 flags>` seguida de PCM s16le mono a
   16 kHz. Cada frame contiene un múltiplo entero de 20 ms.
4. **Reloj de sesión basado en muestras aceptadas**, no en el reloj de pared. Los
   timestamps de todas las respuestas son globales a la sesión.
5. **Parciales reemplazables** por `(segment_id, revision)`; los finales son
   inmutables para su `segment_id`.
6. **Sin reanudación transparente en v1.** Una desconexión cierra la sesión y libera
   recursos; el cliente puede abrir una sesión nueva y el audio perdido no se
   recupera. Se declara en la UI y en la documentación.
7. **Errores con códigos estables** y cierres WebSocket diferenciados (4400 protocolo,
   4401 autenticación, 4403 origen, 4408 timeout de hello, 4429 límite de sesiones).
8. **Origen validado** contra una lista explícita o el mismo origen; TLS se exige en
   red mediante proxy inverso.

## Modalidad predeterminada

Final-only es la modalidad predeterminada (`LiveConfig.partials=false`,
`VOXMANCER_LIVE_PARTIALS_DEFAULT=false`). En el replay real de 10 min con Nano Q4_K
produjo el mismo texto que partial+final con 84,8 s de inferencia frente a 276,9 s,
RTF único 0,141 frente a 0,462 y p95 del definitivo 1,43 s frente a 2,45 s. Estos
valores son de este host y audio; no se extrapolan. Partial+final sigue disponible
como modalidad interactiva opcional y no se elimina.

## Consecuencias

### Positivas

- Ninguna credencial de larga duración aparece en URLs, historiales o logs de acceso.
- El protocolo es testeable sin navegador y sin GPU; el replay usa el mismo camino.
- La secuencia y el reloj de audio permiten detectar huecos y no empalmar audio
  discontinuo en silencio.
- Los parciales y finales tienen semántica explícita; el cliente no tiene que adivinar
  si un texto se reemplaza o se concatena.

### Negativas

- Una desconexión pierde el audio en vuelo; no hay reanudación transparente.
- El ticket en el primer mensaje obliga a un `hello` y un timeout de espera.
- El binario con cabecera propia no es un formato estándar; requiere documentación y
  utilidades de cliente.
- La app no termina TLS: un despliegue sin proxy TLS envía audio y ticket en claro.

### Neutras

- El protocolo no depende del motor ni del modelo; un motor futuro con streaming
  nativo podría exponer otra versión sin romper v1.

## Alternativas consideradas

| Alternativa | Motivo de rechazo |
|---|---|
| Clave API en query string | Queda en logs, historial y proxies; viola la regla de no usar claves de larga duración en URLs. |
| Cookie de sesión | No existe un sistema de sesiones de usuario; añadirlo amplía el alcance de M5. |
| `Sec-WebSocket-Protocol` con el ticket | Menos estándar y más difícil de depurar; el primer mensaje es explícito y testeable. |
| Audio en JSON base64 | 33 % más bytes y coste de codificación; el binario es directo. |
| Reanudación con buffer en servidor | Retiene audio privado y complica la limpieza; se pospone a una decisión futura. |
| gRPC streaming | El navegador necesita un proxy adicional; WebSocket es suficiente. |

## Verificación

- Tests de protocolo: versión, campos obligatorios, tamaños, secuencia, flags y
  códigos de error.
- Tests de autenticación: ticket válido, caducado, reutilizado, origen denegado,
  límite de sesiones.
- Test de WebSocket con motor falso: `ready`, audio, `partial`, `final`, `stop`,
  `completed` y limpieza.
- Replay a velocidad real con `tools/bench/live_replay.py`.

## Referencias

- `docs/m5_plan.md`.
- RFC 6455 (WebSocket), MDN `AudioWorklet`, `getUserMedia`, `getDisplayMedia`.
- ADR 0008 y ADR 0014.
