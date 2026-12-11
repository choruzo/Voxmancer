# ADR 0019 — Integridad, reloj y seguridad de Live

- **Estado:** Aceptado
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto (revisión M5.10)
- **Relacionado:** `docs/m5_review.md`, `docs/m5_plan.md`, ADR 0016, ADR 0018

## Contexto

La revisión de M5 encontró tres huecos que no podían resolverse solo con tests:

1. una sesión podía emitir `completed` aunque un segmento definitivo hubiera fallado;
2. un salto de secuencia comprimía la línea temporal y ocultaba audio perdido;
3. el `Origin` se comparaba solo por host y no se limitaban tickets ni conexiones
   pendientes de autenticación.

## Decisión

### Integridad

Una sesión termina en uno de cuatro estados terminales: `completed`,
`completed_incomplete`, `failed` o `cancelled`. El evento `completed` incluye
`complete`, `result_status` e `integrity` con segmentos esperados, completados, vacíos,
fallidos, ausentes y pendientes, además de frames recibidos/aceptados/procesados/
rechazados/duplicados/perdidos e intervalos desconocidos.

- Un fallo de parcial es recuperable y no cambia la integridad.
- Un fallo de definitivo (timeout, motor, almacenamiento o texto vacío) elimina el
  parcial obsoleto con `segment_dropped` y marca la sesión incompleta.
- Un frame rechazado o perdido también marca la sesión incompleta, aunque todos los
  segmentos que llegaron al motor hayan terminado.
- Las exportaciones TXT/SRT y el JSON incluyen la advertencia de resultado incompleto;
  no se presenta como transcripción íntegra.

### Reloj y secuencia

El reloj de audio avanza con el audio recibido **y** con los huecos explícitos:

- `sequence_gap`: se cierra el segmento, se avanza el reloj por los frames perdidos y
  se registra un intervalo `sequence_gap`; los timestamps posteriores no se comprimen.
- `sequence_duplicate`: se rechaza y se cuenta, sin mover el reloj.
- `pause`/`resume`: el cliente sigue produciendo frames y avanza la secuencia, pero no
  los envía. El primer frame tras `resume` se interpreta como intervalo `paused`, no
  como pérdida; se avanza el reloj y se documenta.
- `flags & 1` cierra el segmento y registra una discontinuidad.

### Seguridad

- El `Origin` se compara como esquema, host y puerto normalizados. Los despliegues
  HTTPS tras proxy solo usan `X-Forwarded-Proto`/`Host` si el par está en
  `VOXMANCER_TRUSTED_PROXIES`; nunca se confía en cabeceras de un cliente arbitrario.
- Los tickets tienen límite global y por principal, se podan al emitir/consumir y
  periódicamente, y no cuentan como pendientes una vez usados. Los consumidos se
  guardan en un almacén acotado (`live_max_consumed_tickets`, 256) para conservar
  `ticket_used` sin crecimiento ilimitado; un digest desalojado sigue rechazándose
  como `ticket_invalid`.
- Las conexiones WebSocket que aún no han autenticado están limitadas.
- El tamaño de mensaje se limita también en Uvicorn (`ws_max_size`) y en el endpoint
  antes de parsear frames grandes.
- Revocar una clave no termina sesiones ya abiertas: el ticket es efímero y la sesión
  no reautentica. Para cortar una sesión hay que cerrar la conexión o esperar al
  timeout de sesión; se documenta en el runbook y en la UI.

## Consecuencias

- El cliente puede distinguir una transcripción íntegra de una incompleta sin inferir
  nada del texto.
- Los timestamps siguen el tiempo de captura aunque se pierdan frames o se pause.
- Un cliente lento no puede provocar un crecimiento indefinido ni perder un final en
  silencio: se aplica timeout de envío y se cierra la sesión.
- Hay más estado por sesión (intervalos, contadores de integridad), acotado y sin
  persistencia.

## Verificación

- Tests unitarios de sesión: completo, fallo definitivo, texto vacío, gap, pausa y
  desconexión durante inferencia.
- Tests unitarios de tickets, origen completo y proxies de confianza.
- Test de cola crítica: una cola normal llena no descarta un `final`.
- E2E Playwright con micrófono sintético: captura, parciales, finales, pausa,
  reanudación, cierre, exportación, grabación local y desconexión.
- Sesión real de 10 min con CrispASR y voz del propietario: pendiente (M5-AC11).
