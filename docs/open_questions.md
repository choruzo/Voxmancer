# Preguntas abiertas y decisiones pendientes

Estado: `M0`. Cada pregunta tiene opciones, recomendación y a quién bloquea. Las
marcadas **BLOQUEA M1** deben resolverse antes de escribir código de M1.

## Bloqueantes de M1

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

**Bloquea:** nada; se puede cambiar después. Afecta a `AGENTS.md` §5.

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

**Bloquea:** M1 (plan y estimación).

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

**Bloquea:** M1 (scaffolding) y M2.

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

**Bloquea:** AC-12 (deseable), no los AC obligatorios.

### Q-05 — Soporte de Intel Arc en el MVP

**Contexto.** 16 GB, 224 GB/s, sin ruta validada para este modelo; vLLM XPU parece no
arrancar en B50 según terceros.

**Opciones.**
- A: Fuera del MVP; solo documentación y prueba exploratoria (recomendada).
- B: Soporte de primera clase en M1.
- C: Ignorarla por completo.

**Recomendación.** A. El hardware está disponible, pero prometer soporte sin validación
viola la regla de evidencia. Se prueba si sobra tiempo y se documenta.

**Bloquea:** nada de M1; afecta a M4/M7.

### Q-06 — Comportamiento del endpoint OpenAI con campos no soportados

**Contexto.** `prompt`, `temperature` y otros campos de Whisper no aplican al modelo.
Un cliente puede enviarlos esperando que funcionen.

**Opciones.**
- A: Aceptar y devolver `warnings` en `verbose_json`; 422 en `json` si el campo cambia
  el resultado esperado (recomendada, pero compleja).
- B: Ignorar en silencio (peligroso).
- C: 422 siempre que llegue un campo no soportado (estricto, rompe clientes).

**Recomendación.** Propuesta concreta: **422 para `prompt` y `hotwords`** (el modelo no
puede honrarlos y fingir lo contrario es peor) y **aceptar `temperature` con
`warnings`** solo si el motor la ignora de forma documentada. Es la opción más honesta
y testeable, pero rompe clientes que envían un prompt por costumbre (incluido algún
flujo de LiteLLM). El propietario debe elegir entre honestidad estricta (C) y
compatibilidad con avisos (A).

**Bloquea:** M2 (contrato de API).

## Decisiones de producto

### Q-07 — Cuantización por defecto en CPU

**Opciones.** Q8_0 (calidad, 0,50 GB) / Q4_K (memoria y velocidad, 0,28 GB) / F16
(máxima paridad, 0,92 GB).

**Recomendación.** Q8_0 hasta que M1 demuestre que Q4_K no degrada el WER en español
técnico. La decisión se registra con datos, no por intuición.

**Bloquea:** valores por defecto de M2.

### Q-08 — Política de retención por defecto

**Opciones.**
- A: Audio 24 h, transcripciones 30 días, artefactos 7 días (recomendada).
- B: Todo se conserva hasta borrado manual.
- C: Borrar todo al terminar salvo que se pida lo contrario.

**Recomendación.** A, configurable. Es un equilibrio entre privacidad (audio es lo más
sensible) e historial útil. El usuario debe poder cambiarlo y verlo en la UI.

**Bloquea:** M2 (modelo de datos y limpieza).

### Q-09 — Autenticación

**Opciones.**
- A: API keys con scopes (`read`, `write`, `admin`), hash Argon2, sin usuarios
  (recomendada).
- B: Sin auth (solo loopback).
- C: OIDC/usuarios.

**Recomendación.** A. B es aceptable solo en local; C es M6+.

**Bloquea:** M2.

### Q-10 — Límites por defecto de subida

**Opciones.**
- A: 1 GB y 4 h por fichero, configurables (recomendada).
- B: 512 MB y 2 h.
- C: Sin límite (no).

**Recomendación.** A, con rechazo temprano por `Content-Length` y comprobación real con
`ffprobe`. Ajustar tras medir el disco y la RAM.

**Bloquea:** M2.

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

**Bloquea:** M4.

### Q-14 — Set técnico en español

**Contexto.** No existe un benchmark público adecuado; hay que construirlo.

**Opciones.**
- A: 30–60 clips de charlas/podcasts CC-BY, transcritos y revisados (recomendada).
- B: Grabar 10 personas leyendo un guion técnico.
- C: Usar TTS con guion técnico.

**Recomendación.** A + un pequeño B si hay voluntarios; C solo como complemento y
etiquetado (dominio sintético). Nunca publicar audio privado.

**Bloquea:** M4 (calidad real).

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

## Resumen para aprobación

Para cerrar M0 se necesita una respuesta a:

1. Q-01 idioma de documentación.
2. Q-02 alcance de M1.
3. Q-03 stack del MVP.
4. Q-04 prioridad GPU.
5. Q-05 Intel en MVP o no.
6. Q-06 contrato del endpoint OpenAI.

Q-07 a Q-15 pueden resolverse durante M1/M2 con datos, pero conviene fijar la política
(Q-08 retención, Q-09 auth, Q-10 límites) antes de M2.
