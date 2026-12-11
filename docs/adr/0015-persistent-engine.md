# ADR 0015 — Motor de inferencia persistente: se mantiene el CLI y se registra el servidor de CrispASR como candidato

- **Estado:** Propuesto
- **Fecha:** 2026-12-10
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0004 (motores fuera de proceso), ADR 0010/`docs/m1_closure.md`
  (traslado de cancelación a M2), `docs/architecture.md` §5 y §14, `docs/m4_plan.md`
  §8, `docs/benchmarks/m4.md` (M4-E02/E06/E07), `docs/research/inference_backends.md`
  §4–5, `docs/research/crispasr_persistent.md` (evidencia de esta decisión)

## Contexto

El motor actual es CrispASR v0.8.57 invocado como CLI por job. Cada job arranca un
proceso nuevo que vuelve a cargar el GGUF (~0,45–0,6 GB en Nano Q4_K). M4-E02 midió
200 ejecuciones (S1, método corregido): 325,50 s de pared frente a 192,31 s de motor;
**133,19 s (40,9 %)** del tiempo de pared no fue inferencia (S2: 38,0 %). La medición puntual de M4.5 confirma 0,51–0,59 s
de sobrecoste por job en un clip de 6,24 s (pared 1,04–1,16 s, motor 0,53–0,57 s).

La pregunta de M4.5 era si existe un motor persistente compatible. **Sí existe**, y
el dato previo de M4-E07 era incorrecto: `crispasr --help` de v0.8.57 incluye
`--server` («persistent model, POST /inference»), `--host`, `--port`,
`--server-workers`, `--api-keys`, `--ws-port` y `--wyoming-port`. El servidor se
ejecutó en este host y responde por `POST /v1/audio/transcriptions` (compatible
OpenAI) y `POST /inference`, con `/health`, `/progress`, `/load`, `/backends` y
`/v1/models`.

Las mediciones (detalle y comandos en `docs/research/crispasr_persistent.md`):

| Modo | Clip 6,24 s | Clip 26,64 s | RSS | Arranque |
|---|---:|---:|---:|---:|
| CLI por job | 1,04–1,16 s | — | ~590 MB pico | por job |
| Servidor, 1 worker | **0,45–0,46 s** | 1,83–2,11 s | 316 MB; 467 MB tras el primer job | ~0,47 s |
| Servidor, 2 workers | — | 2,82 / 2,90 s en paralelo | 898 MB | ~1,22 s |

La ganancia es real: eliminar la recarga ahorra hasta el 40,9 % del tiempo de pared
medido, y en un servicio permanente se amortiza desde el primer job (arranque 0,47 s
< recarga ahorrada 0,56 s). Sin embargo, el servidor **no** preserva hoy las garantías
que M2 exige:

1. **No hay cancelación por job.** No existe endpoint de cancelación. La desconexión
   del cliente solo se comprueba entre chunks largos: en la prueba, abortar a los
   0,4 s un clip de 26,64 s **no detuvo el decode** (terminó en 1,97 s) y la petición
   siguiente esperó 1,96 s. Con `--server-workers 1` todo se serializa por mutex.
2. **No hay timeout por job.** El timeout del cliente HTTP no interrumpe el decode; un
   job colgado ocupa el worker y bloquea la cola.
3. **La liberación de recursos cambia de semántica.** El modelo queda residente
   (~0,3–0,5 GB) y una cancelación no lo libera; el RSS en reposo deja de ser 0.
4. **Un fallo del servidor compartido afecta a todos los jobs** en vuelo y encolados.
5. **No hay `/metrics`**; solo `/health`, `/progress` y logs por petición.
6. **Paridad funcional pendiente:** `--transcript-mode clean` no figura en los campos
   documentados del servidor; no hay evidencia de que el modo `clean` del adaptador se
   pueda pedir por petición.

Adoptar el servidor ahora obligaría a rediseñar cancelación, timeouts, supervisión y
contabilidad de memoria a la vez que se cierra M4-A. Eso mezcla una optimización con
un cambio de garantías y no es aceptable sin evidencia propia.

## Decisión

1. **Se mantiene el CLI `crispasr-cli` como motor de producción de M4-A.** La
   aceptación provisional del CLI queda ratificada por este ADR; no se cambia el
   backend principal ni el valor por defecto.
2. **No se adopta ningún motor persistente en M4-A.** Un motor persistente solo se
   adopta con un ADR posterior y evidencia reproducible que demuestre mejora **y**
   conservación de las garantías de M2.
3. **Se registra el servidor HTTP de CrispASR (`--server`) como candidato principal.**
   Es el mismo binario, los mismos GGUF y la misma implementación ya validada; no
   requiere dependencias nuevas ni escribir un servidor de inferencia.
4. **No se escribe un servidor de inferencia desde cero** en M4-A. Si el candidato no
   cumple las garantías, la decisión sigue siendo CLI.
5. **Se registran como candidatos secundarios, sin adopción:**
   - `second-state/cohere_transcribe_rs` (Apache-2.0, servidor OpenAI, v2.0.0):
     misma arquitectura pero otros pesos (`safetensors` + libtorch), ~4 GB de RAM en
     Nano y sin validación propia en este host.
   - `vLLM` con `CohereAsrV2ForConditionalGeneration`: solo GPU; pertenece a M4-B y
     está bloqueado por hardware.
   - Bindings C-ABI de CrispASR (sesión con modelo residente): misma capacidad que el
     servidor, pero introduce el motor en proceso y choca con ADR 0004.
6. **Cualquier evaluación futura fija versión y fingerprint.** El binario probado es
   v0.8.57 (git 328e046a); la última release es v0.8.58 (2026-12-09). No se mezclan
   versiones en una comparación.

### Garantías que un motor persistente debe conservar

Un futuro adaptador persistente debe demostrar, con tests y medición:

1. **Cancelación con cota:** cancelar un job activo libera el worker en ≤ 1 chunk
   (30 s de audio por defecto) o ≤ 2 s si se implementa abort real; no bloquea jobs
   posteriores; no deja procesos ni ficheros huérfanos.
2. **Timeout por job:** al superar `VOXMANCER_CRISPASR_TIMEOUT_S`, el worker vuelve a
   aceptar trabajo y el servicio queda sano; se mide el tiempo de recuperación.
3. **Liberación de recursos:** presupuesto de RAM por worker, aborto si la memoria
   disponible cae del umbral operativo y contabilidad explícita del RSS residente.
4. **Observabilidad:** las métricas de fase siguen existiendo; `load_time_s` se
   distingue de `cold_start_s` y no se presenta el RSS residente como consumo por job.
5. **Aislamiento de fallos:** un crash/OOM del motor no corrompe la cola ni la base de
   datos, y los jobs afectados se recuperan según la máquina de estados de M2.
6. **Equidad y concurrencia:** la cola no puede quedar bloqueada por un job; si se usan
   N workers, el coste de memoria (N copias) se declara y se mide.
7. **Paridad funcional:** texto, idioma, `clean`/`verbatim`, timestamps de palabra y
   códigos de error idénticos al CLI en los mismos clips.
8. **Sin regresión de calidad:** WER/CER dentro del IC pareado de M4-E02/E05.

### Qué reabre la decisión

La decisión se revisa si se cumple **todo** lo siguiente:

- Existe un adaptador `crispasr-server` detrás del protocolo `Transcriber`, sin
  cambios en el adaptador CLI ni en la API.
- Un M4-E07 formal (manifiesto + fingerprint, clips cortos y largos, concurrencia 1/2,
  IC bootstrap pareado) muestra mejora de latencia o throughput con IC que excluya 0.
- Las garantías 1–8 están cubiertas por tests y por un soak tipo M4-E09, sin
  crecimiento no acotado ni fugas de workers.
- El propietario aprueba el cambio de backend por defecto en un ADR posterior.

Si falla cualquiera de las garantías 1–4, no se adopta.

## Consecuencias

### Positivas

- Se preservan sin cambios las garantías de cancelación, timeout, aislamiento y
  recuperación ya verificadas en M2 y M4-E09.
- No se añaden dependencias, procesos supervisados ni configuración nueva en M4-A.
- La ganancia potencial queda cuantificada (~39 % del tiempo de pared en clips cortos)
  y el candidato está identificado, con plan y criterios de aceptación.
- Se corrige un dato falso del informe M4 sin ocultarlo.

### Negativas

- Se renuncia, por ahora, a ~0,55 s por job en clips cortos y a la separación explícita
  de `load_time_s`.
- La latencia por job seguirá incluyendo arranque y carga mientras dure M4-A.
- El informe M4 y `docs/architecture.md` §13.1 contienen una afirmación incorrecta que
  debe corregirse en la revisión del orquestador (fuera del alcance de este ADR).

### Neutras

- El servidor de CrispASR sigue siendo una capacidad del mismo binario: no hay deuda
  de integración, solo de adaptación y validación.
- `cohere_transcribe_rs` y `vLLM` quedan registrados como alternativas, no como
  compromisos.

## Alternativas consideradas

- **Adoptar el servidor de CrispASR ahora.** Gana ~40 % en clips cortos, pero rompe la
  cancelación y el timeout por job y no tiene métricas; se pospone tras la puerta de
  evaluación.
- **Escribir un servidor de inferencia propio.** Duplicaría el motor y la superficie de
  fallos; prohibido por el alcance de M4-A.
- **Usar los bindings C-ABI de CrispASR en proceso.** Mantiene los pesos residentes,
  pero acopla el motor al proceso de la API (OOM/crash tumban el servicio) y contradice
  ADR 0004; una sesión solo admite una inferencia a la vez.
- **Migrar a `cohere_transcribe_rs`.** Servidor OpenAI y misma arquitectura, pero otros
  pesos, ~4 GB de RAM en Nano, backend libtorch y ninguna medición propia.
- **Esperar a vLLM/GPU.** No aplica a M4-A: no hay GPU y M4-B está bloqueado.
- **Mantener el CLI sin investigar.** Se descarta: ya hay evidencia de que el servidor
  existe y de que la recarga es ~39 % del tiempo de pared; ignorarlo sería peor.

## Verificación

- [x] Binario instalado verificado (`--version`, `--help`, `strings`, servidor real).
- [x] Recarga por job cuantificada con M4-E02 y dos repeticiones locales.
- [x] Servidor probado: `/health`, `/v1/audio/transcriptions`, serialización,
      desconexión de cliente y `--server-workers 2`.
- [x] Garantías de M2 inventariadas y contrastadas con el comportamiento observado.
- [ ] Corrección de `docs/benchmarks/m4.md` M4-E07 y `docs/architecture.md` §13.1
      (orquestador).
- [ ] Adaptador `crispasr-server` y M4-E07 formal (trabajo futuro, si se aprueba).
- [ ] Aprobación del propietario para cambiar el backend por defecto.

## Referencias

- `docs/research/crispasr_persistent.md` — evidencia, comandos y comparativa.
- `docs/research/inference_backends.md` §4–5.
- `docs/m4_plan.md` §8; `docs/benchmarks/m4.md` M4-E02/E06/E07/E09.
- `docs/architecture.md` §5 (protocolo), §14 (cancelación y scheduler).
- `docs/adr/0004-inference-strategy.md`, `docs/adr/0010-m1-closure.md`.
- CrispASR: <https://github.com/CrispStrobe/CrispASR> (`docs/server.md`,
  `docs/concurrency.md`), release v0.8.58.
- `cohere_transcribe_rs`: <https://github.com/second-state/cohere_transcribe_rs>.
- vLLM modelos soportados: <https://docs.vllm.ai/en/latest/models/supported_models.html>.
