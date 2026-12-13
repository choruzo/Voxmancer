# M7 · Comparación de las imágenes Docker con FFmpeg 7.1.6

13 de diciembre de 2026 · FR-02 · [Protocolo](../benchmark_protocol.md) §6, §9 y §19.8.

## Diseño

- A, `voxmancer:0.1.0-alpha`, FFmpeg Debian 7.1.6-0+deb13u1,
  `sha256:22c734c1a3f5b2a3ac283568479501b97a82a9010d92942312387a97c52c7630`.
- B, `voxmancer:m7-minimal`, FFmpeg 7.1.6 de [ADR 0027](../adr/0027-docker-local-media.md),
  `sha256:d85296e795d767e4771fea30b391d5e4dfbdf78bf51092fd58fdeeb62cc33439`.
- [Host current-7730u](hosts/current-7730u.json), CPU Ryzen 7 7730U,
  8C/16T, 11 GiB, kernel 7.0.0-48-generic, gobernador powersave, sin GPU.
  Un proceso a la vez, contenedores de solo lectura y sin red, sin límites
  adicionales de CPU o memoria. Sin telemetría continua de potencia.
- CrispASR CLI 0.8.57 (`4d29d4c23777ac9de64f2e122a1b575cb0ffb9eff224029f23d7cc3cb5d05f3b`),
  Cohere Transcribe 2 Nano Q4_K (`8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6`).
  Español verbatim, `OMP_NUM_THREADS` igual a `--threads`, 4 por defecto.
- 3 calentamientos descartados por imagen y caso (índices negativos), luego 9
  repeticiones por imagen, intercaladas A/B. Procesos nuevos en cada ejecución
  (`cold`), caché de disco sin vaciar. Los [datos JSONL](m7/media.jsonl) contienen
  tiempos y huellas SHA-256 sin audio ni texto. Cada fila se identifica por
  imagen, entrada, hilos e iteración.
- Los tonos sintéticos de 2 s miden `probe` y `extract_pcm` hasta WAV mono
  de 16 kHz. MP4 y WebM incluyen vídeo. Los dos WAV de voz sintética miden
  además `CrispAsrEngine.transcribe` con su segundo sondeo y la carga del modelo.
  Se excluyen arranque del contenedor, importaciones, HTTP, cola y persistencia.
  El sondeo de finalización del subproceso tiene una granularidad de 50 ms.

## Resultados

Tiempos de pared en milisegundos. Percentiles por interpolación lineal inclusiva.
El rango intercuartílico es p75 − p25. El RTF medio y el ponderado coinciden
dentro de cada fila al ser fija la duración. El RTF de preparación y el de
pared con motor corresponden a fases distintas. Con nueve muestras los
percentiles altos son descriptivos.

| Entrada | Hilos ASR | A p50 | B p50 | Cambio | A / B IQR | A / B p95 | A / B p99 | A / B RTF medio y ponderado |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| tone.flac | — | 164.0 | 52.9 | -67.8 % | 0.3 / 0.1 | 210.1 / 53.2 | 232.1 / 53.2 | 0.0862 / 0.0264 |
| tone.m4a | — | 165.7 | 54.1 | -67.4 % | 2.3 / 0.1 | 170.5 / 54.4 | 172.1 / 54.5 | 0.0823 / 0.0268 |
| tone.mp3 | — | 165.3 | 53.3 | -67.8 % | 1.6 / 0.1 | 166.8 / 53.4 | 167.1 / 53.4 | 0.0826 / 0.0266 |
| tone.mp4 | — | 168.4 | 54.1 | -67.9 % | 1.1 / 0.3 | 169.7 / 54.4 | 169.8 / 54.4 | 0.0834 / 0.0268 |
| tone.ogg | — | 164.0 | 53.5 | -67.4 % | 1.1 / 0.1 | 166.6 / 53.8 | 167.3 / 53.9 | 0.0823 / 0.0268 |
| tone.wav | — | 181.0 | 57.0 | -68.5 % | 0.9 / 0.3 | 182.6 / 57.4 | 183.1 / 57.4 | 0.0906 / 0.0285 |
| tone.webm | — | 164.5 | 53.0 | -67.8 % | 3.7 / 0.1 | 170.7 / 53.2 | 171.2 / 53.3 | 0.0830 / 0.0265 |
| es-005s.wav | 4 | 1047.7 | 869.8 | -17.0 % | 4.3 / 0.5 | 1052.8 / 870.2 | 1054.2 / 870.2 | 0.2095 / 0.1728 |
| es-005s.wav | 8 | 1096.9 | 919.8 | -16.1 % | 3.6 / 0.4 | 1136.2 / 970.4 | 1155.9 / 970.5 | 0.2207 / 0.1862 |
| es-005s.wav | 12 | 1148.3 | 970.9 | -15.5 % | 20.9 / 0.5 | 1186.2 / 971.5 | 1193.8 / 971.5 | 0.2316 / 0.1942 |
| es-030s.wav | 4 | 2750.3 | 2573.8 | -6.4 % | 3.1 / 50.0 | 2773.2 / 2673.0 | 2780.8 / 2673.2 | 0.0918 / 0.0867 |

Las 198 ejecuciones medidas finalizaron sin errores. Coincidieron las huellas
de PCM y, cuando se ejecutó el motor, de texto. Bajaron p50 y p95 en las once
comparaciones. En el audio de 30 s el IQR pasó de 3,1 a 50,0 ms, por lo que
la dispersión central aumentó aun con menor latencia. Cuatro hilos fue la
configuración más rápida de las tres ensayadas sobre 5 s.

Como validación funcional independiente, se codificó el WAV de 5 s en los
siete formatos FR-02 y se comprobó que la imagen B produce texto y segmentos
no vacíos con CrispASR. La reconstrucción local `58cbb992` tras actualizar
los avisos de licencia dio los mismos hallazgos de Trivy y los mismos hashes
para el código Python de Voxmancer y los binarios ffmpeg y ffprobe.

## Reproducción

Con ambas imágenes locales, el directorio de validación indicado por
`VALIDATION_DIR` y las entradas sintéticas de M7 ya aprovisionadas:

```bash
mkdir -p -m 755 build/media
docker build --target fixtures --output type=local,dest=build/media -f deploy/docker/Dockerfile .
cp "$VALIDATION_DIR"/fixtures/es-{005,030}s.wav build/media/
uv run python tools/bench/docker_media.py voxmancer:0.1.0-alpha voxmancer:m7-minimal \
  build/media "$VALIDATION_DIR" > build/media.jsonl
```

El ensayo cubre estos casos de preparación y transcripción local. No mide
calidad contra referencia humana, carga concurrente, Live ni audio de larga duración.
