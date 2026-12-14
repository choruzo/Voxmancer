# Estado del proyecto

**Última actualización:** 2026-12-14
**Hito actual:** M8 — Inteligencia y proveedores de IA, autorizado el 2026-12-14.

**PR #11, revisión de FR-93 (2026-12-14).** La prueba
`test_proxy_change_invalidates_queued_consent` reprodujo el reenvío tras cambiar
de proxy para el proveedor de entorno y el guardado. La revisión ahora vincula
el consentimiento al destino del proxy. Se comprueba el rechazo sin tráfico
al recuperar la cola y la admisión tras renovar el consentimiento.

**Ampliación de M8 en revisión** · FR-96, FR-97 y FR-92. El propietario autorizó
las mejoras y su guardado en una rama nueva, `feat/m8-chat-and-tasks`.
Chat por turnos con contexto limitado, citas al inicio del segmento, tarjetas
de resultados, plazos literales y tareas compartidas. Detección de `NAN_API_KEY`
limitada al endpoint de NaN. El permiso remoto y el consentimiento siguen vigentes.

- Python 3.12.16, `pytest` con 711 aprobadas y 18 omitidas, `ruff check`,
  `ruff format --check` y `mypy src/voxmancer installer` correctos.
- Node 22.23.2, `npm run build` y 73 pruebas de `npm test` aprobadas.
  `npm run e2e -- m8.spec.ts` en Chrome con un servidor HTTP local simulado
  verificó la configuración, la persistencia tras recargar, el acceso al audio
  y el seguimiento de dos preguntas. Reprodujo una demora visual al marcar
  tareas y pasó tras actualizar la casilla de inmediato. Se probó también la
  reversión al fallar el guardado. No se gastaron créditos en esta ampliación.

**Base de M8 en revisión** · FR-92..FR-95 y NFR-18. En `feat/m8-ai-providers` se
implementaron el panel administrativo, el catálogo bajo demanda, la elección
de proveedor, la autorización por envío, los perfiles de análisis, el chat con
citas y el consumo de tokens. [Guía y API](m8.md) · [ADR 0030](adr/0030-ai-providers.md).

- Python 3.12.16 con `uv sync --frozen --extra dev --extra silero`. Pasaron
  `ruff check`, `ruff format --check`, `mypy src/voxmancer installer` (76 archivos)
  y `pytest` (708 aprobadas, 18 omitidas, dos advertencias de deprecación).
  El esquema generado coincide con `docs/openapi.json`. En `web`, Node 22.23.2,
  `npm run build` y `npm test` (68 aprobadas).
- `tests/api/test_providers.py` cubre el contrato de NaN con HTTP simulado,
  consentimiento, permisos, persistencia, aislamiento y respuestas sin citas.
  Se reprodujeron y corrigieron dos fallos durante M8. Una petición incompleta
  devolvía la clave en el error de validación y retirar el proveedor de entorno
  podía dejar una selección inexistente. `web/src/components/Providers.test.tsx`
  comprueba catálogo, limpieza de clave, consentimiento, contexto y consumo.
- Comprobación funcional en loopback con Ollama 0.15.4 y `qwen3:1.7b`, sin
  descargas. Catálogo y guardado por API (200), creación del chat (202) y
  finalización correcta. Para reproducir, usar un job del motor falso y editar
  el segmento 0 con una propuesta de publicar el lunes, el descarte de ese día
  y el acuerdo de hacerlo el viernes. Preguntar por el día definitivo. La
  respuesta incluyó el viernes y un tema con cita. Con el saludo inicial del
  motor falso y una pregunta general se devolvieron cero temas con cita.
  Es una comprobación funcional, sin conclusión sobre calidad de actas.
- Prueba real de NaN autorizada el 2026-12-14 en una instancia temporal.
  Voz sintética en español con eSpeak NG, unos 28 segundos, CrispASR 0.8.57
  y Nano Q4_K verificados por SHA-256. Se usó el texto sin editar. El ASR
  confundió el nombre del proyecto. Se configuró el proveedor temporalmente
  con la variable `NAN_API_KEY` y se consultó el catálogo desde Ajustes en Chrome
  con Playwright (28 modelos). Con `deepseek-v4-flash` se generaron acta
  (497 tokens de entrada y 856 de salida), chat (519 y 254) y resumen ejecutivo
  (481 y 609), según el proveedor. En este caso se distinguió la fecha descartada
  de la definitiva y se identificaron ambas tareas y responsables. Los días
  relativos se conservaron en la narración pero las fechas ISO quedaron vacías.
  Todas las citas apuntan al único segmento. El audio permaneció local.
  Instancia y credenciales temporales retiradas al terminar.
- Continúan pendientes la evaluación humana D-10, los demás servicios remotos
  y la revisión del propietario. El acceso remoto sigue desactivado por defecto.
  Sin publicación ni despliegue.

**Hito anterior:** M7 — Distribución **cerrado y aprobado** (2026-12-13); M7.0–M7.9 completados. Candidata `v0.1.0-alpha` aprobada para PR, merge, tag y GitHub Release; PyPI/GHCR no autorizados. M4-B queda como fase independiente. M6 cerrado en ingeniería el 2026-12-12 con M6-AC13 parcial; M5 cerrado con la excepción de M5-AC11; M4-B bloqueado por hardware.
**M0:** cerrado y aprobado (2026-12-08)
**M1:** cerrado (2026-12-09); ver `docs/m1_closure.md`
**M2:** cerrado el 2026-12-10; push autorizado tras resolver R17–R22
**M3:** cerrado y publicado el 2026-12-10 en `2ef4a80`; ver `docs/m3_review.md`
**M4:** M4-A cerrado y aprobado el 2026-12-11; M4-B bloqueado por hardware
**M5:** cerrado con la excepción explícita de M5-AC11 el 2026-12-11; PR #4 y #5
integrados en `main` (`1d33c2c`)
**M6:** cerrado en ingeniería el 2026-12-12 con M6-AC13 parcial; ver
`docs/m6_closure.md`. PR #6 integrado en `main` (`a4f2b27`). Limitaciones
D-09/D-10/D-13 y diarización de una hora siguen abiertas
**M7:** autorizado el 2026-12-12; plan en `docs/m7_plan.md`; objetivo
`0.1.0-alpha`, sin publicar

**Arranque por curl (2026-12-14, NFR-01 y NFR-15).** El [README](../README.md#quickstart)
incluye el asistente y la instalación directa para ambos sistemas. El lanzador
Linux fija la revisión `f117e8e`, que incorpora los cambios del PR #9 y la
corrección del reintento del [PR #10](https://github.com/choruzo/Voxmancer/pull/10).
En la primera prueba por URL, el lanzador de `945700a` verificó el contenido
de `7f69838` y abrió y cerró el asistente. Desde una carpeta vacía completó las siete etapas con
`sh -s -- --cli`, cuatro hilos y Q4_K. Se verificaron `/ready` (200),
`/api/v1/jobs` sin clave (401) y con clave (200), y la limpieza de temporales.
El [archivo autónomo](installers.md#instalación-por-url) se probó también por
HTTP en loopback. Las 30 pruebas de `tests/unit/test_install_script.py` y
`tests/unit/test_installer.py` pasaron con Python 3.11 y 3.12. Cubren fallos
de descarga, contenido alterado, truncamiento y propagación de argumentos.

La prueba `test_retry_after_start_checks_who_publishes_the_port` reprodujo
el error `port_busy` antes de la corrección. En Linux con Docker Compose y
Q4_K se forzó el fallo de la primera comprobación de `/ready`. El reintento
conservó el contenedor y la clave, ejecutó solo las etapas de comprobación y
arranque y obtuvo un 200 en `/api/v1/jobs`. Un puerto ajeno sigue bloqueado.

**Instaladores Docker tras M7 (2026-12-14, NFR-01, NFR-06 y NFR-15).**
El propietario autorizó el PR de `feat/docker-installers` y la integración
en `main`. Los paquetes de Linux y Windows con [asistente y CLI](installers.md)
se generan localmente y en CI. Su publicación en una release queda pendiente. El
[ADR 0029](adr/0029-docker-installers.md) describe la separación entre el
asistente temporal y la aplicación.

- Regeneración con `uv run python tools/build_installers.py` y comprobación
  con `sha256sum -c SHA256SUMS` en `dist/installers`. Dos empaquetados
  sucesivos producen las mismas sumas en el host de validación.
- Linux x86_64 con Docker Compose 5.6.1. Instalación desde cero por CLI con
  Q4_K y desde el asistente con Q4_K y Q8_0. Se comprobó un puerto ocupado,
  cambio al 8181, entrega única de la clave, `/ready`, API sin/con clave (401/200)
  y transcripción no vacía de voz sintética por `/v1/audio/transcriptions`
  con ambos modelos. Cierre del asistente con la aplicación en marcha.
  La ruta sin Python del sistema se probó con `./install.sh --help`.
- Capturas de [configuración](screenshots/installer/config.png),
  [confirmación](screenshots/installer/confirm-light.png),
  [descarga](screenshots/installer/progress.png),
  [acceso](screenshots/installer/done.png) y
  [pantalla estrecha](screenshots/installer/mobile.png).
- Windows x64. Verificados el ZIP, el hash de Python portátil y el servidor
  de la [interfaz en Windows bajo Wine](screenshots/installer/windows.png)
  con Python 3.12.16 para Windows. En `055bc9a`, el trabajo de CI en Windows
  verificó el lanzador CMD y el arranque y cierre del asistente. Sigue pendiente
  el recorrido completo en Docker Desktop.
- Python 3.12, suite local completa con 696 pruebas superadas, 18 omitidas
  y dos avisos de obsolescencia. Tras los últimos ajustes al cierre y a la
  ayuda, 24 pruebas del instalador en verde tanto en 3.11 como en 3.12
  (`pytest tests/unit/test_installer.py`). Ruff, formato, mypy, TypeScript
  estricto y `npm run e2e -- e2e/installer.spec.ts` en verde.

**Corrección Docker posterior a M7 (2026-12-13, FR-02).** La candidata de prueba usó
`voxmancer:0.1.0-alpha-media` (`d85296e7`). Se conserva la imagen anterior para
comparación. [Seguridad](m7_security.md) y [mediciones](benchmarks/m7_media.md)
actualizadas. Validación local completa, pendiente de ejecutar el workflow
actualizado en GitHub y regenerar artefactos de distribución antes de publicar.

**Latencia posterior a M7 (2026-12-13, FR-03, FR-32, FR-72, NFR-04 y NFR-10).**
Mejora sobre `e484a14` para archivos cortos y Live. Se mantiene
CrispASR CLI 0.8.57 con cancelación por proceso. Los WAV internos evitan un
segundo sondeo, la espera del proceso usa `pidfd` cuando se admite y Live
omite parciales pendientes de segmentos cerrados. Los parciales de hasta
5 s pueden variar al omitir la reorganización de pesos. Se puede desactivar
con `VOXMANCER_CRISPASR_FAST_PARTIALS=false`. Live sigue ofreciendo solo
definitivos por defecto.

En el [ensayo local](benchmarks/short_latency.md) con Nano Q4_K y voz sintética,
el primer parcial llegó unos 390 ms antes y la mediana de los archivos de 1, 3 y
5 s bajó entre 84 y 104 ms. Coincidieron los definitivos en 35 parejas. El
ensayo no mide WER ni sesiones largas. Python 3.12 con motores y modelos de
validación M7, Silero y prueba breve de carga activados, 664 pruebas superadas
y dos avisos de obsolescencia. Ruff, formato y mypy en verde. Cancelación y
timeout reales verificados con recuperación del motor. M4-B sigue pendiente.

**Prueba de CrispASR residente (2026-12-13, FR-32, FR-72, NFR-04 y NFR-10).**
El [ensayo de latencia y memoria](benchmarks/resident_latency.md) compara el
CLI optimizado con un único servidor de prueba en CPU, sin cambios en la
configuración de producción. En el Ryzen 7 7730U con Nano Q4_K y voz sintética
en español, el modelo cargado ahorró 412–443 ms de mediana en archivos de
1–5 s y 385–394 ms en Live solo con definitivos. El primer parcial ganó
69–73 ms. La primera petición de archivo con carga tuvo medianas similares.
Tras la serie mixta el proceso retenía 556 MiB de RSS al cabo de 2 s.

Coincidieron los definitivos en 45 parejas medidas y 30 cortes adicionales.
La cancelación y el vencimiento del plazo terminaron el proceso exclusivo y
se verificó la recuperación en la llamada siguiente. Suite de Python 3.12
con los recursos reales de M7, Silero y prueba breve de carga activados,
673 pruebas superadas y dos avisos de obsolescencia. Ruff, formato y mypy
en verde. En esta primera prueba el prototipo se limitó al arnés. La
adopción como motor predeterminado sigue sujeta a las garantías del
[ADR 0015](adr/0015-persistent-engine.md), en especial memoria sostenida,
paridad de modos e idiomas, fallos y concurrencia.

**Modo residente opcional (2026-12-14, FR-32, FR-72, NFR-04 y NFR-10).**
Implementación posterior a M7 solicitada por el propietario.
El [ADR 0028](adr/0028-resident-workers.md) permite seleccionar
`VOXMANCER_ENGINE=crispasr-server` en la API Linux. Los despliegues conservan
el CLI por defecto. La primera llamada carga una copia y cada copia libre
se descarga tras `VOXMANCER_CRISPASR_IDLE_TIMEOUT_S` (300 s por defecto).
En **Ajustes → Modelo en memoria** un administrador puede cambiarlo en vivo
entre 1 s y 24 h o restaurar el valor del servidor. La preferencia persiste
y se incluye en el backup. [Contrato y límites](architecture.md#opción-residente-en-linux).

En el [ensayo de sesiones y concurrencia](benchmarks/resident_sessions.md),
dos sesiones simultáneas de 606 s, una con parciales, recibieron todas las
tramas y entregaron los mismos 101 definitivos. Se procesaron además 40
archivos durante Live. El máximo combinado observado fue de 1103,4 MiB de RSS
con dos copias. Tras 15 s de inactividad se descargaron ambas y la siguiente
petición cargó una. Sin procesos supervivientes, SQLite íntegra. La memoria
creció durante la prueba. Se mantiene pendiente el ensayo de dos horas
tipo M4-E09 antes de considerar un cambio de motor predeterminado.

Se repitió la descarga con la versión final usando el endpoint de Ajustes,
dos directos de 42 s y 46 peticiones de archivo. La paridad de tiempos de
palabra se verificó tras igualar el entorno OpenMP al del CLI. Pasaron las
pruebas de cancelación aislada, memoria, caídas, reinicio y permisos.
Python 3.12 con recursos M7, Silero y prueba breve de carga activados,
690 pruebas superadas y dos avisos de obsolescencia. Ruff, formato y mypy
en verde. En la web pasaron 65 pruebas, el análisis de tipos y la compilación.
OpenAPI y los tipos generados se comprobaron contra el código final.

## 1. Resumen

M0 y M1 están cerrados. El propietario aprobó Q-01 a Q-10 y autorizó M2 con las
siguientes prioridades:

- CrispASR + Nano Q8_0 como motor CPU; Transformers como referencia.
- vLLM y ROCm **diferidos**: la R9700 es hardware futuro (Fase B).
- Intel Arc fuera del soporte obligatorio.
- Contrato OpenAI estricto: no se simulan capacidades que el modelo no posee.
- API FastAPI, cola persistente SQLite, auth por API keys, retención y métricas.

El host donde se ejecutó M1 no es el host objetivo: Ryzen 7 7730U, 11 GiB, GPU
integrada y sin ROCm. M1 es **CPU-only** y sus cifras se etiquetan como cotas de este
equipo, no como rendimiento del 9900X/R9700.

## 2. Cierre de M0 — checklist

| Criterio | Evidencia | Estado |
|---|---|---|
| Cada capacidad etiquetada (confirmada/experimental/pendiente/no soportada) | `docs/research/models.md`, `inference_backends.md`, `hardware_compatibility.md` | ✅ |
| Matriz modelo × motor × hardware con estado y evidencia | `hardware_compatibility.md` §4 | ✅ (disponibilidad GPU anotada) |
| Arquitectura recomendada con alternativas y motivos | `architecture.md` §16, `adr/0001` | ✅ |
| Plan de M1 con criterios ejecutables | `roadmap.md` (M1, AC-01..AC-13) | ✅ |
| Aprobación del propietario | ADR 0002 (Q-01..Q-06) | ✅ 2026-12-08 |
| Decisiones registradas en ADR | ADR 0001–0005 | ✅ |
| Sin resultados inventados | Sin mediciones propias aún; cifras de terceros atribuidas | ✅ |

**M0 queda cerrado.** La limitación de hardware no invalida el cierre: M0 es
investigación y diseño; la validación experimental corresponde a M1 y a la Fase B.

## 3. Decisiones aceptadas

| ID | Decisión | Registro |
|---|---|---|
| D-01 | Monolito modular Python/FastAPI/SQLite | ADR 0003 |
| D-02 | Motores fuera de proceso, vía HTTP/CLI | ADR 0004 |
| D-03 | CrispASR + Nano Q8_0 como CPU principal (a validar) | ADR 0004 |
| D-04 | Transformers 5.27.0 como referencia | ADR 0004 |
| D-05 | vLLM en la R9700 cuando el hardware esté disponible | ADR 0002/0004 |
| D-06 | `/v1/audio/transcriptions` con contrato estricto | ADR 0005 |
| D-07 | Intel Arc fuera del soporte obligatorio | ADR 0002 |
| D-08 | Documentación en español; código/README/API en inglés | ADR 0002 |
| D-09 | Sin diarización, streaming ni traducción en MVP | ADR 0001/0002 |
| D-10 | Validación GPU diferida a Fase B (R9700 futura); M1/M2 CPU-only | ADR 0006 |

## 4. Hallazgos de la investigación

### 4.1. Confirmado

- Cohere Transcribe 2.0 (2,15 B) y Nano (0,45 B), Apache-2.0, 14 idiomas.
- Chunk máximo de 35 s; audio largo troceado en puntos silenciosos.
- Timestamps de palabra a 10 ms (CTC + fronteras) o 80 ms (solo CTC, vLLM).
- **Sin streaming nativo, sin prompting libre, sin diarización.**
- Detección de idioma sin etiqueta; peor en clips < 4 s.
- Pesos bf16: 4,29 GB / 0,91 GB; GGUF desde 1,25 GB / 284 MB.
- `transformers==5.27.0` incluye `cohere_asr_v2`; vLLM tiene imagen propia; CrispASR
  soporta GGUF; el port Rust existe pero es joven.

### 4.2. Experimental / pendiente

- Cohere ASR v2 en vLLM sobre ROCm (hardware futuro, imagen CUDA).
- CrispASR `cohere_v2` en Vulkan/SYCL/HIP.
- Precisión de timestamps en español.
- WER en español técnico.
- Calidad de Q4_K en nuestro dominio.

### 4.3. Correcciones

- `llama.cpp` upstream no implementa esta arquitectura; el GGUF es de CrispASR.
- LiteLLM es un gateway, no un motor.
- vLLM no da 10 ms para este modelo.
- Los flags de Cohere para vLLM reservan el 90 % de la GPU.
- El host actual no es el host objetivo; la R9700 es hardware futuro.

## 5. Entorno de ejecución

| Componente | Actual (M1) | Objetivo (futuro) |
|---|---|---|
| CPU | Ryzen 7 7730U, 8C/16T, AVX2 | Ryzen 9 9900X, AVX-512 |
| RAM | 11 GiB | 32 GB DDR5 |
| GPU | Radeon integrada, sin ROCm | R9700 32 GB + B50 16 GB |
| Python | 3.14 del sistema; 3.11 disponible | 3.12 objetivo |
| ffmpeg | Disponible | ≥ 6.1 |

Consecuencia: no se pueden validar RTF/RSS del host objetivo desde aquí. Se registra
como riesgo R-23 y se repetirá en Fase B.

## 6. M1 — cerrado

Ver auditoría completa y criterios: [docs/m1_closure.md](m1_closure.md).

| Tarea | Estado |
|---|---|
| Scaffolding del proyecto | ✅ (`pyproject.toml`, `src/voxmancer`, tests, ruff/mypy) |
| Configuración y registro de motores | ✅ básico (`config.py`, `engines/base.py`) |
| Pipeline de audio | ✅ (`audio/probe.py`, `audio/extract.py` + tests) |
| Adaptador CrispASR | ✅ (CLI, 10 ms, errores normalizados + test de integración) |
| Servidor de referencia Transformers | ✅ CLI de referencia (`tools/reference/transcribe.py`) |
| Normalización/validación | ✅ (`transcripts/validate.py` + tests) |
| CLI | ✅ (`voxmancer transcribe`, formatos json/txt/srt/vtt/md) |
| Arnés de benchmark | ✅ (`tools/bench/run.py`, fingerprint, WER/CER) |
| Benchmark CPU | ✅ 5 clips, 3–5 repeticiones (`docs/benchmarks/m1.md`) |
| Contraste y WER | ✅ texto idéntico 3/3, WER agregado 4,62 % |
| Informe M1 | ✅ preliminar (`docs/benchmarks/m1.md`) |
| GPU (vLLM/ROCm) | ⏸️ Diferido a Fase B (R9700 futura) |

### 6.1. Primeros resultados (host actual, no el objetivo)

| Métrica | Valor |
|---|---|
| Inferencia Nano Q8_0 (CPU, 4 hilos) | 11,5–13,0× tiempo real (RTF 0,077–0,087) |
| Tiempo de pared por clip (incluye carga) | 1,34 s / 1,47 s / 2,56 s |
| RSS pico | ~1,0 GB |
| WER agregado (5 clips FLEURS es) | 4,62 % (6 errores / 130 tokens) |
| Paridad con Transformers | texto 3/3 idéntico; 100 % de palabras ≤ 20 ms |
| Transformers fp32 (referencia) | ~1,0× tiempo real, ~3,18 GB RSS |
| Q4_K vs Q8_0 | mismo WER, 585 MB vs 1 007 MB, RTFx equivalente |

Detalle, limitaciones y crítica: [docs/benchmarks/m1.md](benchmarks/m1.md).

### 6.2. Traslados y deuda

- AC-09 (cancelación ≤ 5 s): trasladado a M2 (ADR 0010); no superado ni eliminado.
- AC-12/AC-13 y la evaluación GPU: diferidos a Fase B / M4.
- Bootstrap, set técnico, 2B y energía: [docs/experimental_debt.md](experimental_debt.md).
- Repetir benchmarks en el host objetivo cuando exista.

## 7. M2 — cerrado

Plan y criterios: [docs/m2_plan.md](m2_plan.md).

| Subtarea | Estado | Evidencia |
|---|---|---|
| M2.1 App/config/errores/health | ✅ | `api/app.py`, `/health`, `/ready`, tests |
| M2.2 SQLAlchemy + Alembic + SQLite WAL | ✅ | `models_db.py`, `migrations/`, `alembic check` limpio |
| M2.3 Máquina de estados | ✅ | `jobs/state.py` + tests de transiciones |
| M2.4 Ingesta y límites | ✅ | `storage.py`, streaming, 413/422, limpieza de parciales |
| M2.5 Registro de motores | ✅ | `engines/registry.py`, `FakeEngine`, capacidades |
| M2.6 Gestor de trabajos | ✅ | cola persistente, backpressure, recuperación, cancelación |
| M2.7 Auth API keys | ✅ | Argon2id, scopes, revocación/rotación, loopback/red |
| M2.8 API de jobs | ✅ | crear/listar/consultar/cancelar/borrar/exportar |
| M2.9 Endpoint OpenAI | ✅ | reglas ADR 0005 + formatos + 422 |
| M2.10 Retención | ✅ | barrido TTL, activos exentos, borrado manual |
| M2.11 Métricas | ✅ básicas | `/metrics` Prometheus |
| M2.12 Pruebas y docs | ✅ | 109 tests recogidos; OpenAPI versionado |
| M2.13 Hardening y validación | ✅ | R01–R22, cancelación real, eventos únicos, retención, auth, E2E CPU |

**Estado:** cerrado y autorizado para publicar. M2.13 resolvió R01–R16 y la
segunda revisión R17–R22 (límite real del cuerpo, validación de revisión
Alembic, apagado con procesos activos, concurrencia Argon2, ciclo de vida de
eventos terminales y audio huérfano). Los 109 tests pasan con los artefactos
reales; sin ellos, 6 de integración se omiten y están documentados.

Limitaciones explícitas: una sola instancia del scheduler por base de datos, sin
idempotencia de subidas, sin SSE/progreso intermedio, y TLS delegado al proxy
inverso. El 2B y la GPU siguen fuera de M2.

Detalle y matriz de evidencia: [docs/m2_review.md](m2_review.md).

M3 se inicia tras el push de M2. Plan y criterios: [docs/m3_plan.md](m3_plan.md).

## 7.1. M3 — Interfaz web (cerrado)

| Subtarea | Estado | Evidencia |
|---|---|---|
| M3.0 Contrato de API para la UI | ✅ | ADR 0011, `/audio`, `PATCH /result`, `/stats`, `/system`, servido SPA |
| M3.1 Estructura, tema, auth y salud | ✅ | layout, tema, conexión, claves, salud, errores |
| M3.2 Nueva transcripción | ✅ | formulario, capacidades, límites, subida con progreso real, pruebas |
| M3.3 Gestor de trabajos | ✅ | listado, filtro, polling condicionado, cancelar/borrar, errores |
| M3.4 Visor de transcripciones | ✅ | texto, segmentos, palabras, metadatos, exportaciones, copia |
| M3.5 Reproductor y edición | ✅ | audio autenticado, sincronización, edición y restauración |
| M3.6 Dashboard operativo | ✅ | métricas reales, motores, límites, retención y actividad |
| M3.7 Cierre y revisión | ✅ | aprobación, M3-R01..R07 registrados, M3-R06 corregido |

**Estado:** M3 aprobado y publicado en `2ef4a8083cc44e02732f27d785acbe526a458822`
(2026-12-10). Evidencia: [docs/m3_validation.md](m3_validation.md); hallazgos
residuales y su destino: [docs/m3_review.md](m3_review.md).

## 7.2. M4 — Observabilidad, benchmarking y optimización (M4-A cerrado)

Plan experimental y criterios: [docs/m4_plan.md](m4_plan.md). Método:
[docs/benchmark_protocol.md](benchmark_protocol.md) v0.2. Informe parcial:
[docs/benchmarks/m4.md](benchmarks/m4.md). Observabilidad:
[docs/observability.md](observability.md).

| Subtarea | Estado | Evidencia |
|---|---|---|
| M4.0 Diseño experimental | ✅ | hipótesis, variables, registro M4-E01..E10, manifiesto, fingerprint |
| M4.1 Observabilidad avanzada | ✅ | sistema, fases, RTF ponderado, RTFx, GPU no disponible honesta; contraste independiente 13/13 (motor/pipeline separados, `ffmpeg` no disponible) |
| M4.2 Benchmark modelos/cuantizaciones | ✅ | Nano F16/Q8_0/Q4_K, 2B Q4_K/Q8_0 y Whisper turbo int8 sobre 40 FLEURS + 30 sintéticos + 60 naturales; IC bootstrap y RSS por ejecución |
| M4.3 Dataset técnico español (Q-14) | 🔄 | FLEURS 40 + sintético 30 + natural 60 (CC0) + conversación real 30 extractos (CC BY-SA, borradores ASR); procedimiento de revisión listo; Q-14 no cerrada |
| M4.4 Concurrencia y recursos | ✅ | 12 configuraciones × 5 reps: 420 jobs, 0 fallos; escala hasta 4 jobs, hilos sin efecto, codo práctico en 2 |
| M4.5 Motores persistentes | ✅ | Servidor `--server` **sí existe** y se midió; no conserva cancelación/timeout/métricas → ADR 0015 mantiene CLI |
| M4.6 Perfiles de ejecución | ✅ | Eco/Balanced/Quality Lite/Quality/Benchmark en `deploy/profiles/`; modelo, quant, hilos y concurrencia independientes; default sin cambiar |
| M4.7 Dashboard y frontend | ✅ | Player Range con token de un solo job (ADR 0014), histórico persistente separado de retenido, lease acceso/borrado, RTF aritmético y ponderado etiquetados |
| M4.8 Validación prolongada | ✅ | soak 2 h: 4 756 jobs, 0 fallos, DB 10,8 KiB/job, WAL 0 tras checkpoint, integridad/retención OK; `stable=False` solo por RSS de API; investigación posterior: escalón temprano + meseta, `tracemalloc` plano, sin fuga lineal; recuperación y fallos/timeouts verificados |
| M4.9 Revisión final M4-A | ✅ | aprobado por el propietario el 2026-12-11; decisiones y excepciones en `docs/m4_closure.md` |
| M4-B GPU/hardware objetivo | ⏸️ | bloqueado por hardware; ADR 0012 listo |

**Estado:** **M4-A cerrado y aprobado el 2026-12-11**; integrado en `main` con el
merge `c869e7a` (PR #3) tras los checks finales. Decisiones, limitaciones aceptadas y excepciones:
[docs/m4_closure.md](m4_closure.md). Resumen:
40 FLEURS + 30 técnicos sintéticos + 60 naturales; Nano F16/Q8_0/Q4_K, 2B Q4_K/Q8_0 y
Whisper turbo int8; 420 jobs de concurrencia; contraste independiente de observabilidad;
soak de 2 h; recuperación tras crash; fallos y timeouts inyectados. **Resultados
principales:** Q4_K no es inferior en WER en los tres conjuntos y ahorra ~42 % de RSS,
pero la no inferioridad de términos en el natural es inconclusa; el 2B mejora en el
dominio técnico y no en FLEURS; el flag `--threads` no controla la paralelización real (4 hilos fijos del backend); el
RSS de la API hace un escalón temprano y una meseta, sin fuga Python; la observabilidad
separa motor, pipeline y ffmpeg y pasa 13/13. **No viables medidos:** 2B F16/BF16 y
Whisper vía Transformers BF16 en 11 GiB; los 2B cuantizados y faster-whisper INT8 sí
se ejecutaron. Quedan abiertos Q-14/Q-15, la causa de los 4 hilos y el hardware para
M4-B; ninguno bloquea M5. Informe completo:
[docs/m4_review.md](m4_review.md).

## 7.3. M5 — Voxmancer Live (cerrado con excepción)

Diseño, protocolo y criterios: [docs/m5_plan.md](m5_plan.md). ADR:
[0016](adr/0016-live-transcription-protocol.md),
[0017](adr/0017-vad-selection.md),
[0018](adr/0018-live-scheduler-budget.md).

| Subtarea | Estado | Evidencia |
|---|---|---|
| M5.0 Diseño y contratos | ✅ | arquitectura, protocolo v1, máquina de estados, límites, privacidad, métricas y ADR 0016–0018 |
| M5.1 Captura | ✅ | AudioWorklet, resampler a 16 kHz, permisos, selección de dispositivo, nivel, pausa/reanudación y liberación; `getDisplayMedia` etiquetado experimental |
| M5.2 Sesiones WebSocket | ✅ | ticket efímero de un solo uso, `hello`, frames binarios, secuencia, backpressure, timeouts y cierre; sin clave API en URL |
| M5.3 VAD y segmentación | ✅ | VAD de energía con suelo adaptativo, pre/post-roll, mínimo de voz/silencio, máximo de 25 s y flush; evaluación Silero en ADR 0017 |
| M5.4 Inferencia incremental | ✅ | final-only (línea base) y partial+final con `segment_id`/`revision`; final inmutable y timestamps globales |
| M5.5 Scheduler | ✅ | semáforo compartido con jobs, colas acotadas, rechazo explícito y `inference_backlog`; prioridad/preempción diferida |
| M5.6 Nano + 2B | 🔄 | matriz L1–L5 definida; no ejecutada todavía; experimental y no bloqueante |
| M5.7 Interfaz Live | ✅ | `/live`, fuente, dispositivo, modelo/idioma, VAD, nivel, provisionales/definitivos, copia, TXT/SRT/JSON y grabación local opt-in |
| M5.8 Observabilidad | ✅ | métricas live de sesiones, frames, audio, buffer, latencias, parciales, descartes y errores; sin etiquetas de alta cardinalidad |
| M5.9 Validación | ✅ con excepción | replay reproducible; micrófono real 600 s; replay continuo 600 s (91/99, 8 vacíos, `completed_incomplete`); final-only por defecto con texto idéntico a partial+final; carga mixta y desconexión real; Silero comparado. Falta matriz Nano/2B |
| M5.10 Hardening | ✅ | presupuesto global+por motor, cancelación esperada, integridad completa/incompleta, reloj con gaps/pausas, tickets/origin acotados, cola crítica, latencia separada, final-only por defecto y E2E Live; ver `docs/m5_review.md` |
| M5.10-R13–R16 | ✅ | tickets consumidos acotados, revisión de vacíos, deuda D-08 del presupuesto y latencia interactiva separada |
| Silero opcional | ✅ (no adoptado) | adaptador V5 ONNX y comparación 10 min; menos vacíos pero peor consistencia; energía sigue por defecto |
| M5-AC11 Sesión real | ✅ con excepción | micrófono 600 s con pausa intencionada (60/60, `complete`); replay continuo 600 s (91/99 finales, 8 vacíos, `completed_incomplete`); final-only por defecto con texto idéntico a partial+final; job de 61,4 s concurrente; desconexión real limpia; comparación Silero/energía. Excepción de integridad documentada; sin WER/CER humano ni matriz Nano/2B |

**Motor persistente.** No se adopta CrispASR `--server` en M5. El coste de recarga
sigue siendo real, pero el servidor no conserva cancelación, timeout, concurrencia ni
observabilidad equivalentes (ADR 0015). Cualquier adaptador futuro debe preservarlas.

**Estado:** M5 **cerrado** el 2026-12-11 con la **excepción explícita de M5-AC11**
(replay continuo `completed_incomplete` por 8 segmentos vacíos). El cierre de
ingeniería fue aceptado; se conservan los resultados negativos (Silero no adoptado)
y las deudas experimentales D-06/D-07/D-08. Final-only es la modalidad
predeterminada. **Integrado en `main`** con el merge
`9925dc9c0a23c3590389229850b87ecdb22e44e2` (PR #4) y el registro de cierre del
PR #5 (`1d33c2c`). No se declara streaming nativo: la UI y la documentación lo
llaman transcripción incremental segmentada.

## 7.4. M6 — Funcionalidades avanzadas (cerrado en ingeniería)

**Estado:** cerrado en ingeniería el 2026-12-12 con M6-AC13 parcial. Rama de
revisión `feat/m6-7-hardening-review` (base `f460762`, commits de M6.7 y M6.8)
integrada en `main` mediante un único PR con merge commit. Cierre:
[m6_closure.md](m6_closure.md); plan: [m6_plan.md](m6_plan.md); revisión y
evidencias: [m6_review.md](m6_review.md); decisiones: ADR 0020–0026.

| Tarea | Estado | Evidencia / criterio |
|---|---|---|
| M6.0 Diseño y contratos | ✅ | `m6_plan.md`, ADR 0020–0026, FR-80..FR-91, NFR-17..20, riesgos R-33..R-39 |
| M6.1 Diarización local | ✅ con pendiente experimental | post-proceso CPU opcional, adaptador sintético restringido a desarrollo, `sherpa-onnx` real, `S1..Sn`; DER medido en casos sintéticos; D-09 abierta |
| M6.2 Integración LLM | ✅ con pendiente experimental | cliente OpenAI-compatible (`trust_env=False`), pipeline Map/Reduce por presupuesto, esquema/citas/inyección, cancelación y timeout; validación real con Qwen3-1.7B; D-10 abierta |
| M6.3 Lotes, prioridades y Live persistente | ✅ | cola deduplicada con aging, lotes atómicos y cancelación; persistencia Live idempotente con integridad y búsqueda posterior |
| M6.4 Búsqueda FTS5 | ✅ | triggers, filtros, `matched_field`, snippets, backfill y modo `LIKE` declarado |
| M6.5 Plantillas y exportaciones | ✅ | plantillas JSON cerradas, HTML escapado, hablantes y resumen con citas |
| M6.6 Validación integral | 🟡 | motores reales ASR/diarización/LLM y E2E completos; falta referencia humana de reuniones propias (D-09/D-10) |
| M6.7 Hardening (M6-R01…R22) | ✅ | admisión, deduplicación, cancelación, artefactos, retención, privacidad, grounding, diarización y evaluación; gates 573 backend / 9 skipped, 63 web, Playwright |
| M6.8 M6-R23 Cancelación efectiva de diarización | ✅ | proceso hijo con PID, timeout, `SIGTERM`→`SIGKILL`, espera a la salida, presupuesto tras terminar, temporales propios, JSON validado; determinista + sherpa-onnx real |
| M6.8 M6-R24 Garantía de no-starvation | ✅ | bonus mínimo 21 en análisis y ASR; validación con reloj simulado y rechazo de configuraciones insuficientes |
| M6.8 M6-R25 Temporales de escritura atómica | ✅ | limpieza de `.{32 hex}.{32 hex}.tmp` con patrón exacto, gracia en el barrido y limpieza al arrancar; archivos ajenos intactos |

**Decisiones implementadas:** diarización post-proceso sin GPU obligatoria; LLM
independiente del ASR y desactivado por defecto; persistencia Live solo opt-in;
datos derivados con la misma retención y borrado que el resto; admisión acotada,
aging y pools separados; proxy implícito prohibido. **Integrada en `main`** con
el PR #6 (merge `a4f2b27`).

**Límites declarados:** D-09 (diarización con reuniones reales consentidas),
D-10 (revisión humana de actas) y D-13 (falsos positivos de la heurística de
inyección). D-12 queda resuelta en ingeniería mediante terminación del proceso
hijo. La diarización de una hora no se declara validada.

## 7.5. M7 — Distribución (autorizado, en curso)

**Estado:** autorizado el 2026-12-12 desde `main` (`a4f2b27`); rama
`feat/m7-distribution`. Plan y criterios: [m7_plan.md](m7_plan.md). Objetivo
`0.1.0-alpha` (PEP 440 `0.1.0a0`), sin publicar en PyPI/GHCR ni crear releases
hasta la puerta del propietario.

| Tarea | Estado |
|---|---|
| M7.0 Diseño y contratos | ✅ | `docs/m7_plan.md` |
| M7.1 Empaquetado reproducible | ✅ | wheel/sdist deterministas, SPA y migraciones dentro del wheel, `voxmancer db`, instalación limpia; ver `docs/m7_packaging.md` |
| M7-R01…R06 Observaciones del empaquetado | ✅ | verificación aislada con procedencia y assets JS/CSS, arranque de producción con rechazo de esquema, locks de despliegue, extras reales, builds limpios y Python 3.11/3.12; ver `docs/m7_packaging.md` §7 |
| M7.2 Docker y Compose | ✅ | imagen multietapa por digest, no root, solo lectura, healthcheck, Compose con perfiles, transcripción real, persistencia y apagado ordenado; ver `docs/m7_docker.md` |
| M7.3 Instalación nativa | ✅ | `uv` + lock con hashes + wheel, systemd usuario/sistema como plantilla, proxy HTTPS y transcripción real desde el paquete instalado; ver `docs/m7_install.md` |
| M7.4 Seguridad y modelos | ✅ | auditoría Python/JS/imagen, base movida a Debian 13, SBOM, manifiestos con SHA-256, token `metrics`, Grafana con contraseña obligatoria y WebSocket proxy validado; ver `docs/m7_security.md` |
| M7.5 Backup y recuperación | ✅ | backup/verify/restore, rollback M6→alpha→M6 con datos, slot retenido hasta que el worker sale, temporales de diarización y `systemd-run --user`; ver `docs/m7_recovery.md` |
| M7.6 CI/CD | ✅ | workflows de validación, empaquetado y Docker con permisos mínimos y acciones fijadas por SHA; run `48995834486` y `49000130754` en verde; ver `docs/m7_ci.md` |
| M7.7 Soak de 8 h | ✅ | 28 800,4 s, 6 716 completados, 1 121 cancelados y 0 fallidos; 24 Live, 32 LLM y 1 diarización real; integridad `ok`, sin residuos; backup/restauración y transcripción nueva; ver `docs/benchmarks/m7_soak.md` y `docs/benchmarks/m7_soak_evidence.md` |
| M7.8 Documentación de usuario | ✅ | guía de inicio rápido autocontenida, README en inglés con capturas reales, Docker/nativo, CrispASR y modelos verificados, Live, diarización, LiteLLM/actas, API OpenAI, observabilidad, backup, actualización y resolución de problemas; experimentales marcadas; ver `docs/quickstart.md` |
| M7.9 Puerta de release | ✅ (candidata) | CHANGELOG, release notes, inventario, `SHA256SUMS`, SBOM actualizados, matriz de compatibilidad, informe de validación, riesgos y límites; artefactos desde `95026f2`; sin publicar; ver `docs/m7_review.md` y `docs/releases/artifacts.md` |

**Puerta de M7.4/M7.5 (2026-12-12):** 606 tests backend pasan, 10 omitidos; 63
tests web; 10 Playwright pasan y 2 se omiten; ruff, formato, mypy, `uv lock
--check`, Alembic `upgrade`/`check` e integridad SQLite en verde. Wheel y sdist
reproducibles; verificación aislada en Python 3.11/3.12; imagen base 676 885 611
B (revisión del commit de código de M7.5). Los hashes de los artefactos se
congelaron en M7.9. En esa fecha aún no se había ejecutado M7.6–M7.9 ni M4-B;
el estado posterior está en las puertas siguientes.

**Puerta de M7.7 (2026-12-13):** ventana continua de 28 800,4 s sobre el
commit de código `6914e59` (el HEAD del run, `4c5d0da`, solo añadía
documentación). 6 716 trabajos completados, 1 121 cancelados y 0 fallidos;
health p95 26,1 ms / p99 132,1 ms; RTF de pared p95 0,143 para audio ≥ 30 s;
RSS del API tras la primera hora −4,0 %; pico del árbol 1,74 GiB RSS / 1,68 GiB
PSS; RAM disponible mínima 1,55 GiB (peor de dos muestreadores; observador
1,72 GiB); crecimiento de datos 1,26 GiB; SQLite `ok`, WAL 0 B; 0 procesos
residuales y 0 temporales. Se cumplen los 18 criterios de éxito; la
trazabilidad criterio → evidencia está en `docs/benchmarks/m7_soak_evidence.md`.
Quedan dos excepciones documentadas que requieren aceptación explícita: el
último preflight sobre el código corregido duró 300 s, no 900 s (el de 900 s
existe pero es anterior a dos correcciones), y el espacio libre exacto al
cierre no se instrumentó (comprobación post-hoc: 83,46 GiB libres, muy por
encima de los umbrales). No se repite el soak. El veredicto `stable=False` de
M4 se conserva como referencia legacy (RSS desde el arranque +21,54 % y
crecimiento SQLite de 25 742 B/trabajo; M7.7 usa RSS tras la primera hora y
crecimiento total de disco). La primera ventana se interrumpió a las 5 h 22 min
al detener systemd el scope de la sesión del agente; su evidencia parcial queda
marcada y no se usa para el veredicto. Después del soak se corrigió un nombre
accesible del panel (solo frontend); la imagen final `sha256:0b70d058…0df4`
(676 906 925 B, revisión `5f4470f`) se reconstruyó y se validó con transcripción
real, health/ready, auth y backup. Gates finales: 628 tests backend, 63 web y
10 Playwright (2 omitidos); ruff, formato y mypy limpios.

**Cierre de M7 (2026-12-13):** el propietario aprobó M7.0–M7.9 sobre
`c9158a3` (CI `49156273664`) y aceptó las dos excepciones del soak: preflight
final de 300 s frente a los 900 s exigidos, y ausencia de medición exacta del
espacio libre al cierre (83,46 GiB post-hoc; criterio no evaluable en la
ventana). No se repite el soak ni se reescriben criterios o resultados;
`stable=False` de M4 se conserva. Ver `docs/m7_closure.md`. Se autoriza PR,
merge conservando historia, tag `v0.1.0-alpha` y GitHub Release prerelease; no
PyPI/GHCR.

**Puerta de M7.9 (2026-12-13):** candidata `0.1.0-alpha` (`0.1.0a0`)
construida desde el commit `95026f2` y validada. Wheel
`6664d8d8…cb822` (319 853 B) y sdist `f058f660…da6d7` (2 272 094 B)
reproducibles desde dos árboles limpios y wheel desde sdist; instalación
aislada en Python 3.11/3.12. Imagen local
`sha256:22c734c1…c7630` (676 912 219 B, revisión `95026f2`) con UID 10001,
health/ready 200, auth 401/200, SPA, transcripción real, Live, backup y
restauración. Gates: 628 tests backend (10 omitidos), 63 web, 10 Playwright (2
omitidos), ruff/formato/mypy limpios. Auditoría final: `pip-audit` sin
vulnerabilidades conocidas, `npm audit` 0, Trivy 3 críticas / 71 altas / 345
medias / 223 bajas / 47 desconocidas, 0 secretos en `dist/`. SBOM Python 56,
web 138 e imagen 332 componentes. `docs/m7_review.md` recoge el diff de
congelación `6914e59..HEAD` (solo frontend a11y, pruebas, harness, docs y
`.nvmrc`; sin cambios de backend) y las dos excepciones del soak que requieren
aceptación explícita. No se abrió PR, no se fusionó, no se creó tag/release y
no se publicó en PyPI/GHCR.

**Límites de la primera release:** Linux x86_64, sin GPU validada, un único nodo
y una única base SQLite; diarización y actas experimentales; D-09/D-10/D-13,
Q-14/Q-15, M5-AC11 y M4-B documentadas.

## 8. Bloqueos

| Bloqueo | Impacto | Responsable |
|---|---|---|
| R9700 no disponible | Sin validación GPU | Propietario (cuando exista) |
| Host de 11 GiB / sin AVX-512 | Cifras no representativas | M1/Fase B |
| Corpus natural sin validación humana | Q-14/D-02/M4-AC06 no pueden cerrarse | Propietario (no bloquea M5) |
| 2B F16 no viable en 11 GiB | Comparación F16 del 2B no medible | M4-B / hardware futuro |
| Whisper vía Transformers BF16 no viable | Fila S9 bloqueada en este host | M4-B / hardware futuro |
| RSS de API en el soak | `stable=False` por +26,3 % con meseta; investigado como escalón/allocator, sin fuga Python; criterio a revisar en M7 | M7 |
| Host objetivo no disponible | Sin baseline 9900X/R9700 ni GPU | Propietario (cuando exista) |

## 9. Evidencias consultadas

| Tema | Fuente |
|---|---|
| Model card 2.0 / Nano | Hugging Face `CohereLabs/cohere-transcribe-2.0{,-nano}` |
| API Transformers | `huggingface.co/docs/transformers/main/en/model_doc/cohere_asr_v2` |
| vLLM Cohere | `CohereLabs/cohere-transcribe-2.0-vllm` |
| GGUF | `cstr/cohere-transcribe-2.0-GGUF`, `cstr/cohere-transcribe-2.0-nano-GGUF` |
| CrispASR | `github.com/CrispStrobe/CrispASR` |
| Rust port | `github.com/second-state/cohere_transcribe_rs` |
| vLLM ASR/ROCm/XPU | `docs.vllm.ai` |
| ROCm/R9700 | `rocm.docs.amd.com`, `amd.com` |
| B50 | `intel.com` (ARK y datasheet) |
| LiteLLM | `docs.litellm.ai/docs/audio_transcription` |

## 10. Historial

| Fecha | Cambio |
|---|---|
| 2026-12-08 | M0 creado y commiteado (`dc38a14`), push a `origin/main`. |
| 2026-12-08 | Q-01..Q-06 aprobadas; ADR 0002–0005; M0 cerrado; M1 iniciado. |
| 2026-12-08 | Confirmado que la R9700 es hardware futuro; M1 pasa a CPU-only. |
| 2026-12-08 | M1 core: audio, adaptador CrispASR, exportadores, CLI y benchmark; primer resultado CPU. |
| 2026-12-09 | Q-08..Q-10 aprobadas; auditoría de M1 superada; M1 cerrado y M2 iniciado. |
| 2026-12-09 | M2 implementado: API, SQLite/Alembic, cola, auth, retención y métricas (62 tests + 6 integración). |
| 2026-12-09 | M2.13: hardening R01–R16, migración de eventos, E2E real con CrispASR, 90 tests recogidos. |
| 2026-12-10 | Segunda revisión aceptada; R17–R22 resueltos; 109 tests (103 + 6 integración omitidos; 109/109 con artefactos reales). M2 cerrado y push autorizado. |
| 2026-12-10 | M3 iniciado: ADR 0011, audio autenticado con Range, edición de transcripción, `/stats`, `/system` ampliado y servido SPA opcional. |
| 2026-12-10 | M3 web completo: M3.1–M3.6, 34 tests unitarios, 5 E2E, axe A/AA, capturas y validación real con CrispASR (API y navegador). Timestamps de API normalizados a UTC. |
| 2026-12-10 | M3 aprobado y publicado (`2ef4a80`); M3-R01..R07 registrados; M3-R06 corregido. M4-A iniciado: diseño experimental y observabilidad. |
| 2026-12-10 | M4.0 completado: `docs/m4_plan.md`, protocolo v0.2, esqueleto de informe y ADR 0012. |
| 2026-12-10 | M4.1 implementado: métricas de sistema/inferencia, fases, RTF ponderado, RTFx, RSS de inferencia, disponibilidad GPU honesta y tests. |
| 2026-12-10 | M4-E02 ejecutado: Nano Q8_0 vs Q4_K en 40 clips FLEURS; Q4_K ~9,6 % menos tiempo de motor y ~42 % menos RSS, sin diferencia de WER demostrable. |
| 2026-12-10 | M4.7 UI: dashboard con RTF ponderado y recursos; Grafana opcional; capturas actualizadas. |
| 2026-12-10 | M4-E06 real: 21/21 jobs, codo de concurrencia en 2; M4.6 con perfiles preliminares. |
| 2026-12-10 | M4-E05: set técnico sintético (30 clips) y `term_recall`; WER 5,2–5,6 %, comandos Linux 55–58 %; Q-14 natural sigue abierto. |
| 2026-12-10 | M4-E09 soak 10 min: 658 jobs, 492 completados, 166 cancelados, 0 fallos, 0 residuos; DB+WAL supera el umbral de 5 MiB (6,28 MB = 5,99 MiB) pero se checkpointa a 0 al apagar. |
| 2026-12-11 | M4-A: descarga y registro de modelos (Cohere Nano F16/Q8_0/Q4_K, 2B Q4_K/Q8_0, Whisper turbo); pesos fuera de Git. |
| 2026-12-11 | M4-R01/R02/R06: margen de no inferioridad, RSS por ejecución (árbol + `VmHWM` + PSS) y etiquetas de caché; suite en verde. |
| 2026-12-11 | M4-E04/E05: 40 FLEURS + 30 sintéticos + 60 naturales; Q4_K no inferior en WER, términos inconclusos en natural; 2B mejor en técnico; Whisper peor en FLEURS. |
| 2026-12-11 | M4-E06: 12 configuraciones, 420 jobs, 0 fallos; hilos sin efecto, escalado hasta 4 jobs, codo práctico en 2. |
| 2026-12-11 | M4-E01: contraste independiente; RSS del proceso y CPU pasan, RSS de inferencia falla y se documenta como deuda M4-R07. |
| 2026-12-11 | M4.5 corregido: CrispASR `--server` existe y se midió; ADR 0015 mantiene el CLI por garantías de cancelación/timeout/observabilidad. |
| 2026-12-11 | M4.7: token de reproducción de audio (ADR 0014), histórico persistente, lease acceso/borrado y player con Range; 82 tests API + 39 web. |
| 2026-12-11 | M4-E09: recuperación tras crash (2 jobs fallidos, nuevo job completado, integridad OK, 0 huérfanos) y fallos/timeouts inyectados (67+34) sin caída del servicio. |
| 2026-12-11 | M4-E09 soak 2 h: 4 756 jobs, 3 566 completados, 1 190 cancelados, 0 fallos; DB 10 805 B/job, WAL 0 tras checkpoint, integridad y retención OK; `stable=False` solo por RSS de API (+26,3 %, meseta desde el minuto 90). |
| 2026-12-11 | Revisión final M4-A: probe de memoria opt-in y prueba carga/reposo. RSS de API: escalón +21,9 MiB y meseta; +1,28 MiB entre reposos, `tracemalloc` +1,8 KiB, mapas del manager a 0. Sin fuga lineal; `stable=False` se conserva. |
| 2026-12-11 | Observabilidad corregida: `inference_rss_bytes` (motor), `pipeline_rss_bytes` (descendientes), `ffmpeg_rss_bytes`, `process_rss_bytes`; contraste independiente 13/13, `ffmpeg` no disponible por vida corta. |
| 2026-12-11 | Hilos: clip de 128,8 s, `--threads` 1/2/4/8 → 8,72–8,96 s, 4,43–4,46 cores, 4 hilos calientes fijos; OMP/OpenBLAS no lo cambian. Causa exacta abierta; no se tocó el host. |
| 2026-12-11 | 2B Q4_K en natural: 0,45 % WER, 0,28 % CER, 98,84 % `term_recall`, 2 431 MiB; no inferior a 2B Q8_0 y mejor que Nano. Se corrige el signo de `term_recall` (tasa de fallo; natural +1,16 pp = recall −1,16 pp, inconcluso). |
| 2026-12-11 | Perfiles candidatos Eco/Balanced/Quality Lite/Quality/Benchmark en `deploy/profiles/` + validador; default sin cambiar. Host objetivo documentado con baseline CPU-only y separación por `host_id`; sin mediciones del 9900X/R9700. |
| 2026-12-11 | Q-14: procedimiento de revisión humana y conjunto de conversación técnica real (30 extractos de 12 s, Bricolabs #07, CC BY-SA 4.0) con referencias borrador ASR; no es oro. |
| 2026-12-11 | Gates finales: 417 backend passed / 8 skipped, 40 web, ruff/format/mypy/Alembic limpios. |
| 2026-12-11 | **M4-A aprobado y cerrado** por el propietario; limitaciones y excepciones en `docs/m4_closure.md`. Perfiles aprobados como seleccionables; default global sin cambiar (1 job). Balanced recomendado para hardware comparable. |
| 2026-12-11 | M4-A integrado en `main` con el merge `c869e7a` (PR #3); sin force push y con trazabilidad de commits. M5 autorizado en `feat/m5-live-transcription`. |
| 2026-12-11 | M5.0: `docs/m5_plan.md`, protocolo WebSocket v1 y ADR 0016–0018 (protocolo, VAD, presupuesto de ejecución). |
| 2026-12-11 | M5 backend: paquete `voxmancer.live` (tickets, VAD de energía, segmentador, sesión, manager), endpoint `/api/v1/live` y métricas live; 464 backend passed / 8 skipped. |
| 2026-12-11 | M5 UI: `/live` con AudioWorklet, resampler 16 kHz, VAD, nivel, parciales/definitivos, copia, TXT/SRT/JSON y grabación local opt-in; 57 web passed. |
| 2026-12-11 | M5 validación: replay falso 4 s y CrispASR real 6 s a 1×; final 1,34 s, primer parcial 2,90 s, RTF 0,293; VAD comparado con Silero (ADR 0017). |
| 2026-12-11 | M5 sesión sostenida: 600 s con motor falso, 6 000 frames, 86 finales, 344 parciales, 0 rechazos/errores, p95 final 0,155 s; texto live idéntico al archivo completo en el clip real de 6 s. Falta sesión real de 10 min. |
| 2026-12-11 | M5.10 revisión técnica: M5-R01…R12 resueltos en código y tests. Presupuesto global+por motor, finalización esperada, integridad `completed_incomplete`, reloj con gaps/pausas, tickets/origin/proxy, cola crítica, límites de grabación y E2E Live con micrófono sintético. Gates: 486 backend / 8 skipped, 61 web, 2 E2E Live; ruff/format/mypy limpios. M5 no cerrado. |
| 2026-12-11 | M5 integrado en `main` con el merge `9925dc9c0a23c3590389229850b87ecdb22e44e2` (PR #4), sin force push. Cierre de ingeniería con la excepción de M5-AC11. |
| 2026-12-11 | Revisión final M5.10: R13 tickets consumidos acotados; R14 revisión de 8 vacíos (candidatos ruido/voz de fondo, sin reclasificar); R15 deuda D-08 por orden global→motor; R16 latencia separada sesión/voz/inicio de inferencia/cola/definitivo. Final-only pasa a modalidad predeterminada. Silero V5 opcional comparado en 10 min: 70/3 vacíos frente a 99/8, pero 47,5 % de edición vs 16,1 % y más CPU/RSS; no adoptado. Gates: 491 backend / 8 skipped, 61 web, E2E Live; ruff/format/mypy/Alembic limpios. Cierre de ingeniería aceptado con la excepción de M5-AC11; PR #5 integrado en `main` (`1d33c2c`). |
| 2026-12-11 | M5-AC11 con voz real: micrófono 600 s, 272 s enviados, pausa intencionada 336,2 s registrada como `paused` y sesión `complete` (60/60); WAV local de 600 s. Replay continuo de 10 min: 6000 frames, 91/99 finales, 8 vacíos, 209 parciales, 0 rechazos/errores, p95 final 2,45 s, primer parcial 6,82 s, RTF único 0,462, amplificación 1,61×. Final-only: mismo texto, p95 1,43 s, RTF único 0,141. Job de 61,4 s concurrente y desconexión durante inferencia real sin residuos. Sin WER/CER humano ni RAM/CPU. |
| 2026-12-11 | **M5 cerrado** con la excepción explícita de M5-AC11; PR #4 y PR #5 integrados en `main` (`1d33c2c`). Se aceptan M5-R13–R16, final-only por defecto, VAD de energía por defecto, Silero como adaptador opcional no adoptado y la conservación de resultados negativos. |
| 2026-12-11 | **M6 autorizado** en `feat/m6-advanced-features`. M6.0: `docs/m6_plan.md`, ADR 0020–0025 (diarización, LLM, ciclo de vida de derivados, lotes/prioridades, persistencia Live, búsqueda/plantillas), FR-80..FR-91, NFR-17..NFR-20 y riesgos R-33–R-39. |
| 2026-12-11 | M6.1–M6.5 implementados en `feat/m6-advanced-features`: diarización opcional, LLM con esquema/citas/cancelación, lotes con prioridad, persistencia Live opt-in, búsqueda FTS5, plantillas/exportaciones y UI asociada. Migración `a1c9e5b7d2f4` con upgrade/downgrade; **543 backend / 9 skipped, 63 web**; ruff/format/mypy/Alembic limpios. M6.6 pendiente de benchmarks reales y revisión; sin merge. |
| 2026-12-12 | **M6.7 hardening** autorizado e implementado: admisión acotada y deduplicada, pools por tipo, aging, cancelación y artefactos atómicos, retención TTL=0 con purga de derivados, `trust_env=False`, proxy explícito, `finish_reason`, grounding por bloque, inyección descartada, diarización con NumPy/límites/semántica de hablantes, evaluación húngara y búsqueda original/editada. Migración `c4d8f1a2b3e5`; gates **573 backend / 9 skipped, 63 web, Playwright 10+2**; ruff/format/mypy/typecheck/build/Alembic limpios. |
| 2026-12-12 | Validación real: `sherpa-onnx` 2.0.4 con 1/2/3/5 voces (DER 0–10 % con número exacto; auto subdetecta; RTF 4,6–30 %; RSS ≈290 MiB), Qwen3-1.7B con llama.cpp (43 s reunión corta, 177 s Map/Reduce; cobertura pobre, fechas/responsables no verificados eliminados, 3 afirmaciones inyectadas descartadas), E2E ASR real→diarización→LLM→FTS5→exportación→TTL=0/borrado y Live persistido→LLM. D-09/D-10/D-12/D-13 abiertas; sin merge. |
| 2026-12-12 | **M6.8 / M6-R23:** diarización aislada en proceso hijo con PID registrado, timeout, `SIGTERM`→`SIGKILL`, espera a la salida, liberación del presupuesto solo al terminar, temporales en directorio propio y JSON validado. Pruebas deterministas de cancelación/timeout/parcial/caída/recuperación y prueba real con sherpa-onnx. D-12 resuelta en ingeniería; D-09/D-10/D-13 siguen abiertas. |
| 2026-12-12 | **M6.8 / M6-R24:** el bonus de aging pasa a un mínimo de 21 (> rango -10..10) en las colas de análisis y ASR; el scheduler ASR usa `AgingPriorityQueue`. Configuraciones que no garantizan la salida de la prioridad mínima se rechazan al arrancar. Prueba determinista con reloj simulado y prioridad máxima llegando en cada paso. |
| 2026-12-12 | **M6.8 / M6-R25:** la limpieza de huérfanos elimina temporales `.{32 hex}.{32 hex}.tmp` de la escritura atómica de derivados. El patrón es exacto (no borra archivos arbitrarios), el barrido respeta la gracia de mtime y el arranque recupera la interrupción entre escritura y `os.replace`. |
| 2026-12-12 | **Validación final M6.8:** 587 backend passed / 10 skipped, 63 web, Playwright 10+2, `ruff check`, `ruff format --check` (169 archivos), `mypy` (69 archivos), `uv lock --check`, `alembic check` y `PRAGMA integrity_check` correctos. D-12 resuelta en ingeniería; D-09/D-10/D-13 abiertas; sin merge. |
| 2026-12-12 | **Cierre de M6 aprobado** con M6-AC13 parcial. Se aceptan M6-R23/R24/R25 y D-12 (terminación del proceso hijo). Se autoriza un único PR `feat/m6-7-hardening-review` → `main` con merge conservando historia. Limitaciones D-09/D-10/D-13, diarización de una hora, Qwen3-1.7B negativo, Q-14/Q-15, M5-AC11 y M4-B permanecen documentadas. |
| 2026-12-12 | **M6 integrado en `main`:** PR #6 fusionado con merge commit `a4f2b27` (nuevo HEAD de `main`), historia conservada y sin force push. `feat/m6-7-hardening-review` (`953eb3d`) y `feat/m6-advanced-features` (`f460762`) se conservan. |
| 2026-12-12 | **M7.0:** `docs/m7_plan.md` con plataformas (Linux x86_64), Python 3.11/3.12, Node 22, dependencias, distribución nativa/Docker, modelos externos, configuración, migraciones, backup, seguridad, CI, soak y aceptación de `0.1.0-alpha`. |
| 2026-12-12 | **M7.1:** versión `0.1.0a0`; `tools/build_release.py` construye wheel y sdist deterministas con SPA y migraciones empaquetadas; `voxmancer db upgrade/current`; `THIRD_PARTY_NOTICES.md`; `tools/verify_wheel.py` valida CLI, migraciones, `/health`, SPA y extras en un venv limpio. PyPI devuelve 404 para `voxmancer`; no se publica. |
| 2026-12-12 | **M7-R01…R06:** verificación del wheel desde directorio ajeno al repo, sin `PYTHONPATH`/`VOXMANCER_*`, con procedencia de migraciones/SPA, assets JS/CSS hasheados, rechazo de esquema vacío/desconocido, arranque con auth, extras instalados e importados, `hatchling==1.33.0` fijado, dos árboles limpios + wheel offline desde sdist, locks con hashes y Python 3.11/3.12 separados. |
| 2026-12-12 | **M7.2:** imagen multietapa CPU-first por digest (630 MiB), usuario 10001, root fs de solo lectura, `cap_drop: ALL`, tini con señales y salida 0, healthcheck, SPA/migraciones dentro, CrispASR/modelos por montaje ro y validación en entrypoint. Compose con perfiles Prometheus/Grafana y LiteLLM. Verificado: migración explícita y rechazo de esquema vacío, auth 401/200, transcripción real CrispASR + Nano Q4_K, persistencia tras reinicio, cancelación sin residuos, parada ordenada con trabajo activo (585 ms) y observabilidad (`up`, Grafana 12.4.0). |
| 2026-12-12 | **M7.4:** env file explícito para Docker, variantes base/silero/diarización/all (646–835 MiB), Grafana sin contraseña por defecto, token `metrics`, WebSocket con `Host`/`X-Forwarded-*` en el upgrade, manifiestos de CrispASR/Cohere/Silero/Sherpa y auditoría (pip-audit, npm audit, Trivy, SBOM CycloneDX). Base Debian 13/ffmpeg 7.1 tras reducir 19→3 críticas y 546→71 altas; residuales documentadas. |
| 2026-12-12 | **M7.5:** `voxmancer backup create/verify/restore` (servicio detenido, SQLite por API, hashes, rutas reescritas, FTS5), rollback M6→alpha→M6 con historial y transcripción posterior, slot de análisis retenido si el worker excede la gracia, limpieza de `voxmancer-diar-*`, prueba de hijo que ignora SIGTERM y unidad de usuario transitoria (inicio, reinicio, SIGTERM, sin residuos). Sandbox de montaje no verificable sin privilegios. |
| 2026-12-13 | **M7.7:** soak continuo de 8 h con Nano Q4_K real, Live, diarización, LLM simulado, cancelaciones, retención y concurrencia; 0 fallos, integridad correcta, sin residuos, backup/restauración y transcripción nueva. Ventana previa interrumpida documentada. |
| 2026-12-13 | **M7.8/M7.9:** guía de inicio rápido, README con capturas reales, CHANGELOG, release notes, inventario de artefactos, `SHA256SUMS`, SBOM actualizados, matriz de compatibilidad y `docs/m7_review.md`; artefactos desde `95026f2`; imagen candidata validada con CrispASR real, Live y backup/restore; auditoría final sin vulnerabilidades Python/JS conocidas y CVEs de imagen documentadas. Sin publicar. |
| 2026-12-12 | **M7.6:** GitHub Actions con `contents: read`, acciones por SHA, Python 3.11/3.12, ruff/formato/mypy/pytest, Alembic e integridad, vitest/typecheck/build, wheel/sdist con verificación de contenido e instalación externa, y smoke Docker con motor fake. Workflow real separado, manual y self-hosted. Runs `48995834486` y `49000130754` en verde. |
| 2026-12-12 | **M7-R15…R21:** rutas restauradas confinadas por componentes, TAR sin duplicados/no canónicos/tipos no permitidos, extracción con hash en el mismo descriptor, publicación atómica, documentación de reproducibilidad, hash del motor antes de ejecutarlo, auditoría de imágenes opcionales y procedencia completa del embedding. Se corrigió además una fila huérfana de `normalized_wav` al cancelar y los sidecars SQLite del backup. |
| 2026-12-12 | **Reinicio del anfitrión y evidencias persistentes:** el reinicio programado vació `/tmp/opencode`; no se atribuye a OpenCode ni a otro proceso sin evidencias. Se creó `<validation-dir>` (0700, ficheros 0600) fuera del repositorio con motores, los cinco GGUF, segmentación, embedding, Silero, manifiestos, fixtures sintéticos, resultados y logs. CrispASR 0.8.57 se recuperó de la release fijada con el mismo SHA-256 (`4d29d4c2…5f3b`); el embedding de diarización recuperó el hash completo (`f1ee61be…a1498`), que coincide con el valor truncado de M6. Los nueve manifiestos pasan `--strict`. No se reconstruye la copia de recuperación perdida. |
| 2026-12-12 | **M7.3:** instalación nativa aislada con `uv` + `release.lock` con hashes + wheel `--no-deps`; enlace `venv -> venv-0.1.0a0`; venv 77 MiB. Verificado `--version`, migración a `c4d8f1a2b3e5`, clave, transcripción real desde el paquete instalado (CrispASR 0.8.57 + Nano Q4_K), arranque con `EnvironmentFile`, `/health`/`/ready`, auth 401/200, SPA y SIGTERM sin residuos. Plantillas systemd de usuario y sistema verificadas con `systemd-analyze` (RC 0) y proxy nginx con TLS/WebSocket validado con `nginx -t`; sin `sudo`, sin instalar unidades. |
| 2026-12-13 | Corrección Docker FR-02, ADR 0027. FFmpeg mínimo, Trivy 3→0 críticas y 71→47 altas, inventario CycloneDX y bloqueo de críticas en CI. Variante all sin críticas e imports correctos. Siete formatos con CrispASR, 198 mediciones intercaladas, menor p50 y p95 en los once casos. Smoke Docker con motor falso, actionlint, Ruff y mypy correctos. Pytest 3.11 con 628 aprobadas y 10 omitidas, 18 pruebas de audio aprobadas en 3.12. Sin publicación. |
| 2026-12-13 | Emergencia v0.1.0-alpha.1 desde v0.1.0-alpha. Versión 0.1.0a1 y nueva etiqueta local de Compose. La exportación limpia detectó node_modules en el sdist y el directorio de muestras de BuildKit con modo 0700. Se excluye web/node_modules y CI prepara el directorio de tonos con modo 0755 para UID 10001. Ver docs/releases/0.1.0-alpha.1.md. |
