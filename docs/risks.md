# Registro de riesgos

Estado: `M0`. Probabilidad e impacto en escala `A` (alto), `M` (medio), `B` (bajo).
Cada riesgo tiene una señal de activación y una mitigación concreta. Se revisa al
cerrar cada hito y cuando cambie una versión de motor, driver o modelo.

## 1. Resumen

| ID | Riesgo | Prob. | Impacto | Hito afectado |
|---|---|---|---|---|
| R-01 | Deriva de API del modelo recién publicado | M | M | M1–M2 |
| R-02 | vLLM/Cohere solo validado en NVIDIA; ROCm sin confirmar | A | A | M1, M4 |
| R-03 | Intel Arc sin ruta validada para este modelo | A | M | M1, M4 |
| R-04 | Dependencia de CrispASR (proyecto joven) | M | A | M1–M7 |
| R-05 | Port Rust joven y con 13 GB de RAM para 2B | M | M | M1 |
| R-06 | Pérdida de calidad por cuantización (Q4_K) | M | M | M1 |
| R-07 | Fronteras de chunk de 35 s | M | M | M1–M2 |
| R-08 | Expectativas de streaming que el modelo no cumple | A | M | M5 |
| R-09 | Precisión de timestamps en español no medida | A | M | M1–M4 |
| R-10 | Detección de idioma sin etiqueta y peor en clips cortos | A | B | M1–M2 |
| R-11 | Alucinación en audio no vocal | M | M | M2–M5 |
| R-12 | Contención de VRAM con GPUs compartidas | A | A | M1–M7 |
| R-13 | RAM del host insuficiente con 2B en CPU | M | M | M1 |
| R-14 | Dominio técnico español sin datos | A | A | M4 |
| R-15 | Licencias de códecs, datasets y componentes futuros | M | M | M2–M7 |
| R-16 | Fuga de datos por logs o temporales | B | A | M2–M7 |
| R-17 | Benchmark no representativo o contaminado | M | A | M1–M4 |
| R-18 | SQLite como cuello de botella | B | M | M2–M6 |
| R-19 | Presupuesto eléctrico/térmico con dos GPUs | M | M | M7 |
| R-20 | Actualizaciones de driver rompen reproducibilidad | M | M | M1–M7 |
| R-21 | Cadena de suministro de imágenes y modelos | B | A | M2–M7 |
| R-22 | El 422 estricto rompe clientes existentes (LiteLLM) | M | M | M2 |
| R-23 | El host de ejecución no es el host objetivo (sin GPU, 11 GiB) | A | A | M1–M4 |
| R-24 | El RSS de inferencia de la API no mide el árbol real | M | M | M4–M7 |
| R-25 | Corpus técnico natural sin validación humana | A | A | M4 |
| R-31 | Falsos positivos del VAD generan segmentos vacíos | M | M | M5–M7 |
| R-32 | El presupuesto global infrautiliza motores con carga mixta | B | M | M5–M7 |
| R-33 | Diarización mal atribuida y leída como identidad | A | M | M6–M7 |
| R-34 | El LLM inventa responsables, fechas o decisiones | A | A | M6–M7 |
| R-35 | Salida de transcripciones a un endpoint remoto | M | A | M6–M7 |
| R-36 | Desbordamiento de contexto o pérdida en el troceo | M | M | M6 |
| R-37 | Prioridades provocan starvation o inversión de orden | B | M | M6 |
| R-38 | FTS5 no disponible o índice desincronizado | M | M | M6 |
| R-39 | Plantillas malformadas o inyección en HTML | B | M | M6 |

## 2. Detalle

### R-31 — Falsos positivos del VAD generan segmentos vacíos

**Descripción.** El VAD de energía puede abrir un segmento por ruido, voz lejana o
conversación cruzada. El motor devuelve texto vacío y el segmento se pierde; en el
replay de 10 min ocurrió 8 veces de 99.

**Señal.** Aumento de `voxmancer_live_segments_total{outcome="empty"}` o de
`empty_segment` en una sesión.

**Mitigación.** El contrato marca la sesión `completed_incomplete` y emite
`segment_dropped`; nunca se finge texto. Se añadió revisión local
(`tools/bench/review_live_empties.py`) y un adaptador Silero opcional. No se
reclasifican los vacíos como silencio ni se elige Silero solo por reducir el conteo;
hay que comprobar que no elimina voz inteligible.

### R-32 — Infrautilización del presupuesto global con varios motores

**Descripción.** Adquirir el semáforo global antes del de motor puede retener un slot
global mientras se espera a un motor ocupado y dejar otro motor ocioso.

**Señal.** Baja utilización por motor con límite global alcanzado y colas en motores
libres.

**Mitigación.** Se mantiene el orden actual porque respeta el límite global y no tiene
deadlock; se registra como deuda D-08 y se medirá antes de rediseñar.

### R-01 — Deriva de API del modelo recién publicado

**Descripción.** El modelo se publicó el 2026-12-07 y su integración en Transformers
es nueva. La API (`apply_transcription_request`, `align_word_timestamps`, caché,
opciones del feature extractor) puede cambiar entre versiones menores. El repositorio
vLLM del modelo usa una imagen etiquetada por modelo, no por versión semántica.

**Señal.** Un `pip install -U` o un cambio de imagen rompe tests de contrato o cambia
textos/tiempos.

**Mitigación.** Fijar `transformers==5.27.0`; fijar la imagen de vLLM por digest;
tests de contrato que detecten cambios; registrar la versión en cada resultado.

### R-02 — vLLM/Cohere solo validado en NVIDIA

**Descripción.** La imagen `vllm/vllm-openai:cohere-asr-v2` está construida para CUDA,
usa kernels C, CUDA graphs y flags de compilación específicos. vLLM soporta ROCm
(gfx1201 incluido), pero no hay evidencia publicada de esta arquitectura en ROCm.

**Señal.** El motor no arranca, falla la compilación de kernels, o produce tokens
distintos en ROCm.

**Mitigación.** M1 con timebox para probar ROCm **cuando la R9700 esté disponible**
(hardware futuro); si falla, el camino GPU queda en Vulkan (CrispASR) o en espera. No
prometer GPU AMD hasta validarla. Plan B: CrispASR Vulkan o transformers ROCm. M1 se
ejecuta en CPU y no depende de esta validación.

### R-03 — Intel Arc sin ruta validada

**Descripción.** vLLM XPU está descrito como soporte básico y hay reportes de terceros
de que no arranca en B50. CrispASR soporta Vulkan/SYCL, pero no hay validación de
`cohere_v2` en Xe2. 16 GB limitan el 2B.

**Señal.** Fallo de inicialización, caída a CPU, o RTF peor que CPU.

**Mitigación.** Tratar Arc como hardware experimental; probar solo cuando esté
disponible y sin comprometer el avance (Fase B); documentar el resultado. No es
requisito del MVP.

### R-04 — Dependencia de CrispASR

**Descripción.** CrispASR es un fork joven (creado 2026-03) con un mantenedor
principal. Es la vía GGUF/CPU y el servidor OpenAI más directo. Si el proyecto se
estanca, Voxmancer hereda el mantenimiento de un runtime C++.

**Señal.** Issues sin respuesta, releases espaciadas, regresiones en `cohere_v2`.

**Mitigación.** Licencia MIT permite fork; fijar versión y binario con SHA; tests de
paridad contra transformers; mantener el adaptador aislado para poder sustituirlo por
el port Rust o por transformers. No se contribuye upstream sin autorización.

### R-05 — Port Rust joven y RAM del 2B

**Descripción.** `cohere_transcribe_rs` tiene ~120 estrellas y un mantenedor principal.
En Linux solo soporta CPU con libtorch; el 2B requiere ~13 GB de RSS porque expande a
f32. Es rápido, pero no es un componente maduro.

**Señal.** Falta de releases, bugs de paridad, OOM en el host de 32 GB.

**Mitigación.** Usarlo como candidato a comparar, no como dependencia por defecto. Si
gana en M1, aislarlo como proceso y fijar versión/commit.

### R-06 — Pérdida de calidad por cuantización

**Descripción.** En el set de paridad del autor, Nano Q4_K coincide en 31/58
transcripciones y Q8_0 en 55/58. El set es pequeño y no es nuestro dominio, pero la
señal es clara: Q4_K puede cambiar texto.

**Señal.** WER en español técnico peor con Q4_K que con Q8_0 más allá del IC.

**Mitigación.** Q8_0 por defecto; Q4_K solo si el benchmark muestra que el WER es
aceptable y la memoria lo exige. Reportar siempre la quantización.

### R-07 — Fronteras de chunk de 35 s

**Descripción.** El modelo trocea a 30–35 s en un punto silencioso. En habla continua
puede cortar o duplicar palabras; el comportamiento exacto depende del motor.

**Señal.** Repeticiones o palabras perdidas en las fronteras de un audio de 30 min.

**Mitigación.** Test específico con pausa justo en la frontera; revisar manualmente;
si hay pérdidas, evaluar solapamiento (`overlap_chunk_second`) o post-proceso de
deduplicación, sin inventar streaming.

### R-08 — Expectativas de streaming

**Descripción.** El modelo no tiene streaming nativo. Un usuario o integrador puede
asumir lo contrario porque la UI muestre texto "en vivo".

**Señal.** La UI muestra parciales como si fueran definitivos; la API promete
`stream=true` para este modelo.

**Mitigación.** Etiquetar `native_streaming=false`; en M5, UI con "parcial" vs
"definitivo"; no habilitar `stream=true` en el endpoint OpenAI para este motor.
Documentarlo en la respuesta y en la web.

### R-09 — Precisión de timestamps en español

**Descripción.** La evaluación de timestamps de Cohere cubre en/fr/nl. En español no
hay cifra publicada. Además, vLLM sirve 80 ms y CrispASR/transformers 10 ms.

**Señal.** Desalineación visible en subtítulos o en la reproducción sincronizada.

**Mitigación.** Medir paridad y, si es posible, precisión con un set alineado
manualmente; por defecto usar el motor de 10 ms si los timestamps importan; documentar
la resolución real en la API.

### R-10 — Idioma detectado no observable

**Descripción.** Con `language=auto`, el modelo no devuelve la etiqueta. En clips < 4 s
el WER sube. Una UI que muestre "idioma: auto" sin más es confusa.

**Mitigación.** `detected=null` explícito; recomendar idioma en clips cortos; fusionar
segmentos VAD < 4 s en M5; opcionalmente, detector externo (con su propia licencia).

### R-11 — Alucinación en audio no vocal

**Descripción.** Aunque HushBench da 0,00 %/0,61 % (vendor), el fallo existe en otros
modelos y puede aparecer con música o ruido. El modelo no tiene VAD interno en el
pipeline de Voxmancer.

**Mitigación.** VAD opcional en M2/M5; tests con clips de silencio/música; no confiar
en el modelo para decidir si hay habla.

### R-12 — Contención de VRAM

**Descripción.** Las GPUs se comparten. Los flags de Cohere (`--gpu-memory-utilization
0.9`) reservan ~28,8 GB de 32 GB y pueden dejar sin memoria a otros servicios o al
escritorio.

**Señal.** OOM en otro servicio, o el motor no arranca tras un cambio de carga.

**Mitigación.** Presupuesto explícito, `--max-num-seqs` bajo, arranque bajo demanda,
monitorizar VRAM, documentar el impacto. Nunca cambiar la configuración global de la
GPU.

### R-13 — RAM del host con 2B en CPU

**Descripción.** 32 GB compartidos: Rust 2B ~13 GB, CrispASR 2B Q8 ~2,7 GB, PyTorch 2B
puede superar 10 GB. Varios modelos residentes no caben.

**Mitigación.** Un solo modelo CPU residente (Nano); 2B en GPU o bajo demanda; medir
RSS antes de declarar una configuración soportada.

### R-14 — Dominio técnico español sin datos

**Descripción.** FLEURS `es` es lectura general. No hay un benchmark público de jerga
IT en español. Sin datos propios, la calidad real en el caso de uso principal es
desconocida.

**Señal.** El usuario corrige siglas y nombres de producto con frecuencia.

**Mitigación.** Construir el set técnico (§4.2 del protocolo) con licencia clara;
reportar `term_recall`; considerar glosario/posproceso, no prompts inexistentes.

### R-15 — Licencias

**Descripción.** Riesgos concretos: builds de ffmpeg GPL vs LGPL y patentes de
MP3/AAC; datasets con licencias distintas (FLEURS CC-BY-4.0, Common Voice CC0, AMI
CC-BY-4.0, MUSAN CC-BY-4.0, CHiME-6 restrictiva); diarización futura (pyannote);
voces TTS para tests.

**Mitigación.** Inventario de licencias en CI (M2/M7); usar ffmpeg del sistema o build
LGPL; no redistribuir datasets; revisar cada componente antes de añadirlo.

### R-16 — Fuga de datos

**Descripción.** Logs con rutas o texto, temporales que sobreviven a un crash, backups
sin cifrar, exposición en LAN sin auth.

**Mitigación.** Política de logging sin contenido, tests que inspeccionan logs,
limpieza por TTL y al arrancar, bind local por defecto, API key obligatoria fuera de
loopback, CORS explícito.

### R-17 — Benchmark no representativo

**Descripción.** Host compartido, poca `n`, dominio de lectura, comparar motores
distintos al comparar modelos, elegir la métrica después de ver resultados.

**Mitigación.** Protocolo congelado antes de medir; fingerprint; repeticiones e
intercalado; IC; incluir fallos; set técnico propio; revisión por el propietario.

### R-18 — SQLite como cuello de botella

**Descripción.** Un escritor; jobs largos con eventos frecuentes pueden bloquear.

**Mitigación.** WAL, escrituras cortas, eventos por lotes, retención acotada; medir en
M4; migrar a PostgreSQL solo con evidencia.

### R-19 — Presupuesto eléctrico y térmico

**Descripción.** R9700 300 W + B50 70 W + CPU ~162 W. La PSU mínima de la R9700 es 750 W
y con dos GPUs hay que verificar la fuente y la ventilación.

**Mitigación.** Documentar requisitos de PSU y airflow; medir potencia; permitir apagar
el motor GPU; no asumir que ambas GPUs están disponibles a la vez.

### R-20 — Actualizaciones que rompen la reproducibilidad

**Descripción.** ROCm, oneAPI, drivers y motores cambian con frecuencia. Un benchmark
deja de ser comparable tras una actualización.

**Mitigación.** Registrar versiones; no actualizar el sistema sin autorización; repetir
el benchmark tras un cambio; mantener entornos aislados/contenedores.

### R-21 — Cadena de suministro

**Descripción.** Descargar modelos de Hugging Face sin fijar revisión, imágenes sin
digest, `--trust-remote-code` en vLLM.

**Mitigación.** Fijar `revision` y `sha256`; imágenes por digest; `trust_remote_code`
solo con repos oficiales y revisión; verificar hashes en la descarga.

### R-22 — El 422 estricto rompe clientes existentes

**Descripción.** El contrato aprobado (ADR 0005) rechaza con 422 `prompt` y `hotwords`
no vacíos. Muchos clientes envían un `prompt` por costumbre, aunque esté vacío o sea
genérico; LiteLLM puede transformar o reintentar el error.

**Señal.** Un cliente que antes "funcionaba" (ignorando el campo) ahora falla; LiteLLM
reintenta en bucle o convierte el 422 en otro código.

**Mitigación.** Aceptar vacíos/defaults; documentar las diferencias; tests de contrato
con el cliente OpenAI y con LiteLLM; mensajes de error que expliquen exactamente qué
campo sobra. No convertir el 422 en 200 para "arreglarlo".

### R-23 — El host de ejecución no es el host objetivo

**Descripción.** El host donde se ejecuta M1 (2026-12-08) es un Ryzen 7 7730U con 11 GiB
de RAM y GPU integrada, sin ROCm. El host objetivo (9900X, 32 GB, R9700, B50) es
hardware futuro. Las cifras de RTF/RSS de M1 no representan el rendimiento objetivo.

**Señal.** Conclusiones de rendimiento extrapoladas sin repetir en el host objetivo.

**Mitigación.** Etiquetar cada resultado con el host real; no presentar M1 como
validación del 9900X/R9700; repetir el benchmark en Fase B cuando el hardware esté
disponible; mantener las metas de `docs/requirements.md` referidas al host objetivo.

### R-24 — El RSS de inferencia de la API no mide el árbol real

**Descripción.** La primera versión de `inference_rss_bytes` se comparaba contra todos
los descendientes de la API, incluidos `ffmpeg`/`ffprobe` transitorios, y fallaba en
7–49 %. Se separó en `inference_rss_bytes` (motor), `pipeline_rss_bytes`
(descendientes), `ffmpeg_rss_bytes` y `process_rss_bytes` (API); el observador compara
el mismo conjunto y descarta ventanas con transición >5 %.

**Señal.** Volver a mezclar conjuntos o presentar `ffmpeg` no disponible como 0.

**Mitigación.** Mantener la comparación por conjunto; usar el muestreador por
ejecución de M4-R02 para benchmarks; `ffmpeg` se reporta `unavailable` si su vida es
menor que la ventana. Resultado actual: 13/13 métricas de tolerancia pasan.

### R-25 — Corpus técnico natural sin validación humana

**Descripción.** El corpus natural de 60 clips CC0 tiene referencias humanas de Common
Voice, pero Voxmancer no las ha re-escuchado. Además son frases de 4–14 s, no
conversación espontánea IT de 20–60 s.

**Señal.** Presentar WER/`term_recall` de ese corpus como calidad oficial o cerrar
Q-14 sin revisión.

**Mitigación.** Etiquetar `pending_human_validation`; no usarlo como oro; validación del
propietario con `tools/datasets/review_natural_tech.py`. Se añadió un conjunto de
conversación real (30 extractos, CC BY-SA 4.0) pero sus referencias son borradores de
ASR (`pending_human_validation_model_draft`); tampoco es oro.

### R-26 — La latencia live no cumple tiempo real en CPU

**Descripción.** Cada segmento es una llamada completa al CLI de CrispASR, con carga
de pesos incluida. Un segmento largo o un host lento puede tardar más que el audio
que representa; el buffer se llena y el sistema rechaza frames.

**Mitigación.** Backpressure explícito (`buffer_overflow`), `overloaded` si persiste,
límites de 30 s de buffer y 25 s de segmento, perfiles Nano y medición de latencia;
no se usan colas ilimitadas. La prioridad interactiva y el motor persistente quedan
para M5.6/M7 con garantías equivalentes.

### R-27 — Los parciales duplican carga y pueden llegar tarde

**Descripción.** Cada parcial redecodifica el audio acumulado del segmento. En CPU
puede competir con los finales y con jobs por archivo.

**Mitigación.** Un solo parcial en vuelo por sesión, intervalo configurable (1,2 s),
mínimo de 1 s de audio, descarte de resultados obsoletos y opción `partials=false`.
Se mide `live_partials_total`, `live_first_partial_seconds` y el RTF sostenido.

### R-28 — El corte por máximo de segmento parte palabras

**Descripción.** A los 25 s se cierra el segmento sin solapamiento para no duplicar
texto; una palabra puede quedar partida entre dos segmentos.

**Mitigación.** Se documenta; se mide la frecuencia en la validación. El solapamiento
con deduplicación se evalúa en M6, no se improvisa en M5.

### R-29 — Captura de audio del sistema no universal

**Descripción.** `getDisplayMedia` no captura audio del sistema en todos los
navegadores y sistemas operativos; en Linux depende de PipeWire/PulseAudio y del
navegador.

**Mitigación.** Se etiqueta como experimental; si no hay pista de audio se informa y
se detiene. El micrófono es la vía soportada. Un cliente Linux nativo con
PipeWire/PulseAudio queda como evolución.

### R-30 — Tickets y audio en tránsito

**Descripción.** El WebSocket transporta audio y un ticket efímero; sin TLS, un proxy
o la red local pueden verlos. Un ticket filtrado permite abrir una sesión durante su
TTL.

**Mitigación.** Ticket de un solo uso, TTL de 30 s, `Origin` validado, ticket en el
primer mensaje (no en la URL), TLS obligatorio en red mediante proxy y logs sin
ticket, audio ni transcripciones. La app escucha en loopback por defecto.

### R-33 — Diarización mal atribuida y leída como identidad

**Descripción.** Un backend de diarización puede confundir hablantes, sobre todo con
solapamiento, ruido o voces parecidas. Si la UI presenta `S1` como «Ana», el error
deja de ser estadístico y se convierte en una atribución personal falsa.

**Señal.** DER alto, segmentos con hablante cambiado en la revisión, o cualquier
nombre propio asociado a una etiqueta.

**Mitigación.** Etiquetas `S1..Sn`, `confidence`/`null`, aviso de que son clústeres,
DER y confusión medidos y publicados con el caso peor; nunca se guardan nombres,
embeddings ni identificadores biométricos. El texto y los tiempos del ASR no se
tocan, de modo que la diarización es siempre reversible.

### R-34 — El LLM inventa responsables, fechas o decisiones

**Descripción.** Un modelo generativo puede completar un acta con datos plausibles no
dichos en la reunión. Es el riesgo más grave de M6 porque produce documentos que
parecen fiables.

**Señal.** Elementos sin cita, citas que no contienen el dato, fechas o responsables
que el usuario no reconoce.

**Mitigación.** Esquema cerrado, citas obligatorias, `owner`/`due_date` nulos si no
constan, validación de que la cita existe y de que el segmento contiene el dato
(con aviso, no corrección silenciosa), temperature 0 por defecto y evaluación con
referencias humanas. El resultado se etiqueta como derivado, no como acta oficial.

### R-35 — Salida de transcripciones a un endpoint remoto

**Descripción.** Configurar el LLM contra un endpoint de Internet envía texto
potencialmente sensible fuera del host. Un error de configuración puede hacerlo sin
que el usuario lo note.

**Señal.** `base_url` no loopback con `LLM_ALLOW_REMOTE=false`; tráfico saliente
durante un análisis; claves en logs.

**Mitigación.** Integración desactivada por defecto, loopback por defecto,
`LLM_ALLOW_REMOTE=true` explícito, autorización registrada en el artefacto, clave
solo por entorno y logs sin prompts ni contenido. Test que verifica que sin permiso
no se abre conexión.

### R-36 — Desbordamiento de contexto o pérdida en el troceo

**Descripción.** Una transcripción larga no cabe en el contexto; un corte mal elegido
pierde una decisión o duplica una tarea entre bloques.

**Mitigación.** Segmentación por pausas/hablante/longitud sin cortar palabras,
presupuesto con margen, consolidación jerárquica, deduplicación de elementos exactos y
advertencia cuando el número de bloques o la profundidad superan el límite. Se mide
con transcripciones largas sintéticas y reales.

### R-37 — Prioridades provocan starvation o inversión de orden

**Descripción.** Una cola de prioridad mal implementada puede dejar jobs de prioridad
baja sin ejecutar o romper el FIFO dentro de la misma prioridad.

**Mitigación.** Prioridad acotada, FIFO por prioridad, sin preempción, reconstrucción
determinista al arrancar, métricas de espera por prioridad y tests de orden y de
recuperación.

### R-38 — FTS5 no disponible o índice desincronizado

**Descripción.** Algunos SQLite no compilan FTS5 o los triggers se desincronizan tras
una edición o una restauración.

**Mitigación.** Detección al arrancar con degradación `LIKE` declarada, triggers en
alta/edición/borrado, comando de reconstrucción, tests de migración en base vacía y
base M5, y aviso en `/api/v1/system`.

### R-39 — Plantillas malformadas o inyección en HTML

**Descripción.** Una plantilla personalizada podría incluir secciones desconocidas,
HTML sin escapar o contenido que rompa la exportación.

**Mitigación.** Esquema JSON cerrado de secciones y opciones, sin ejecución ni
expresiones, escape estricto en HTML, validación al crear la plantilla y tests con
`<script>` y comillas.

## 3. Revisión

- En cada cierre de hito se actualiza probabilidad/impacto y se añaden riesgos nuevos.
- Un riesgo con impacto `A` y probabilidad `A` bloquea el hito hasta tener mitigación
  acordada (R-02, R-12 hoy).
- Los riesgos aceptados se documentan con su justificación; no se eliminan del
  registro.
