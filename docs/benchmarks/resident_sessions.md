# Sesiones Live simultáneas y descarga de CrispASR

13 de diciembre de 2026 · FR-32, FR-72, NFR-04 y NFR-10 · CPU Linux.

## Método y reproducción

Ensayo local de funcionamiento y capacidad conforme a las definiciones del
[protocolo v0.2](../benchmark_protocol.md). Se usaron el adaptador de la API,
CrispASR 0.8.57 y Nano Q4_K en un Ryzen 7 7730U con 11,1 GiB de RAM.
Dos procesos de inferencia como máximo, cuatro hilos OpenMP por proceso y
dos trabajos de archivos simultáneos. El mínimo de memoria disponible
se fijó en 1024 MiB y el máximo de RSS por proceso en 1536 MiB.
La API se ejecutó en loopback con datos temporales e inicialización de
SQLite de pruebas. Caché de páginas sin controlar. Sin aceleración GPU.

El [programa de prueba](../../tools/bench/resident_sessions.py) usa el
binario, el GGUF verificado y el audio sintético en español de 5 s del
conjunto de validación M7. Desde la raíz, con el entorno de Python 3.12
activado, `VALIDATION` apuntando al conjunto local y un destino nuevo, ejecutar

```bash
PYTHONPATH=src python tools/bench/resident_sessions.py \
  --validation "$VALIDATION" --cycles 101 \
  --out benchmarks/m4/resident-sessions/$(date -u +%Y%m%dT%H%M%SZ)
```

1. Calentar con tres pares de archivos. Repetir cinco veces en orden fijo
   ráfagas de 1, 2 y 4 peticiones de 5 s. Se cronometra desde la subida
   hasta la respuesta de la API, incluida la cola.
2. Abrir dos WebSockets a la vez, uno con parciales y el otro con solo
   definitivos. Enviar 101 veces el mismo clip y un segundo de silencio,
   en tramas de 100 ms a velocidad real. A partir del segundo 4 enviar
   dos archivos cada 30 s. La latencia de cada definitivo se mide desde
   el final del segmento en el reloj del audio hasta la entrega del evento.
3. Dejar 16,5 s de reposo con un plazo de descarga de 15 s. Comprobar
   el árbol de procesos y enviar un archivo más. Tras el apagado comprobar
   los procesos restantes y ejecutar `PRAGMA integrity_check`.
4. Registrar huellas SHA-256 de las respuestas y el RSS desde `/proc`
   aproximadamente cada segundo. Solo se guardan medidas y huellas.
   El RSS suma ambos procesos e incluye páginas compartidas. El máximo
   observado por muestreo puede omitir picos entre lecturas.

## Resultado con el plazo definido por entorno

Las dos sesiones completaron 606 s a velocidad real en 606,04 s de pared
cada una. Se recibieron las 6060 tramas de cada sesión, sin errores ni
advertencias. Cada una entregó 101 definitivos. Coincidieron las huellas
del texto y los segmentos finales. La sesión con parciales entregó 404,
el primero a los 1,011 s del inicio del audio.

Latencias en milisegundos. La unidad de observación es una solicitud de
archivo o un evento definitivo. IQR es la diferencia entre p75 y p25.

| Carga | n | p50 | IQR | p95 | p99 |
|---|---:|---:|---:|---:|---:|
| Un archivo | 5 | 452,8 | 1,4 | 454,2 | 454,3 |
| Dos archivos a la vez | 10 | 643,0 | 36,4 | 665,8 | 666,4 |
| Cuatro archivos a la vez | 20 | 950,7 | 569,8 | 1264,5 | 1267,0 |
| Pares de archivos durante Live | 40 | 715,7 | 62,1 | 764,8 | 792,1 |
| Live solo con definitivos | 101 | 711,5 | 15,9 | 747,5 | 769,8 |
| Live con parciales, tiempo hasta el definitivo | 101 | 711,0 | 16,8 | 742,7 | 778,0 |

Al superar las dos plazas, las cuatro peticiones se repartieron en dos
tandas. Coincidieron las huellas de las 82 respuestas de archivo, incluidas
las seis de calentamiento y la recarga. Esta última tardó 968,6 ms en una
observación. El [ensayo pareado anterior](resident_latency.md) compara
el CLI con el prototipo. Las cifras de esta tabla describen el adaptador
gestionado, en otra carga.

### Memoria y descarga

| Instante aproximado | Copias | RSS de CrispASR en MiB | RSS de la API en MiB |
|---|---:|---:|---:|
| Inicio de Live tras las ráfagas | 2 | 735,7 | 103,9 |
| 1 min | 2 | 829,4 | 106,2 |
| 5 min | 2 | 1069,8 | 106,8 |
| 10 min | 2 | 1103,4 | 107,4 |
| Tras el vencimiento, segundo 636,42 del ensayo | 0 | 0 | 107,4 |
| Durante la recarga, segundo 637,37 | 1 | 408,2 | 107,9 |

El máximo combinado de los procesos de CrispASR fue 1103,4 MiB en 667
lecturas, con un mínimo de 4,73 GiB disponibles en la máquina. Nunca se
observaron más de dos procesos simultáneos. Tras la pausa se registró una
tercera identidad de proceso al volver a transcribir. Al cerrar la API se
comprobó que no quedaran procesos del motor y que SQLite estuviera íntegra.

**Límites.** El RSS creció durante la sesión, más lentamente en la segunda
mitad. Diez minutos no permiten descartar crecimiento a más largo plazo.
Se usó una única pareja de sesiones y se repitió el mismo audio sintético.
Los percentiles extremos de las ráfagas tienen pocas observaciones y los
segmentos de una sesión están correlacionados. Quedan fuera el WER, la
generalización a otras voces, una prueba de dos horas M4-E09 y el cambio
de motor predeterminado del ADR 0015. El ensayo se hizo antes de añadir
la edición del plazo en caliente y el rechazo de tiempos inválidos.

[Manifiesto](resident_sessions/manifest.json) ·
[Huella](resident_sessions/fingerprint.json) ·
[Resultados por petición y sesión](resident_sessions/results.jsonl) ·
[Memoria](resident_sessions/memory.jsonl) ·
[Resumen](resident_sessions/summary.json)

## Comprobación del ajuste web con la versión final

14 de diciembre de 2026, hora local. Se repitió la secuencia con el
adaptador final, dos directos más cortos y la ruta HTTP que invoca la web.
La API temporal arrancó con 300 s y el programa fijó 15 s mediante
`PUT /api/v1/settings/resident`. Para reproducir esta serie se usa

```bash
PYTHONPATH=src python tools/bench/resident_sessions.py \
  --validation "$VALIDATION" --cycles 7 --via-api \
  --out benchmarks/m4/resident-sessions/$(date -u +%Y%m%dT%H%M%SZ)-api
```

Ambas sesiones de 42 s recibieron sus 420 tramas, con siete definitivos
coincidentes y sin errores ni avisos. Las 46 respuestas de archivo
coincidieron. El supervisor liberó las dos copias y se observó una al
recargar. SQLite pasó la verificación y no quedaron procesos. Esta serie
comprueba el funcionamiento de la edición en caliente. La duración y las
huellas de código se registran por separado de la prueba de 606 s.

[Manifiesto](resident_sessions/api/manifest.json) ·
[Huella](resident_sessions/api/fingerprint.json) ·
[Resultados por petición y sesión](resident_sessions/api/results.jsonl) ·
[Memoria](resident_sessions/api/memory.jsonl) ·
[Resumen](resident_sessions/api/summary.json)

## Controles adicionales

Las [pruebas con el motor real](../../tests/integration/test_resident_experiment.py)
comparan texto, segmentos y tiempos de palabra con el CLI en 30 cortes
cortos y prueban idioma automático, inglés y `clean`. En el clip inglés de
30 s, forzar cuatro hilos OpenMP solo en el servidor adelantaba 10 ms una
marca de palabra. El CLI reprodujo el cambio al fijar la misma variable.
Se corrigió la diferencia heredando `OMP_NUM_THREADS` en ambos motores,
incluido el caso en que está ausente. Se conserva la comparación exacta.
En las dos series de carga se fijó en cuatro para ambos procesos.

Se interrumpió uno de dos audios de 30 s durante la inferencia. El otro
terminó y se comprobó la descarga con un plazo de 1 s seguido de recarga.
El vencimiento del plazo de inferencia se ensayó por separado. Las
[pruebas con servidor simulado](../../tests/unit/test_resident_server.py)
cubren la caída de un proceso, la autenticación, salidas anómalas, memoria
insuficiente y cambios con una copia ya en reposo u ocupada.
Las [pruebas de API](../../tests/api/test_resident_settings.py) y
[de interfaz](../../web/src/pages/SettingsPage.test.tsx) cubren permisos,
validación, guardado, restauración y fallos de escritura.

Con el mismo conjunto local y el entorno de desarrollo activo, estas
comprobaciones se pueden repetir con

```bash
VOXMANCER_TEST_M7_VALIDATION="$VALIDATION" python -m pytest -q \
  tests/integration/test_resident_experiment.py \
  tests/unit/test_resident_server.py tests/api/test_resident_settings.py \
  tests/unit/test_backup.py tests/unit/test_entrypoint.py
(cd web && npm test -- src/pages/SettingsPage.test.tsx)
```
