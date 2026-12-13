# Latencia de archivos cortos y Live

13 de diciembre de 2026 · FR-03, FR-32, FR-72, NFR-04, NFR-10.

## Resultados

Hubo 70 ejecuciones medidas y 18 de calentamiento. Las 35 parejas medidas
coincidieron en la salida definitiva. No hubo errores, advertencias de Live
ni diferencias entre el número de frames enviados y recibidos. El primer
parcial llegó unos 390 ms antes. Con parciales activos, el ahorro hasta el
definitivo dependió de si el motor seguía ocupado al cerrar el segmento.

Mediciones en milisegundos en el Ryzen 7 7730U con CrispASR 0.8.57 y Nano Q4_K.
Cada fila tiene 5 repeticiones por versión. IQR es el rango intercuartílico.
Los percentiles altos son indicativos por el tamaño de la muestra.

| Modalidad | Audio | Mediana A | Mediana B | Ahorro | IQR A / B | p95 A / B | p99 A / B |
|---|---:|---:|---:|---:|---:|---:|---:|
| Archivo por API | 1 s | 713,0 | 609,4 | 103,7 | 3,4 / 16,5 | 726,4 / 627,1 | 728,5 / 628,2 |
| Archivo por API | 3 s | 827,6 | 743,2 | 84,5 | 52,6 / 1,9 | 867,3 / 754,1 | 867,7 / 756,1 |
| Archivo por API | 5 s | 967,4 | 870,8 | 96,6 | 1,7 / 11,1 | 972,7 / 878,8 | 973,5 / 879,2 |
| Solo definitivo | 3 s | 600,4 | 543,1 | 57,3 | 0,3 / 13,0 | 600,9 / 577,8 | 600,9 / 582,2 |
| Solo definitivo | 5 s | 751,0 | 675,0 | 76,0 | 0,5 / 29,0 | 751,6 / 703,7 | 751,7 / 703,9 |
| Primer parcial | 3 s | 1498,4 | 1105,9 | 392,5 | 0,6 / 2,4 | 1499,1 / 1113,1 | 1499,2 / 1114,3 |
| Primer parcial | 5 s | 1498,2 | 1108,4 | 389,8 | 0,2 / 1,8 | 1498,2 / 1111,6 | 1498,3 / 1111,9 |
| Definitivo con parciales | 3 s | 600,2 | 540,3 | 60,0 | 0,9 / 4,6 | 641,8 / 551,3 | 650,0 / 552,7 |
| Definitivo con parciales | 5 s | 1398,2 | 920,2 | 477,9 | 103,0 / 12,9 | 1500,4 / 926,1 | 1500,5 / 926,2 |

Los tres cortes son prefijos de una misma grabación. El bootstrap pareado por
corte del [resumen](short_latency/summary.json) describe estas duraciones,
con solo dos o tres valores distintos por métrica. No permite estimar la
variabilidad entre locutores ni generalizar a otros equipos, audios largos,
sesiones sostenidas o llamadas simultáneas. Algunos rangos intercuartílicos
crecieron, aunque bajaron las medianas y los p95. La comparación conjunta
tampoco aísla el efecto de cada cambio ni mide WER.

Se conservan el [manifiesto](short_latency/manifest.json), la
[huella](short_latency/fingerprint.json) y el
[registro por ejecución](short_latency/results.jsonl). Los índices negativos
corresponden a los calentamientos.

## Qué se compara

A corresponde a `e484a14`. B usa el mismo binario de CrispASR 0.8.57 en CPU,
el mismo GGUF Cohere Transcribe 2 Nano Q4_K y el mismo límite de una inferencia.
El adaptador B comprueba los WAV internos con `wave` y espera la salida del
proceso con `pidfd` cuando está disponible. Antes repetía `ffprobe` y comprobaba
la salida cada 50 ms. La ingesta sigue validando los archivos con `ffprobe`.
En Live, B evita copias innecesarias y parciales en cola de segmentos ya cerrados.
Solo para parciales de hasta 5 s permite omitir la reorganización de pesos.
La [arquitectura](../architecture.md#104-live-websocket-m5) describe el alcance.

### Por qué se conservan los ajustes de los definitivos

En una comprobación funcional separada, se compararon 30 cortes de voz sintética
española de M7. Al ejecutar el CLI con `CRISPASR_GGUF_REPACK=0`, en 3 cortes
varió el texto y en 10 varió algún campo del conjunto de palabras o tiempos.
Los [datos por corte](short_latency/repack.csv) registran coincidencias exactas.
No hay referencia humana para juzgar cuál es más preciso.

Para reproducirlo, del WAV mono a 16 kHz `es-300s.wav` se extraen 30 cortes con
índice i desde 0 hasta 29, inicio 9 × i segundos y duración 1, 3 o 5 s en ciclo.
Se ejecuta el binario y modelo de la huella con `OMP_NUM_THREADS=4`,
`-l es -ojf --threads 4`, una vez con la variable de reorganización ausente y
otra a cero. Sobre `transcription` se comparan las listas de `text` por segmento
y las de pares `(offsets, words)`. Esta comprobación solo evalúa paridad.

## Método

- [Protocolo](../benchmark_protocol.md) v0.2, apartados 6, 13, 17 y 19.11.
  Ryzen 7 7730U, Linux x86_64, Python 3.12.16, FFmpeg 8.0.1, cuatro hilos,
  idioma `es`, modo `verbatim`. Ejecución nativa. Un proceso CLI por llamada,
  caché de disco sin controlar. No hay servidor de inferencia residente.
- Dos API locales con datos temporales independientes. Se alternan A y B con
  una sola solicitud en curso. Se descartan tres calentamientos de 5 s por
  modalidad y versión. Se miden cinco repeticiones por duración y versión.
  Los WAV son prefijos de la misma muestra sintética `es-005s.wav` de M7.
- Archivo mide desde el POST a `/v1/audio/transcriptions` hasta recibir
  `verbose_json` con palabras. Incluye ingesta, cola, FFmpeg, carga, inferencia
  y persistencia. El RTF medio y el ponderado por fila coinciden por ser fija
  la duración. La medida incluye el coste de arrancar CrispASR.
- Live usa WebSocket en bucle local a 1× con frames de 100 ms y VAD de energía.
  El primer parcial se mide desde el inicio del envío. La demora del definitivo
  se mide desde el fin del segmento según el reloj del audio. Se envía `stop`
  tras el último frame. El envío del primer frame completo al inicio introduce
  hasta un frame de diferencia frente a una captura de micrófono real.
- Se comparan las huellas SHA-256 de las respuestas de archivo y, en Live,
  del texto final junto con la huella de sus segmentos y palabras con tiempos.
  Los parciales son reemplazables y se excluyen de la comparación de paridad.
- Se registran RSS y PSS del árbol de la API por solicitud con cadencias de
  50 y 500 ms. El valor observado puede omitir picos. No se atribuye al motor.
  El lector de zonas térmicas y los archivos de límites de cgroup en la raíz
  no dieron mediciones. Sin lectura de energía por petición.
- En la captura original, `dtype=float32` y `cold_probe=true` son campos
  heredados de la plantilla M4. El CLI recibe el GGUF Q4_K verificado y no
  recibe ningún argumento de tipo numérico. No se hizo una prueba separada de
  caché fría. El arnés ya explicita ambos campos al repetir la medición.

## Reproducción

Con un entorno de desarrollo Python 3.12, Git y los recursos de validación M7
ya presentes en `VALIDATION_DIR`, desde la raíz del proyecto y con un directorio
de salida nuevo, ejecutar

```bash
mkdir -p build/stt-latency/baseline
git archive e484a14 src/voxmancer | tar -xf - -C build/stt-latency/baseline
python tools/bench/short_latency.py \
  --baseline-src build/stt-latency/baseline/src --validation "$VALIDATION_DIR" \
  --out benchmarks/m4/short-latency/replay --host-id current-7730u
```

El arnés verifica los hashes del binario y del modelo antes de arrancar y elimina
los datos temporales al salir. Los resultados incluyen hashes y métricas.
