# ADR 0028 — Copias de CrispASR en memoria con descarga por inactividad

**Estado** Accepted
**Fecha** 2026-12-13
**Alcance** Tras M7, por petición del propietario. CPU Linux, FR-32, FR-72,
NFR-04 y NFR-10. Complementa los ADR 0004 y [0015](0015-persistent-engine.md).

## Contexto

El [ensayo con Nano Q4_K](../benchmarks/resident_latency.md) atribuye buena
parte de la espera de los audios cortos a cargar los pesos en cada llamada.
CrispASR 0.8.57 puede mantenerlos en memoria. Si se desconecta el cliente HTTP,
la inferencia puede continuar. Compartir un único servidor entre peticiones
simultáneas impediría abortar una de ellas de forma aislada.

## Decisión

Mantener el CLI como opción predeterminada de los despliegues con CrispASR.
El administrador puede seleccionar `crispasr-server` al arrancar la API.
El registro crea las plazas permitidas por los límites global y de motor.
Cada plaza arranca bajo demanda un proceso con una sola inferencia a la vez.
Se reutiliza preferentemente la copia usada más recientemente. Archivos y
Live comparten las plazas. El modo `clean` y la selección de haz usan el CLI
en la misma plaza, tras liberar la copia que hubiese en ella.

La API lanza el mismo binario verificado, con entorno reducido, clave efímera
y puerto local dinámico en `127.0.0.1`. Antes de enviar audio verifica el
propietario del puerto en `/proc`, el rechazo de peticiones sin clave y el
backend. El cliente omite los proxies del sistema. Se descartan los flujos
de salida del motor. El proceso depende de un hilo estable mediante
`PR_SET_PDEATHSIG`. La cancelación, el vencimiento del plazo o un fallo
descartan el proceso afectado y se espera a recogerlo. La API cierra todas
las plazas al apagarse. La siguiente petición puede cargar otra copia.

El reloj monotónico de inactividad arranca al liberar la plaza. Cada 500 ms
y antes de reutilizarla se comprueba su vencimiento bajo exclusión mutua.
Solo se descargan por inactividad copias libres. El plazo predeterminado
es 300 s, configurable por entorno y editable por administradores en la web
entre 1 y 86400 s. Una preferencia local por instalación prevalece sobre el
entorno hasta restaurarlo. Se valida antes de usarla y se guarda por reemplazo
atómico en el directorio de datos, incluido en las copias de seguridad.

## Consecuencias

La primera inferencia, también después de una pausa, paga el arranque.
Dos inferencias simultáneas pueden requerir dos copias. Se supervisan el
RSS por proceso y la memoria disponible, también durante el trabajo. Son
límites por muestreo. El exceso de presupuesto puede interrumpir una petición.
Las métricas de RSS incluyen las copias ociosas. Se añaden
`voxmancer_resident_startup_seconds` y `voxmancer_resident_stops_total`.
La disponibilidad de la API se comprueba sin precargar el modelo.

La decisión permite ensayar este modo de forma explícita. Convertirlo en
predeterminado exige ampliar la [validación](../benchmarks/resident_sessions.md)
a sesiones más largas, otros GGUF, idiomas y cargas representativas. Para
volver al CLI, vaciar la cola y cambiar el motor al reiniciar. Consultar
[configuración y contrato HTTP](../architecture.md#opción-residente-en-linux).
