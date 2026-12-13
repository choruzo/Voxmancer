# CrispASR en memoria para archivos cortos y Live

13 de diciembre de 2026 · FR-32, FR-72, NFR-04 y NFR-10 · Ensayo local en CPU.

**El beneficio aparece al reutilizar el modelo.** Con el modelo cargado se
ahorraron unos 0,4 s al procesar archivos de 1 a 5 s o entregar el texto
definitivo en Live. Para un único archivo de 1 s con el modelo aún
sin cargar las medianas fueron parecidas y los tiempos se solaparon.
El primer parcial ganó entre 69 y 73 ms. Ambos sistemas esperan a tener
audio suficiente antes de solicitarlo y el CLI ya optimiza los parciales
cortos.

Hubo 90 ejecuciones medidas y 24 de calentamiento. Las 45 parejas medidas
coincidieron en la salida definitiva. No hubo errores ni advertencias de Live.
Se recibieron todas las tramas enviadas. Las sesiones con
parciales entregaron dos para 3 s y cuatro para 5 s en ambos sistemas.
En este ensayo se usó un prototipo limitado a las herramientas de evaluación.
El [ensayo posterior](resident_sessions.md) cubre el modo opcional integrado
en la API y su descarga por inactividad.

## Resultados

Medianas e intervalos intercuartílicos (IQR) en milisegundos. A ejecuta el CLI
en cada llamada. B carga el modelo en la primera petición y lo reutiliza en
las filas siguientes. Los percentiles 95 y 99 son indicativos por la muestra
reducida de cinco repeticiones por sistema y caso.

| Ryzen 7 7730U · CrispASR 0.8.57 · Nano Q4_K | Audio | A | B | Ahorro | IQR A / B | p95 A / B | p99 A / B |
|---|---:|---:|---:|---:|---:|---:|---:|
| Primer archivo con carga | 1 s | 670,9 | 660,3 | 10,5 (1,6 %) | 9,1 / 10,6 | 727,8 / 697,1 | 738,8 / 703,5 |
| Archivo por API | 1 s | 620,4 | 208,3 | 412,1 (66,4 %) | 2,2 / 1,7 | 633,5 / 209,5 | 635,9 / 209,6 |
| Archivo por API | 3 s | 756,1 | 336,4 | 419,7 (55,5 %) | 6,6 / 3,9 | 768,6 / 340,2 | 769,9 / 340,6 |
| Archivo por API | 5 s | 900,4 | 457,8 | 442,6 (49,2 %) | 35,3 / 7,6 | 920,5 / 509,1 | 921,3 / 518,0 |
| Archivo por API | 15 s | 1540,4 | 1103,0 | 437,4 (28,4 %) | 19,3 / 4,8 | 1653,5 / 1125,8 | 1672,3 / 1129,8 |
| Solo definitivo | 3 s | 547,4 | 162,9 | 384,5 (70,2 %) | 8,9 / 3,8 | 557,8 / 171,8 | 558,7 / 173,3 |
| Solo definitivo | 5 s | 685,5 | 291,6 | 393,9 (57,5 %) | 13,3 / 2,5 | 704,3 / 293,3 | 707,3 / 293,7 |
| Primer parcial | 3 s | 1106,3 | 1033,3 | 73,1 (6,6 %) | 2,2 / 6,3 | 1121,0 / 1035,3 | 1123,5 / 1035,6 |
| Primer parcial | 5 s | 1109,5 | 1040,5 | 69,0 (6,2 %) | 2,0 / 22,1 | 1113,3 / 1063,8 | 1114,0 / 1066,9 |
| Definitivo con parciales | 3 s | 551,9 | 166,1 | 385,9 (69,9 %) | 41,1 / 15,6 | 590,3 / 171,9 | 592,5 / 172,4 |
| Definitivo con parciales | 5 s | 945,3 | 469,3 | 476,0 (50,4 %) | 133,7 / 62,2 | 1104,0 / 554,1 | 1117,4 / 570,7 |

## Arranque y memoria

- El servidor tardó 368,3 ms de mediana en estar listo. Al responder
  a la comprobación de salud ocupaba 315,1 MiB de RSS de mediana.
- Tras las 40 solicitudes medidas en caliente, su RSS estuvo entre 403,5
  y 556,0 MiB, con una mediana de 442,0 MiB. El máximo histórico del
  proceso, incluido su arranque, fue 582,6 MiB.
- Tras 2 s de reposo al terminar, el proceso de CrispASR retenía
  556,0 MiB de RSS y 551,7 MiB de PSS. Es memoria del proceso
  completo, incluido el modelo y los búferes. Con el CLI el proceso
  desaparece al terminar cada inferencia. Las dos API temporales y sus
  procesos de inferencia se cerraron al acabar la prueba.
- El mínimo de RAM disponible en el equipo durante el ensayo fue
  5,6 GiB. La medición breve no permite estimar la memoria tras horas de uso.

### Prueba de memoria con entrada constante

Durante la serie mixta aumentó el RSS entre sesiones de Live. Para comprobar
si influía la duración de la conexión, [resident_memory.py](../../tools/bench/resident_memory.py)
repitió un mismo audio sintético de 5 s directamente contra el adaptador,
en dos procesos sucesivos. El primero permite reutilizar la conexión HTTP.
El segundo pide `Connection: close` tras cada petición medida. Se descartaron
tres llamadas de calentamiento en cada proceso, se leyó el estado inicial y
se hicieron cinco tandas de diez llamadas. Cada lectura se hizo tras 2 s
de reposo. Se repitió la prueba completa tras corregir dos importaciones
de metadatos de la CPU para el análisis de tipos.

La tabla muestra el RSS del proceso de CrispASR en MiB para ambas series.

| Peticiones | Conexión reutilizable (1 / 2) | Cierre tras cada petición (1 / 2) |
|---:|---:|---:|
| 0 | 367,8 / 371,9 | 367,8 / 367,6 |
| 10 | 367,8 / 370,3 | 385,6 / 385,4 |
| 20 | 367,8 / 371,9 | 385,2 / 385,2 |
| 30 | 367,8 / 371,9 | 393,1 / 400,3 |
| 40 | 367,8 / 371,9 | 451,6 / 458,9 |
| 50 | 367,8 / 371,9 | 481,0 / 484,1 |

Las cifras describen dos secuencias cortas en este equipo. En la primera,
con conexión reutilizable, se observaron 22 hilos y cinco descriptores de
archivo en cada pausa. Al pedir el cierre se llegó a 64 hilos y quedaron
cuatro descriptores. Son hilos totales del proceso, incluidos los inactivos.
La evolución del RSS justifica comprobar la retención de memoria por
conexión durante una prueba prolongada antes de desplegarlo. Esta prueba
no permite atribuir una fuga ni establecer un límite máximo.

Datos de la primera serie en el [manifiesto](resident_latency/memory/manifest.json),
la [huella](resident_latency/memory/fingerprint.json) y el
[registro](resident_latency/memory/results.jsonl). Para la segunda se conservan
el [manifiesto](resident_latency/repeat/manifest.json), la
[huella](resident_latency/repeat/fingerprint.json) y el
[registro](resident_latency/repeat/results.jsonl).

## Comprobaciones antes de considerar un cambio de motor

Se probaron 30 cortes adicionales del audio sintético `es-300s.wav`, con
inicios cada 9 s desde el segundo 0 y duraciones de 1, 3 y 5 s en ciclo.
[La prueba de integración](../../tests/integration/test_resident_experiment.py)
compara el texto y los segmentos con todas sus palabras y tiempos tras cada
llamada y comprueba que el proceso se conserva. Los 30 cortes coincidieron.

CrispASR puede seguir trabajando al desconectarse el cliente HTTP, según la
[investigación anterior](../research/crispasr_persistent.md). En el prototipo,
cancelar una inferencia o agotar el plazo termina el único proceso de
inferencia y espera su salida antes de devolver el control. La petición
siguiente vuelve a pagar la carga. En dos pruebas con el motor real se interrumpió
un audio de 30 s a los 150 ms, una vez por cancelación y otra por vencimiento
del plazo.
En ambos casos se comprobó la terminación y recogida del proceso en menos
de 2 s desde el inicio de la petición. La primera llamada posterior con
audio de 5 s devolvió los mismos segmentos y tiempos que antes de interrumpir.

El [ADR 0015](../adr/0015-persistent-engine.md) sigue vigente como propuesta.
La prueba se limita a una petición a la vez y al español en modo `verbatim`.
Para decidir sobre producción quedan la paridad de `clean`, otros idiomas y
errores, WER y CER con referencias humanas, audio largo, concurrencia, memoria
en sesiones sostenidas, supervisión, gestión de fallos y recuperación de la
cola. Estos datos no constituyen el estudio M4-E07 completo.

## Qué se ha probado

La opción `--resident` de [short_latency.py](../../tools/bench/short_latency.py)
arranca dos API desechables de Voxmancer con el mismo código local. A usa el
CLI optimizado en el [ensayo anterior](short_latency.md). Sus parciales de
hasta 5 s pueden omitir la reorganización de pesos. B usa el adaptador de
[prueba](../../tools/bench/resident_probe.py), con una sola instancia
de `crispasr --server` que reutiliza los pesos con los ajustes habituales
de los definitivos. Cada petición sigue recorriendo la API o el WebSocket,
la cola correspondiente y el adaptador. El ahorro incluye las diferencias
de transporte y de preparación entre ambos modos.

El adaptador se instala solo en el proceso B de prueba. Utiliza el protocolo
`Transcriber`, una única plaza de inferencia compartida por Live y archivos,
HTTP en `127.0.0.1`, una clave aleatoria de sesión y un directorio temporal
privado. El cliente del motor ignora los proxies del entorno. Los datos
conservados contienen métricas y huellas, sin audio ni texto. El binario
recibe la clave efímera por argumento, visible para quien pueda inspeccionar
su línea de comandos. Este montaje está pensado para un equipo local de
pruebas y material sintético.

### Método y límites

- Ensayo dirigido de latencia según el [protocolo](../benchmark_protocol.md)
  v0.2, apartados 6, 8, 13, 17 y 19. Ryzen 7 7730U, 11,1 GiB de RAM,
  Linux x86_64, Python 3.12.16 y FFmpeg 8.0.1. CrispASR 0.8.57 en CPU con
  Cohere Transcribe 2 Nano Q4_K, cuatro hilos y `OMP_NUM_THREADS=4`.
  Se verifican ambos SHA-256 antes de ejecutar. Una petición a la vez,
  idioma español, modo `verbatim`. Hilos y concurrencia fijos para aislar
  el cambio de proceso. Los dos sistemas se alternan A/B. El proceso de B
  se mantiene en reposo durante las peticiones de A tras la primera carga.
- Las entradas son prefijos de 1, 3 y 5 s de una misma muestra sintética
  de M7 y un archivo sintético de 15 s. En cada modalidad se descartan
  tres calentamientos por sistema y se miden cinco repeticiones por duración.
  Los índices negativos identifican los calentamientos. El primer intento
  de instrumentación se interrumpió al detectar que faltaba el identificador
  de modalidad. Se añadió una prueba de regresión y se repitió el experimento
  completo en `20261213-v2`.
- En la primera petición de 1 s se crea una API nueva por repetición y se
  cronometra desde el POST con la API disponible. Ambos motores empiezan sin
  modelo. B lanza su servidor al recibir la primera inferencia. En el resto
  de las mediciones de B se comprueba que el mismo proceso continúa activo.
  A crea un nuevo proceso por inferencia. La caché del sistema operativo
  queda sin controlar en ambos casos. El tiempo de arranque de B incluye la
  inicialización y el sondeo de `/health` cada 10 ms hasta que responde.
  En el registro de este ensayo, `cold_start_s` llega hasta la primera
  respuesta válida de salud. La espera hasta el primer resultado de texto
  queda en `e2e_s` de `first`. El motor no separa la carga pura de los pesos.
- Para archivos se mide desde el POST a `/v1/audio/transcriptions` hasta
  la respuesta `verbose_json` con palabras. En Live se envían tramas de
  100 ms a velocidad 1× por WebSocket, con VAD de energía y `stop` al final.
  El primer parcial se mide desde el comienzo del envío y el definitivo
  desde el fin del segmento según el reloj del audio. La primera trama se
  entrega entera al comenzar. Una captura real puede añadir hasta una trama.
- La paridad se comprueba por SHA-256 sobre la respuesta completa de
  archivo y sobre el texto definitivo, segmentos y tiempos por palabra de
  Live. Los parciales son revisables y quedan fuera de esta comparación.
  El remuestreo pareado por corte del resumen usa 1.000 réplicas. Hay
  pocos cortes y varios comparten contenido. Los percentiles altos y los
  intervalos son descriptivos. Se omite el intervalo del primer uso, que
  solo incluye un corte.
- Se muestrean RSS y PSS del árbol de cada API a intervalos de 50 y 500 ms
  más el coste del muestreo. El máximo muestreado puede omitir picos.
  Para el proceso residente se lee además `VmHWM` durante su vida, RSS y
  PSS tras cada respuesta y al cabo de 2 s de reposo. El suelo exigido de
  `MemAvailable` es 1 GiB. La lectura térmica y los límites de cgroup en la
  raíz no estaban disponibles. Los contadores de energía RAPL requerían
  privilegios y no se usaron. El ensayo no mide consumo de energía ni
  optimiza el número de hilos.

## Reproducción

Con Python 3.12, las dependencias de desarrollo y los recursos de validación
M7 disponibles en `VALIDATION_DIR`, desde la raíz y con una salida nueva,
ejecutar las órdenes sucesivamente.

```bash
python tools/bench/short_latency.py --resident \
  --validation "$VALIDATION_DIR" --host-id current-7730u \
  --out benchmarks/m4/resident-latency/replay
python tools/bench/resident_memory.py \
  --validation "$VALIDATION_DIR" --host-id current-7730u \
  --out benchmarks/m4/resident-memory/replay
VOXMANCER_TEST_M7_VALIDATION="$VALIDATION_DIR" \
  python -m pytest -q tests/integration/test_resident_experiment.py
```

Se conservan el [manifiesto](resident_latency/manifest.json), la
[huella](resident_latency/fingerprint.json), el
[registro por ejecución](resident_latency/results.jsonl) y el
[resumen calculado](resident_latency/summary.json).
