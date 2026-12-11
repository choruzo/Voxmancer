# Preguntas abiertas y decisiones pendientes

Estado: **M0 cerrado (2026-12-08)**. Q-01 a Q-06 están resueltas por el propietario y
registradas en ADR. Q-07 a Q-15 se resuelven durante M1–M4 con evidencia experimental.

## Decisiones resueltas

| ID | Decisión | Registro |
|---|---|---|
| Q-01 | Documentación interna en español; README/código/API en inglés | ADR 0002 |
| Q-02 | M1: CrispASR + Nano Q8_0 y Transformers de referencia; vLLM timeboxed; Rust experimental | ADR 0002, ADR 0004 |
| Q-03 | Stack aprobado (Python 3.12, FastAPI, SQLite, React…) | ADR 0002, ADR 0003 |
| Q-04 | ROCm/vLLM primero; Vulkan como alternativa; GPU no bloqueante | ADR 0002, ADR 0004 |
| Q-05 | Intel Arc fuera del soporte obligatorio; pruebas exploratorias permitidas | ADR 0002 |
| Q-06 | Contrato OpenAI estricto: 422 para capacidades no soportadas | ADR 0002, ADR 0005 |
| Q-08 | Retención: audio 24 h, transcripciones 30 d, artefactos 7 d, temporales al terminar | ADR 0007 |
| Q-09 | API keys Argon2id con scopes; sin auth solo en loopback | ADR 0008 |
| Q-10 | Límites: 1 GB / 4 h, streaming, limpieza y admisión | ADR 0009 |

Cada sección conserva el contexto y las opciones originales para trazabilidad; la
decisión está al final de cada una.

## Bloqueantes de M1 (resueltas)

### Q-01 — Idioma de la documentación

**Contexto.** El brief y los requisitos están en español; el README existente estaba en
inglés y el proyecto es open source.

**Opciones.**
- A: Documentos de producto en español; README y código en inglés (recomendada).
- B: Todo en inglés.
- C: Todo en español.

**Recomendación.** A. Es lo que ya aplican estos documentos: README público en inglés,
`docs/` en español, identificadores y mensajes de API en inglés. Si el proyecto se
abre a contribuidores internacionales, se traducen los documentos clave (README,
architecture, requirements) sin duplicar el resto.

**Resuelta (2026-12-08).** Se aprueba A. Documentación interna en español; README
público, código, identificadores y mensajes de API en inglés. Ver ADR 0002.

**Bloquea:** nada (resuelta).

### Q-02 — Alcance exacto de M1

**Contexto.** Hay tres motores viables en CPU (CrispASR, Rust, transformers) y uno en
GPU (vLLM). Implementar los cuatro en M1 duplica el trabajo.

**Opciones.**
- A: CrispASR (Nano Q8_0) + referencia transformers; vLLM timeboxed 2 días;
  Rust solo si sobra tiempo (recomendada).
- B: Solo CrispASR (mínimo).
- C: CrispASR + Rust + vLLM (máximo).

**Recomendación.** A. Dos adaptadores reales justifican la abstracción; el port Rust se
mide con su propio CLI sin integrarlo, y vLLM se evalúa sin bloquear.

**Resuelta (2026-12-08).** Se aprueba A. CrispASR + Nano Q8_0 como candidato
principal; Transformers como referencia; vLLM con esfuerzo limitado; Rust
experimental sin bloquear M1. Ver ADR 0002 y ADR 0004.

**Bloquea:** M1 (resuelta).

### Q-03 — Stack tecnológico del MVP

**Contexto.** Propuesta: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 + Alembic,
SQLite WAL, httpx, `prometheus-client`, `ffmpeg` del sistema; frontend React +
TypeScript + Vite.

**Opciones.**
- A: Aprobar la propuesta (recomendada).
- B: Cambiar el backend a Go/Rust.
- C: Cambiar SQLite por PostgreSQL.
- D: Cambiar el frontend.

**Recomendación.** A. El backend es I/O bound, el ecosistema ASR es Python, y SQLite es
suficiente para un host. Go/Rust añadirían un segundo lenguaje sin resolver el problema
real (inferencia). PostgreSQL no aporta hasta M6.

**Resuelta (2026-12-08).** Se aprueba A con la política de dependencias: no incorporar
bibliotecas antes de que el hito las necesite. Ver ADR 0002 y ADR 0003.

**Bloquea:** M1 (scaffolding) y M2 (resuelta).

### Q-04 — Prioridad GPU: ROCm o Vulkan

**Contexto.** Para el 2B: vLLM en ROCm es la vía de máximo rendimiento, pero la imagen
de Cohere es CUDA. CrispASR en Vulkan es portátil y ya soporta 10 ms, pero sin
validación en R9700.

**Opciones.**
- A: Probar ROCm/vLLM primero; Vulkan como plan B (recomendada).
- B: Vulkan primero.
- C: Solo CPU en M1; GPU en M2/M4.

**Recomendación.** A, con timebox y criterio de abandono claros. Si ROCm no arranca en
2 días, se documenta y se pasa a Vulkan; no se retrasa M1.

**Resuelta (2026-12-08).** Se aprueba A. ROCm/vLLM primero con timebox; Vulkan es el
plan B; si hay bloqueos estructurales se documentan y se continúa. La GPU no bloquea
los criterios obligatorios de M1. **La R9700 es hardware futuro**: la prioridad se
aplica cuando esté disponible; M1 se ejecuta solo en CPU. Ver ADR 0002 y ADR 0004.

**Bloquea:** AC-12 (deseable), no los AC obligatorios (resuelta).

### Q-05 — Soporte de Intel Arc en el MVP

**Contexto.** 16 GB, 224 GB/s, sin ruta validada para este modelo; vLLM XPU parece no
arrancar en B50 según terceros.

**Opciones.**
- A: Fuera del MVP; solo documentación y prueba exploratoria (recomendada).
- B: Soporte de primera clase en M1.
- C: Ignorarla por completo.

**Recomendación.** A. El hardware está disponible, pero prometer soporte sin validación
viola la regla de evidencia. Se prueba si sobra tiempo y se documenta.

**Resuelta (2026-12-08).** Se aprueba A. Intel Arc queda fuera del soporte obligatorio
del MVP; se permiten pruebas exploratorias Vulkan/XPU si no comprometen el avance. Ver
ADR 0002.

**Bloquea:** nada de M1; afecta a M4/M7 (resuelta).

### Q-06 — Comportamiento del endpoint OpenAI con campos no soportados

**Contexto.** `prompt`, `temperature` y otros campos de Whisper no aplican al modelo.
Un cliente puede enviarlos esperando que funcionen.

**Opciones.**
- A: Aceptar y devolver `warnings` en `verbose_json`; 422 en `json` si el campo cambia
  el resultado esperado (recomendada, pero compleja).
- B: Ignorar en silencio (peligroso).
- C: 422 siempre que llegue un campo no soportado (estricto, rompe clientes).

**Resuelta (2026-12-08).** Se aprueba A con modificaciones explícitas:

- Rechazar con **HTTP 422** `prompt` y `hotwords` cuando tengan valores no vacíos y el
  backend no pueda respetarlos.
- Aceptar valores vacíos o equivalentes a los defaults cuando no alteren el resultado.
- Aceptar `temperature=0` cuando sea compatible con el comportamiento efectivo del
  motor; cualquier temperatura no soportada devuelve 422.
- Incluir advertencias en `verbose_json` cuando corresponda.
- No modificar la semántica de una petición en silencio.
- Documentar las diferencias con la API de OpenAI.
- Incorporar pruebas de compatibilidad con LiteLLM.

Detalle normativo completo en **ADR 0005**. La compatibilidad con clientes no se
consigue simulando capacidades que el modelo no posee.

**Bloquea:** M2 (contrato de API) (resuelta).

## Decisiones de producto

### Q-07 — Cuantización por defecto en CPU

**Opciones.** Q8_0 (calidad, 0,50 GB) / Q4_K (memoria y velocidad, 0,28 GB) / F16
(máxima paridad, 0,92 GB).

**Recomendación provisional (M1).** Q8_0 como valor por defecto hasta que el benchmark
de M1 demuestre que Q4_K no degrada el WER en español técnico. La decisión se registra
con datos, no por intuición.

**Evidencia M1 (2026-12-08, 3 clips FLEURS es para Q4_K; 5 para Q8_0):** Q4_K obtuvo el
mismo WER que Q8_0 en los 3 clips comparados (2,33 %), ~42 % menos RSS (585 MB frente
a 1 007 MB) y RTFx equivalente dentro del ruido. Q8_0, sobre 5 clips, da 4,62 %. La
muestra es pequeña, Q4_K no se extendió a los clips 4–5 y no cubre jerga IT; se
mantiene Q8_0 como default y Q4_K como candidato para el servicio permanente si M4 lo
confirma. Ver [docs/benchmarks/m1.md](benchmarks/m1.md).

**Evidencia M4 (2026-12-11, 40 FLEURS × 5 reps + 30 sintéticos × 3 + 60 naturales):**
Q4_K no es inferior en WER con el margen predeclarado de +0,5 pp en los tres conjuntos
(FLEURS +0,10 pp [0,00,0,32]; sintético −0,35 [−0,98,0,07]; natural +0,15 [0,00,0,47]) y
usa ~42 % menos RSS. La pérdida de `term_recall` es no inferior en el sintético
(−1,32 pp [−4,03,1,27]) pero **inconclusa en el natural** (+1,16 pp [0,00,3,92]).
**Decisión:** Q8_0 se mantiene como referencia y valor por defecto de calidad; Q4_K
queda disponible y recomendado cuando la RAM es el límite. No se declara equivalencia
global hasta validar el corpus natural. Perfiles y cuantización son ejes
independientes. Ver [docs/m4_review.md](m4_review.md).

**Bloquea:** valores por defecto de M2 (resuelto con la evidencia de M4; revisión final
pendiente).

### Q-08 — Política de retención por defecto

**Opciones.**
- A: Audio 24 h, transcripciones 30 días, artefactos 7 días (recomendada).
- B: Todo se conserva hasta borrado manual.
- C: Borrar todo al terminar salvo que se pida lo contrario.

**Recomendación.** A, configurable. Es un equilibrio entre privacidad (audio es lo más
sensible) e historial útil. El usuario debe poder cambiarlo y verlo en la UI.

**Resuelta (2026-12-09).** Se aprueba A con los plazos y reglas de ADR 0007:
audio 24 h, transcripciones 30 días, artefactos 7 días, temporales al terminar,
todo configurable, borrado manual, activos exentos y persistencia tras reinicios.

**Bloquea:** M2 (resuelta).

### Q-09 — Autenticación

**Opciones.**
- A: API keys con scopes (`read`, `write`, `admin`), hash Argon2, sin usuarios
  (recomendada).
- B: Sin auth (solo loopback).
- C: OIDC/usuarios.

**Recomendación.** A. B es aceptable solo en local; C es M6+.

**Resuelta (2026-12-09).** Se aprueba A: API keys con scopes `read`/`write`/`admin`,
Argon2id, clave visible una vez, revocación y rotación, sin auth solo en loopback.
Sin OIDC ni RBAC complejo en M2. Ver ADR 0008.

**Bloquea:** M2 (resuelta).

### Q-10 — Límites por defecto de subida

**Opciones.**
- A: 1 GB y 4 h por fichero, configurables (recomendada).
- B: 512 MB y 2 h.
- C: Sin límite (no).

**Recomendación.** A, con rechazo temprano por `Content-Length` y comprobación real con
`ffprobe`. Ajustar tras medir el disco y la RAM.

**Resuelta (2026-12-09).** Se aprueba A: 1 GB y 4 h configurables, validación temprana
y durante la recepción, streaming sin cargar en RAM, limpieza de parciales y límites
de concurrencia/cola. Ver ADR 0009.

**Bloquea:** M2 (resuelta).

### Q-11 — Precisión de timestamps exigida

**Contexto.** 10 ms (CrispASR/transformers) vs 80 ms (vLLM).

**Opciones.**
- A: 10 ms para la UI y subtítulos; 80 ms aceptable para lotes GPU (recomendada).
- B: 80 ms es suficiente en todos los casos.
- C: Exigir 10 ms siempre (descarta vLLM para timestamps).

**Recomendación.** A, con la resolución declarada en la respuesta. La UI debe saber si
puede resaltar palabra a palabra con precisión.

**Bloquea:** M2/M3.

### Q-12 — ¿Voxmancer gestiona los procesos de los motores?

**Opciones.**
- A: Solo se conecta a motores ya arrancados por el operador (recomendada para MVP).
- B: Los arranca y para (systemd/Compose) en M2.
- C: Los arranca bajo demanda desde la API.

**Recomendación.** A en M1–M2; B en M7 con Compose/systemd. C es tentador para ahorrar
VRAM, pero exige gestionar drivers, timeouts y estados; se evalúa en M4.

**Bloquea:** M2 (configuración).

### Q-13 — Línea base Whisper

**Opciones.**
- A: `transformers` con `openai/whisper-large-v3-turbo` para comparar modelos con el
  mismo runtime (recomendada para calidad).
- B: `faster-whisper` para comparar despliegue real (recomendada como segunda fila).
- C: Ambas, etiquetadas.

**Recomendación.** C: A para aislar calidad de modelo; B para comparar el mejor
despliegue de cada familia. Nunca mezclar filas sin etiqueta.

**Ejecución M4 (2026-12-11):** Transformers Whisper bf16 **no es viable** en este host
(~70 s por clip de 6,2 s y guarda de memoria disparada); faster-whisper int8 sí se
midió (S13) con etiqueta de runtime propia. La fila S9 queda bloqueada en este host,
no eliminada. No se comparan RTF internos entre runtimes.

**Bloquea:** M4.

### Q-14 — Set técnico en español

**Contexto.** No existe un benchmark público adecuado; hay que construirlo.

**Opciones.**
- A: 30–60 clips de charlas/podcasts CC-BY, transcritos y revisados (recomendada).
- B: Grabar 10 personas leyendo un guion técnico.
- C: Usar TTS con guion técnico.

**Recomendación.** A + un pequeño B si hay voluntarios; C solo como complemento y
etiquetado (dominio sintético). Nunca publicar audio privado.

**Estado M4 (2026-12-11): parcial y con procedimiento listo.** 60 clips naturales
CC0 de Common Voice 17.0 (384,02 s), lectura de 4–14 s, siguen
`pending_human_validation`. Se añadió un conjunto de **conversación técnica real**
(30 extractos de 12 s, 360 s) de Bricolabs Podcast #07 (LoRa/LoRaWAN, CC BY-SA 4.0),
pero sus referencias son **borradores de ASR** y llevan
`pending_human_validation_model_draft`; no se usan para WER.

El propietario puede revisar ambos con
`tools/datasets/review_natural_tech.py` (página local con audio, decisiones
aprobar/corregir/rechazar y manifiesto nuevo). No se valida nada automáticamente.
Ver [natural_tech_README.md](benchmarks/m4/natural_tech_README.md) y
[tech_conversation_README.md](benchmarks/m4/tech_conversation_README.md).

**Bloquea:** M4 (calidad real) y cualquier afirmación sobre conversación. Requiere
validación humana explícita del propietario; Q-14 no se cierra con TTS ni con lectura
general.

### Q-15 — Verdad absoluta de timestamps en español

**Opciones.**
- A: Alinear manualmente 60–100 palabras de 5 clips y verificar (recomendada).
- B: Usar otro ASR como pseudo-verdad (no recomendada).
- C: Solo paridad entre motores.

**Recomendación.** A + C. La paridad no mide precisión; sin gold, no se puede afirmar
"timestamps precisos en español".

**Bloquea:** M4.

## Decisiones menores (no bloqueantes)

| ID | Pregunta | Recomendación |
|---|---|---|
| Q-16 | Framework del frontend | React + Vite; decidir en M3, no en M0 |
| Q-17 | Formato de `schema_version` | Entero mayor (`1`), cambios incompatibles suben versión |
| Q-18 | Modo por defecto en la UI | `clean` para dictado, `verbatim` para actas; recordar la elección |
| Q-19 | Nombres de modelo en la API | IDs de Hugging Face + alias cortos (`nano`, `2.0`) documentados |
| Q-20 | Endpoint de traducción | No exponerlo: el modelo no traduce |
| Q-21 | Medición de energía | `turbostat`/`rocm-smi`/`xpu-smi` en solo lectura; si no hay, `null` |
| Q-22 | Tests que descargan modelos | Nunca en CI por defecto; job nocturno opcional con caché |
| Q-23 | Licencia de los documentos | Misma que el repo (Apache-2.0) salvo decisión contraria |
| Q-24 | Nombre del binario/CLI | `voxmancer` (PyPI no reservado todavía; comprobar antes de publicar) |
| Q-25 | Prioridad de sesiones live frente a jobs por archivo | Medir cola y latencia; evaluar prioridad interactiva sin romper cancelación/timeout en M5.6/M7 |
| Q-26 | Solapamiento de segmentos y deduplicación de palabras | Sin solapamiento en v1; evaluar 100–200 ms con dedup en M6 |
| Q-27 | Captura de audio del sistema en Linux | Navegador (experimental) primero; cliente PipeWire/PulseAudio si no cubre los casos reales |
| Q-28 | Persistencia opcional de sesiones live | No persistir por defecto; opt-in explícito en `hello`, materializar como job (ADR 0024) |
| Q-29 | Backend de diarización | `sherpa-onnx` opcional para evaluar; `pyannote` como alternativa pesada; medir DER antes de adoptar |
| Q-30 | Perfil LLM y proveedor de referencia | `summary`/`minutes` sobre API OpenAI-compatible; servidor local (llama.cpp/vLLM) como referencia, sin proveedor obligatorio |
| Q-31 | Persistencia Live por defecto | Desactivada; solo `persist=true` explícito (ADR 0024) |
| Q-32 | Formato de plantillas de exportación | JSON declarativo con secciones cerradas; sin Jinja ni ejecución (ADR 0025) |
| Q-33 | Conjunto de referencia para actas | Reuniones propias consentidas, referencias humanas; automático y humano separados; sin LLM como juez único |

## Estado de aprobación

**M0 cerrado (2026-12-08); M1 cerrado (2026-12-09).** Q-01 a Q-10 resueltas y
registradas en ADR 0002–0010. M2 y M3 cerrados; **M4-A cerrado y aprobado el
2026-12-11**; **M5 cerrado con la excepción de M5-AC11 el 2026-12-11**; M6
autorizado en `feat/m6-advanced-features`.

Pendiente:

- **Q-07** (cuantización por defecto): Q8_0 provisional; Q4_K con evidencia en 3 clips.
  Se decide con M4 y el set técnico.
- **Q-11** (precisión de timestamps): provisional 10 ms donde esté disponible; se
  confirma en M2/M3.
- **Q-12** (gestión de procesos): provisional A (solo conexión) en M1/M2.
- **Q-13, Q-14, Q-15**: M4, con datasets y alineaciones propias
  (`docs/experimental_debt.md`).
- **Q-25..Q-28**: decisiones de M5; Q-28 se resuelve en M6 con persistencia opt-in
  (ADR 0024).
- **Q-29..Q-33**: decisiones de M6; las propuestas están en ADR 0020–0025 y se
  confirman con la validación.

Las decisiones con impacto significativo en producto se registran como ADR y requieren
aprobación explícita.
