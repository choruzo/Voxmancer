# Investigación: motor de inferencia persistente (M4.5 / M4-E07)

Consultado: **2026-12-10** (mediciones locales) y **2026-12-11** (contraste con
repositorios upstream). Host: Ryzen 7 7730U, 8C/16T, AVX2, 11 GiB RAM, sin GPU
discreta ni ROCm (M4-B bloqueado).

Objetivo: determinar si el adaptador CLI de CrispASR recarga los pesos en cada job,
cuánto cuesta, y si existe un motor persistente compatible que mejore el servicio sin
romper las garantías de M2 (cancelación, timeouts, liberación de recursos,
observabilidad, recuperación).

Leyenda: `C` = confirmado con salida de comando o fuente primaria; `P` = pendiente o
sin evidencia. Las cifras locales son mediciones puntuales de M4.5, no resultados
oficiales de benchmark.

> **Corrección de un dato previo.** `docs/benchmarks/m4.md` (M4-E07) afirma que «La
> ayuda de CrispASR v0.8.57 no ofrece modo servidor». Es **falso**: el binario
> instalado sí lo ofrece (`--server`, `--host`, `--port`, `--server-workers`,
> `--api-keys`, `--ws-port`, `--wyoming-port`). El propio
> `docs/research/inference_backends.md` §4 ya lo documentaba y ese dato no se
> trasladó al informe de M4. Este documento corrige el hallazgo; el informe M4 y
> `docs/architecture.md` §13.1 deben corregirse en la revisión del orquestador.

## 1. Verificación del binario instalado

```console
$ find /tmp/opencode -name crispasr -type f
/tmp/opencode/voxmancer-m1/bin/crispasr-linux-x86_64/crispasr

$ crispasr --version
  version       : 0.8.57
  git sha       : 328e046a
  git date      : 2026-12-07T14:48:34+01:00
  build type    : Release
  ggml backends : cpu

$ crispasr --help | grep -nE "server|host|port|api-keys|warmup"
143:  --server                   [false  ] run as HTTP server (persistent model, POST /inference)
144:  --host HOST                [127.0.0.1] server bind address
145:  --port PORT                [8080   ] server port
146:  --server-workers N         [1      ] server: N>1 loads N model instances … (N× memory)
147:  --ws-port PORT             [-1     ] server: real-time WebSocket ASR streaming port
148:  --wyoming-port PORT        [-1     ] server: Wyoming protocol TCP port
149:  --api-keys K1,K2           [       ] comma-separated server API keys
150:  --no-warmup                [false  ] server: skip startup warmup
```

`strings -a crispasr` confirma las rutas y el comportamiento: `crispasr-server:
/inference received '%s'`, `POST /v1/audio/transcriptions`,
`GET /health`, `/progress`, `POST /load`, `/backends`, `/v1/models` y
`--cpp-httplib-multipart-data-` (servidor HTTP real compilado, no un stub).

Los bindings C-ABI existen en el mismo proyecto (`include/crispasr.h`,
`docs/bindings.md`): sesiones con modelo residente y **una sola inferencia activa por
sesión**. Es la misma capacidad que el servidor, enlazada en proceso.

Evidencia upstream (`C`):

- `docs/server.md` de CrispASR: modelo cargado una vez, peticiones **serializadas por
  mutex**; `--server-workers N` carga N copias (N× memoria); si el cliente se
  desconecta, el servidor «stops the transcription before the next long-form slice
  (or before diarization) and frees the worker (#615)»; sin endpoint de cancelación.
- `docs/concurrency.md`: en CPU que ya satura el ancho de banda de memoria, N workers
  «no speedup or a net loss».
- Releases: la última es **v0.8.58** (2026-12-09); el binario evaluado es v0.8.57
  (2026-12-07). Cualquier adopción debe fijar versión y fingerprint.
- Licencia del binario: MIT (`LICENSE` del paquete).

## 2. Mediciones ejecutadas

Ninguna de estas cifras es un resultado oficial de benchmark: son comprobaciones
puntuales para verificar un hecho (¿hay servidor?, ¿recarga?, ¿serializa?), no un run
con manifiesto y fingerprint. El protocolo de `docs/benchmark_protocol.md` sigue
aplicando a cualquier cifra que se publique como resultado.

### 2.1. CLI por job (Q4_K, 4 hilos, clip FLEURS de 6,24 s)

```console
$ /usr/bin/time -f "wall=%e maxrss_kb=%M" crispasr -m cohere-transcribe-2-nano-q4_k.gguf \
    -f fleurs-es-0001.wav -l es -ojf -of rep --threads 4
crispasr: transcribed 6.2s audio in 0.57s (10.9x realtime)   # rep 1
crispasr: transcribed 6.2s audio in 0.53s (11.7x realtime)   # rep 2
```

| Rep | `wall` | Motor (stderr) | Sobrecoste | `maxrss` |
|---|---:|---:|---:|---:|
| 1 | 1,16 s | 0,57 s | **0,59 s** | 591 MB |
| 2 | 1,04 s | 0,53 s | **0,51 s** | 598 MB |

Coincide con lo ya registrado: M4-E02 (Q4_K, 200 ejecuciones) da `wall` p50 1,393 s y
`process` p50 0,83 s → **0,56 s** de diferencia por job. El run formal repetido con
el método corregido da S1 325,50 s de pared frente a 192,31 s de motor → **133,19 s
(40,9 %)** no son inferencia (S2: 287,46 / 178,40 → 38,0 %).

### 2.2. Servidor persistente, 1 worker

```console
$ crispasr --server --host 127.0.0.1 --port 18081 -m cohere-transcribe-2-nano-q4_k.gguf --threads 4
crispasr-server: warmup completed in 0 ms
crispasr-server: backend 'cohere_v2' loaded, model '…q4_k.gguf'
crispasr-server: listening on 127.0.0.1:18081
  POST /inference / POST /v1/audio/transcriptions / POST /load
  GET /health / GET /backends / GET /v1/models
```

| Comprobación | Resultado |
|---|---|
| Listo para servir (`/health` 200) desde el lanzamiento | **466 ms** (una muestra, caché de SO caliente) |
| `GET /health` | `{"status":"ok","backend":"cohere_v2"}`, 0,3 ms |
| Clip 6,24 s, 3 peticiones en caliente | **0,461 / 0,454 / 0,464 s** (motor 0,46–0,60 s) |
| Clip 26,64 s | 2,11 s y 1,83 s (motor 2,10 / 1,82 s) |
| Texto del clip 6,24 s | Idéntico al CLI: «Los luchadores compañeros de Oluna también le rindieron homenaje.» |
| `verbose_json` | Incluye `segments` y `words` con `start`/`end` |
| RSS tras cargar y un job | 467 MB (316 MB antes del primer job) |
| 2 peticiones concurrentes de 26,64 s | **2,07 s y 4,47 s** → serializadas por mutex |

### 2.3. Desconexión del cliente (cancelación)

Petición de 26,64 s abortada por el cliente a los 0,4 s (`curl -m 0.4`):

```text
crispasr-server: /v1/audio/transcriptions received 'fleurs-es-0034.wav'
crispasr-server: /v1/audio/transcriptions received 'fleurs-es-0001.wav'   # siguiente
crispasr-server: transcribed 26.6s audio in 1.97s (13.5x realtime)        # la abortada terminó
crispasr-server: transcribed 6.2s audio in 0.60s (10.4x realtime)
```

La petición siguiente (6,24 s, ~0,46 s en caliente) tardó **1,96 s**: esperó a que
terminara la petición abandonada. Es coherente con la documentación: el servidor solo
comprueba la desconexión **entre chunks largos**, no dentro del decode en curso. En un
clip de un solo chunk la cancelación efectiva es nula; en audio largo el peor caso es
un chunk (30 s por defecto, ~2,3 s de CPU a RTF 0,078 en este host).

No existe endpoint de cancelación: `grep -i cancel docs/server.md` no devuelve nada.

### 2.4. Servidor con 2 workers

```console
$ crispasr --server --server-workers 2 …   # 2 copias del modelo
```

| Métrica | 1 worker | 2 workers |
|---|---:|---:|
| Listo (`/health` 200) | 466 ms | 1 216 ms |
| RSS observado | 316 MB antes del primer job; 467 MB después | 898 MB tras el arranque |
| 2 peticiones de 26,64 s | 2,07 + 4,47 s (serie) | **2,82 / 2,90 s (paralelo)** |

En este host los 2 workers sí paralelizan: 2 × 26,64 s de audio en ~2,9 s dan
~18,4 audio-s/s agregados, frente a ~8,1 audio-s/s serializados con 1 worker
(2,07 + 4,47 s). A cambio cargan 2 copias del modelo, el mismo coste de RAM que 2
procesos CLI concurrentes. El workload no es comparable con M4-E06 (clips distintos).

## 3. Amortización con las cifras existentes

- **Recarga por job:** 0,56 s (M4-E02, 200 ejecuciones) y 0,51–0,59 s (medición
  puntual). La recarga es ~**40 %** del tiempo de pared de un job corto
  (`0,56/1,393` p50; 40,9 % agregado).
- **Con 2 jobs concurrentes:** cada proceso sigue pagando su propia recarga
  (~0,56 s); la suma de tiempos de pared de 2 jobs de p50 es 2,79 s, de los cuales
  ~1,12 s (40 %) son recarga. La concurrencia mejora throughput, pero **no** amortiza
  la carga.
- **Punto de equilibrio del servidor:** arrancar 1 worker cuesta ~0,47 s, menos que la
  recarga que ahorra el primer job (0,56 s). En un servicio permanente se amortiza
  desde el primer job; en un uso de un solo job no hay ganancia.
- **Ganancia por job (clip de 6,24 s):** 1,04–1,16 s (CLI) → 0,46 s (servidor), es
  decir 0,55–0,70 s menos (**~2,3–2,5×** de latencia). En clips largos el peso
  relativo baja: en 26,64 s el motor es ~1,8–2,1 s y la recarga ya es minoritaria.
- **Techo de ganancia:** como máximo se elimina el 40,9 % del tiempo de pared medido
  en M4-E02; el resto es inferencia y no cambia.

## 4. Bindings y librerías reutilizables

| Opción | Modelo residente | Formato | Madurez / licencia | Veredicto |
|---|---|---|---|---|
| CrispASR `--server` | Sí (1 o N copias) | GGUF propio | MIT; v0.8.58 (2026-12-09); probado aquí en 0.8.57 | **Candidato principal** |
| CrispASR C-ABI / bindings (Python, Rust, Go, …) | Sí, sesión con modelo cargado | GGUF propio | MIT; misma release; una inferencia por sesión | Candidato, pero introduce motor en proceso (choca con ADR 0004) |
| `second-state/cohere_transcribe_rs` | Sí (CLI + servidor OpenAI) | `safetensors` + libtorch/MLX | Apache-2.0; v2.0.0 (2026-12-07); commits 2026-12-10; 124 estrellas; ~4 GB RAM Nano, ~13 GB 2B | Candidato alternativo; **no** usa nuestros GGUF y no está validado aquí |
| `whisper.cpp` server (`examples/server`) | Sí | GGML Whisper | MIT | **No**: sirve modelos Whisper; 0 menciones de Cohere en su README |
| `llama.cpp` server | Sí | GGUF LLM | MIT | **No**: 0 menciones de Cohere; `docs/architecture.md` §16 ya lo descarta |
| `sherpa-onnx` | Sí (offline/streaming) | ONNX | Apache-2.0 | **Sin evidencia** de Cohere ASR v2; 0 menciones en su README |
| `vLLM` | Sí (API OpenAI) | safetensors/transformers | Apache-2.0; soporta `CohereAsrV2ForConditionalGeneration` | **Solo GPU**; M4-B bloqueado, no evaluable aquí |

Notas:

- `cohere_transcribe_rs` es el port Rust de la misma arquitectura, con servidor
  OpenAI y paridad publicada, pero consume varios GB de RAM en Nano (~4 GB frente a
  ~0,6 GB de CrispASR), usa otro formato de pesos (no nuestros GGUF) y otra
  implementación; no hay medición propia de calidad, RTF ni timestamps en este host.
- `vLLM` sí soporta la arquitectura, pero exige GPU; en este host no hay nada que
  medir. Es el motor previsto para M4-B (ADR 0004/0006), no para M4-A.

## 5. Garantías de M2 que un persistente debe conservar

1. **Cancelación por job con cota:** hoy `SIGTERM` al grupo de proceso, 2 s de gracia
   y `SIGKILL`, con reaping antes de liberar el semáforo. Un servidor compartido no
   puede matarse por job: necesita cancelación cooperativa por petición o un
   supervisor que reinicie el servidor, y eso afecta a todos los jobs en vuelo.
2. **Timeout por job:** hoy el proceso se termina y el semáforo se libera. En el
   servidor, el timeout del cliente HTTP **no detiene** el decode (verificado); un
   job colgado ocupa el worker y bloquea la cola.
3. **Liberación de recursos:** el modelo queda residente (~0,3–0,5 GB) y una
   cancelación no lo libera. Cambia la semántica de RSS en reposo y de
   `voxmancer_inference_resident_memory_bytes`.
4. **Aislamiento de fallos:** un crash/OOM del servidor compartido tumba todos los
   jobs en vuelo y encolados; el CLI aísla por job.
5. **Observabilidad:** el servidor no expone `/metrics`; solo `/health`, `/progress`
   y líneas de log por petición. Las métricas de fase seguirían midiéndose en el
   cliente, pero `load_time_s` pasa a ser tiempo de arranque, no de job.
6. **Concurrencia y equidad:** `--server-workers 1` serializa; N workers multiplica
   RAM. La cola del servidor no tiene prioridad, cancelación ni fairness.
7. **Paridad funcional:** `--transcript-mode clean` (modo `clean` del adaptador) no
   aparece en los campos documentados del servidor; **P**, hay que verificarlo antes
   de adoptar.

## 6. Recomendación

**Mantener el CLI como motor de producción en M4-A** y registrar el servidor HTTP de
CrispASR como **candidato principal** para una fase posterior, con una puerta de
evaluación explícita. No se adopta ahora porque la ganancia (~40 % del tiempo de
pared en clips cortos) es real pero exige rediseñar cancelación, timeouts, supervisión
y contabilidad de memoria; hacerlo a la vez que se cierra M4-A mezclaría una
optimización con un cambio de garantías.

### Plan de evaluación propuesto (antes de cualquier adopción)

1. **Adaptador `crispasr-server`** detrás del protocolo `Transcriber`, sin tocar el
   adaptador CLI; el motor sigue fuera de proceso (ADR 0004).
2. **Cancelación:** petición cancelable de punta a punta. Criterio: cancelar un job
   activo libera el worker en ≤ 1 chunk (30 s de audio) o ≤ 2 s si se implementa
   abort real; 0 jobs siguientes bloqueados; 0 procesos huérfanos.
3. **Timeout:** un job que excede `VOXMANCER_CRISPASR_TIMEOUT_S` deja el servicio
   sano; el worker vuelve a aceptar trabajo; se mide el tiempo de recuperación.
4. **Supervisión:** healthcheck `/health` con reinicio acotado; presupuesto de RAM
   para N workers y aborto si `MemAvailable` cae del umbral.
5. **Paridad funcional:** texto, `clean`/`verbatim`, idioma, timestamps de palabra y
   códigos de error idénticos al CLI en ≥ 30 clips (mismos clips de M4-E02/E05).
6. **Rendimiento:** M4-E07 formal con manifiesto y fingerprint: CLI vs servidor
   (1 y 2 workers), clips cortos y largos, concurrencia 1/2, IC bootstrap pareado.
   Criterio de adopción: mejora de latencia/throughput con IC que excluya 0 y sin
   empeorar calidad.
7. **Soak:** repetir M4-E09 con el servidor; sin crecimiento no acotado, sin fugas de
   workers y recuperación tras cancelaciones/timeouts.

Si alguna de las garantías 1–4 no se puede cumplir con evidencia, la decisión sigue
siendo CLI.

## 7. Comandos reproducibles

```bash
BIN=/tmp/opencode/voxmancer-m1/bin/crispasr-linux-x86_64/crispasr
M=/home/ai/models/voxmancer/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf
A=/tmp/opencode/voxmancer-m4/dataset/clips/fleurs-es-0001.wav
L=/tmp/opencode/voxmancer-m4/dataset/clips/fleurs-es-0034.wav

$BIN --version
$BIN --help | sed -n '140,152p'

# CLI por job (2 repeticiones)
for i in 1 2; do
  /usr/bin/time -f "wall=%e maxrss_kb=%M" \
    $BIN -m "$M" -f "$A" -l es -ojf -of /tmp/rep$i --threads 4
done

# Servidor 1 worker
$BIN --server --host 127.0.0.1 --port 18081 -m "$M" --threads 4 &
curl -s http://127.0.0.1:18081/health
for i in 1 2 3; do
  curl -s -o /dev/null -w "%{time_total}\n" -F file=@"$A" -F language=es \
    -F response_format=json http://127.0.0.1:18081/v1/audio/transcriptions
done

# Serialización: 2 peticiones largas concurrentes
for i in 1 2; do
  curl -s -o /dev/null -w "%{time_total}\n" -F file=@"$L" -F language=es \
    http://127.0.0.1:18081/v1/audio/transcriptions &
done; wait

# Desconexión: abortar a los 0,4 s y comprobar que el decode continúa
curl -s -o /dev/null -m 0.4 -F file=@"$L" -F language=es \
  http://127.0.0.1:18081/v1/audio/transcriptions
curl -s -o /dev/null -w "%{time_total}\n" -F file=@"$A" -F language=es \
  http://127.0.0.1:18081/v1/audio/transcriptions   # espera a la anterior

# Servidor 2 workers
$BIN --server --host 127.0.0.1 --port 18082 --server-workers 2 -m "$M" --threads 4 &
```

## 8. Qué queda sin verificar (`P`)

- `--transcript-mode clean` por petición en el servidor.
- Cancelación real dentro de un chunk (la documentación solo promete parar entre
  chunks; no hay endpoint de cancelación).
- Comportamiento bajo OOM y recuperación tras crash del servidor compartido.
- Calidad/RTF del servidor frente al CLI en el set técnico (no medido; solo un clip).
- `cohere_transcribe_rs` en este host: no se ha descargado ni ejecutado.
- Diferencias entre v0.8.57 (evaluada) y v0.8.58 (última release).

## Referencias

- `docs/m4_plan.md` §8 (investigación de motores persistentes).
- `docs/benchmarks/m4.md` M4-E02, M4-E06, M4-E07, M4-E09.
- `docs/architecture.md` §3, §5, §14 (garantías de cancelación y scheduler).
- `docs/research/inference_backends.md` §4 (CrispASR) y §5 (`cohere_transcribe_rs`).
- CrispASR: <https://github.com/CrispStrobe/CrispASR>,
  `docs/server.md`, `docs/concurrency.md`, `docs/bindings.md`;
  release v0.8.58: <https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.58>.
- `cohere_transcribe_rs`: <https://github.com/second-state/cohere_transcribe_rs>,
  release v2.0.0: <https://github.com/second-state/cohere_transcribe_rs/releases/tag/v2.0.0>.
- Modelo: <https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano> (Apache-2.0).
- vLLM modelos soportados: <https://docs.vllm.ai/en/latest/models/supported_models.html>
  (`CohereAsrV2ForConditionalGeneration`).
- whisper.cpp: <https://github.com/ggml-org/whisper.cpp> (`examples/server`).
- sherpa-onnx: <https://github.com/k2-fsa/sherpa-onnx>.
- llama.cpp: <https://github.com/ggml-org/llama.cpp>.
