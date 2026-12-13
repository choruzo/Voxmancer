# M7 — Distribución y preparación de release

**Estado:** autorizado el 2026-12-12. Objetivo de versión: **`0.1.0-alpha`**
(versión PEP 440 `0.1.0a0`). **No se publica** en PyPI, GHCR ni como release
hasta la puerta de revisión del propietario.

**Base:** `main` (`a4f2b27`, cierre de M6 con M6-AC13 parcial).
**Rama:** `feat/m7-distribution`.
**Alcance:** empaquetado, despliegue y documentación. No se añaden
funcionalidades de producto ajenas a la distribución.

## 1. Principios

1. **Reproducible:** versiones fijadas, build documentado y verificable, sin
   rutas del desarrollador dentro de los artefactos.
2. **Privado por defecto:** escucha en `127.0.0.1`, sin telemetría, sin
   descargas automáticas de modelos, secretos solo por entorno o fichero.
3. **CPU-first:** la primera release no declara soporte GPU validado.
4. **Sin servicios permanentes:** las plantillas systemd se entregan como
   ficheros; no se instalan ni activan servicios del anfitrión sin permiso.
5. **Evidencia:** cada tarea deja pruebas, diff revisado y commit independiente.

## 2. Plataformas soportadas

| Plataforma | Estado en 0.1.0-alpha |
|---|---|
| Linux x86_64, instalación nativa con `uv` | **Soportada** |
| Linux x86_64, Docker/Compose | **Soportada** |
| Linux arm64 | No validada; no se declara soporte |
| macOS / Windows | No soportadas en esta release |
| GPU (ROCm/CUDA/oneAPI) | No validada (M4-B sigue bloqueada por hardware) |

El único host medido es un AMD Ryzen 7 7730U (16 hilos, 11 GiB). Los resultados
de `docs/benchmarks/` corresponden a ese host y **no se extrapolan** a otros
procesadores.

## 3. Versiones de Python y Node

- **Python de ejecución:** 3.11 y 3.12 (el proyecto declara `>=3.11`). La imagen
  Docker fija **3.12**. Ambos se validan por separado en M7-R06
  (`tools/verify_wheel.py --python 3.11 --python 3.12`).
- **Node:** LTS fijada en `.nvmrc` (`v22.23.2`), solo para construir el frontend.
  El runtime Python no necesita Node.
- **Gestor Python:** `uv` con `uv.lock` versionado; `pip` solo dentro de un
  entorno virtual para validar el wheel.
- **Herramientas de build fijadas:** `hatchling==1.33.0`, `uv 0.13.14`, npm
  `10.9.8`. `tools/build_release.py` registra las versiones usadas y
  `tools/repro_build.py` demuestra bytes idénticos desde árboles limpios.
- **Despliegue reproducible:** `deploy/requirements/release.lock` y
  `release-extras.lock` (con hashes) se generan desde `uv.lock`. `pip install
  voxmancer` sin restricciones no es reproducible por sí solo; se documenta la
  diferencia.

## 4. Dependencias

### 4.1. Runtime obligatorio

Las de `pyproject.toml`: FastAPI, Uvicorn, SQLAlchemy asíncrono, Alembic,
aiosqlite, pydantic-settings, python-multipart, argon2-cffi, prometheus-client y
httpx.

### 4.2. Extras opcionales

- `silero`: `onnxruntime` y `numpy` para el VAD Silero.
- `diarization`: `sherpa-onnx` y `numpy` para diarización local.
- `dev`: pruebas.

La ausencia de un extra debe degradar la función con un motivo explícito, no
impedir el arranque.

### 4.3. Dependencias del sistema

- `ffmpeg` y `ffprobe` para decodificar audio. Se documenta la versión mínima
  verificada y no se redistribuyen binarios sin revisar su licencia.
- Binario CrispASR y pesos GGUF **fuera** del paquete y de la imagen.

## 5. Arquitecturas de CPU

- Objetivo soportado: **x86_64 Linux**.
- El binario CrispASR y sus pesos determinan los requisitos de instrucciones;
  se documentará el conjunto mínimo exigido por el binario que se distribuya,
  sin afirmar compatibilidad con CPUs no probadas.
- El perfil por defecto es conservador: 1 trabajo concurrente y 4 hilos de
  transcripción, ajustable por entorno.
- No se declara soporte de ARM, AVX-512 ni aceleradores hasta medirlo.

## 6. Distribución

### 6.1. Nativa

- Instalación aislada con `uv` y `uv.lock`.
- Directorio de datos único (`VOXMANCER_DATA_DIR`) para SQLite, audio,
  artefactos, trabajo y temporales.
- Migración explícita antes de arrancar.
- Plantillas systemd de usuario; servicio de sistema solo como opción
  documentada.
- Procedimiento de actualización, rollback y desinstalación sin borrar datos
  por sorpresa.
- Instalación reproducible con `deploy/requirements/release.lock` (o `uv sync
  --frozen`); `pip` sin restricciones queda documentado como no reproducible.

Implementado y validado en `docs/m7_install.md` y `docs/m7_recovery.md`:

- `uv venv` + `release.lock` con hashes + wheel `--no-deps`; venv ≈77 MiB.
- Enlace estable `venv -> venv-<versión>` para actualización/rollback sin
  sobrescribir el entorno en caliente.
- `voxmancer backup create|verify|restore` con servicio detenido, SQLite por API
  de backup, manifiesto con SHA-256 y restauración que reescribe rutas.
- Rollback probado desde una instalación M6 (`0.0.0`) a la alpha y vuelta,
  con recuperación de historial, audio, transcripciones, artefactos y FTS5.
- Plantillas `deploy/systemd/voxmancer.service` (sistema) y
  `voxmancer.user.service` (usuario) con `Type=exec`, `Restart=on-failure`,
  `KillMode=mixed`, `TimeoutStopSec=45s`, `SuccessExitStatus=SIGTERM`,
  `UMask=0077`, `ProtectSystem=strict` y rutas de escritura limitadas.
- Proxy HTTPS de ejemplo en `deploy/nginx/voxmancer.conf.example` con WebSocket,
  límite de subida, timeouts, `X-Forwarded-*` y aviso de contexto seguro para
  micrófono.
- Sin `sudo`, sin instalar ni activar unidades en el host.

### 6.2. Docker

- Imagen **CPU-first**, build multietapa, base fijada por digest.
- Usuario no root, dependencias mínimas, frontend integrado en la imagen.
- `HEALTHCHECK` contra `/health`.
- Volúmenes persistentes para datos y modelos; los modelos **no** van dentro de
  la imagen.
- Configuración por entorno; secretos por fichero o entorno, nunca en la imagen
  ni en `docker-compose.yml`.
- Límites de CPU/RAM configurables.
- Apagado ordenado (SIGTERM) y migración como paso explícito.
- Un único scheduler por base SQLite (el `InstanceLock` lo impide).
- Compose con Voxmancer como servicio principal; Prometheus y Grafana
  opcionales; LiteLLM opcional.

Implementado en `deploy/docker/Dockerfile` y `compose.yaml`; procedimiento,
matriz de validación y límites en `docs/m7_docker.md`.

- Multi-stage: Node construye la SPA y desaparece; Python 3.12 instala el lock
  con hashes y construye el wheel; el runtime solo lleva Python, ffmpeg, tini y
  el venv.
- Bases por digest: `python:3.12-slim-bookworm`, `node:22-bookworm-slim`,
  `ghcr.io/astral-sh/uv:0.13.14`.
- `tini -g -e 143` como PID 1; `read_only`, `cap_drop: ALL`,
  `no-new-privileges`, `/tmp` en tmpfs, puerto en loopback, auth obligatoria.
- El entrypoint valida binario/modelo, imprime versión y SHA-256 de CrispASR y
  falla con un mensaje accionable si faltan.
- Compose incluye perfiles `observability` (Prometheus + Grafana) y `litellm`.
- Tamaño medido en M7.4/M7.5: base ≈646 MiB, `all` ≈835 MiB; ffmpeg 7.1.6
  (Debian 13). La imagen completa no es bit-reproducible por los paquetes
  `apt` (el wheel sí).

## 7. Gestión de modelos

- Los modelos viven en un directorio externo (`VOXMANCER_MODELS_DIR`).
- Manifiestos con: identificador, revisión, licencia, URL de procedencia,
  tamaño, SHA-256 y runtime compatible.
- **No hay descarga automática al arrancar.** Cualquier descarga será un paso
  explícito y autorizado por el operador.
- **No se versionan pesos en Git** ni se redistribuyen sin verificar licencia.

## 8. Configuración

- Variables con prefijo `VOXMANCER_`, validadas con Pydantic Settings al
  arrancar; un valor inválido impide arrancar con un error claro.
- Secretos (API keys, claves de LLM) solo por entorno o fichero de secretos.
- Valores por defecto seguros: `127.0.0.1`, auth exigida si se expone en red,
  CORS no abierto, LLM y diarización desactivados.
- La configuración efectiva no se registra en logs con secretos.

## 9. Migraciones

- Alembic es la fuente de verdad del esquema.
- La migración es un **paso explícito** (`alembic upgrade head`), no implícita
  en el arranque de la API.
- Antes de migrar se exige copia de seguridad.
- Un único proceso puede usar una base SQLite; el bloqueo de instancia evita
  dos schedulers.
- Se documenta el downgrade solo hasta donde la migración lo soporte; el
  rollback recomendado es restaurar la copia.

## 10. Actualizaciones

1. Parar el servicio.
2. Copia consistente de SQLite y artefactos.
3. Instalar la nueva versión en un entorno aislado.
4. Ejecutar migraciones.
5. Arrancar y comprobar `/health` y `/api/v1/system`.
6. Si falla, restaurar copia y volver a la versión anterior.

No se actualiza con la base en uso por dos versiones a la vez.

## 11. Backup y recuperación

- **SQLite:** copia en línea con la API de backup de SQLite (o
  `sqlite3 .backup`) que incluye el WAL; no se copia el `.db` a mano con el WAL
  activo.
- **Artefactos:** copia del directorio de artefactos coherenciada con la base;
  se documenta la ventana en la que un artefacto puede no tener fila.
- **Restauración:** base + artefactos + audio en un directorio temporal,
  verificación de integridad y arranque de prueba.
- **Interrupción:** se prueba la recuperación con un worker que excede su
  periodo de gracia durante la cancelación; **no se libera capacidad de
  ejecución mientras queden procesos asociados activos**.
- **Temporales de diarización:** se prueba la recuperación tras la caída
  abrupta del proceso principal.
- Todas las pruebas se hacen sobre instalaciones y bases **temporales**.

Implementado y validado en `docs/m7_recovery.md`:

- Backup de servicio detenido con `InstanceLock`, SQLite por API de backup,
  audio/artefactos/work, manifiesto con SHA-256 y archivo `0600`.
- Restauración sobre directorio vacío con verificación previa, integridad
  SQLite/FTS5, reescritura de rutas y comprobación de ficheros referenciados.
- Actualización M6 → alpha y rollback con recuperación de datos y transcripción
  posterior.
- El slot de análisis no se libera al expirar la gracia si el worker sigue vivo;
  se libera en un `done callback`. Temporales de diarización y trabajos
  interrumpidos se recuperan al arrancar.

## 12. Seguridad de distribución

- Auditoría de dependencias Python y JavaScript y de licencias de código y
  modelos.
- SBOM si existe un procedimiento reproducible sencillo.
- Permisos de ficheros de datos y secretos restrictivos.
- Endpoints y CORS revisados; sin exposición pública por defecto.
- HTTP/WebSocket detrás de proxy inverso con TLS; se documentan los requisitos
  para captura de micrófono (contexto seguro) y WebSockets.
- Logs sin audio, transcripciones, rutas de audio ni secretos.

Implementado y auditado en `docs/m7_security.md`:

- `pip-audit` 2.10.1: sin vulnerabilidades conocidas en las 50 dependencias
  (obligatorias + extras); `npm audit`: 0 en 163 paquetes.
- Trivy 0.58.1: base movida de Debian 12/ffmpeg 5.1 (19 críticas, 546 altas) a
  Debian 13/ffmpeg 7.1 (3 críticas, 71 altas) con `apt-get upgrade`.
- Manifiestos de motor y modelos con revisión, URL, licencias separadas
  (código/pesos/derivado), tamaño y SHA-256; verificación explícita con
  `tools/verify_manifests.py --strict`.
- Token de Prometheus con scope `metrics`; contraseña de Grafana obligatoria;
  secretos de Compose documentados como bind mounts, no cifrado.
- SBOM CycloneDX de Python, web e imagen en `deploy/sbom/`.

## 13. CI/CD

GitHub Actions con trabajos separados:

- Rápidos: `ruff check`, `ruff format --check`, `mypy`, `pytest`,
  `vitest`, `tsc`, build del frontend, `alembic check`, build de wheel/sdist.
- Integración: motores reales solo cuando haya modelos locales; **no se
  descargan modelos grandes en cada ejecución**.
- Imagen: build y smoke test local; sin publicar imágenes.
- Sin secretos en workflows; permisos mínimos.

## 14. Soak de ocho horas (M7.7)

Criterios definidos **antes** de empezar y registrados sin modificarlos después:

- Carga mixta: ASR, Live reproducible, diarización, cancelaciones, retención,
  recuperación y fallos controlados.
- Medición de RSS/PSS, CPU, RAM disponible, procesos, temporales, SQLite/WAL,
  errores, latencia, throughput, crecimiento e integridad.
- LLM real opcional; si su coste compromete el host, se usa un proveedor de
  prueba claramente identificado.
- Se conserva el histórico `stable=False` de M4 y se registra cualquier aborto
  con su motivo.
- No se comprometen otros servicios ni la estabilidad del anfitrión.

## 15. Documentación de usuario (M7.8)

Guía de inicio rápido y páginas para: Docker, instalación nativa, primer modelo,
primera transcripción, Live, diarización, LiteLLM, actas/resúmenes, API
compatible con OpenAI, Prometheus/Grafana, seguridad, retención, actualización y
resolución de problemas. README con capturas reales y funciones soportadas;
experimentales marcadas. Guía de hardware separando mediciones de estimaciones.

## 16. Criterios de aceptación

| Tarea | Criterio de salida |
|---|---|
| M7.0 | Este documento revisado; plataformas, límites y aceptación explícitos |
| M7.1 | Wheel y sdist construidos; instalación limpia; extras; frontend en el wheel; CLI; licencias/avisos; sin rutas privadas; nombre comprobado; sin publicar |
| M7.2 | Imagen reproducible multietapa, no root, healthcheck, volúmenes, sin modelos ni secretos; Compose principal y perfiles opcionales; sin GPU declarada |
| M7.3 | Procedimiento nativo completo (instalar, configurar, migrar, arrancar, parar, actualizar, desinstalar), plantillas systemd sin activar, proxy HTTPS documentado |
| M7.4 | Auditoría de dependencias/licencias/credenciales/permisos; SBOM si es viable; manifiestos de modelos con SHA-256; sin pesos en Git |
| M7.5 | Backup/restauración/actualización/rollback probados en bases temporales; recuperación de trabajos, huérfanos y temporales; caso de gracia excedida |
| M7.6 | CI con trabajos rápidos e integración separada; build de paquete e imagen; smoke tests; sin secretos ni publicación |
| M7.7 | Soak de 8 h con criterios previos y resultados medidos; aborto registrado si ocurre |
| M7.8 | Documentación de usuario completa y verificada; README actualizado; hardware sin extrapolaciones |
| M7.9 | CHANGELOG, release notes, artefactos, checksums, compatibilidad, validación, riesgos y límites; `m7_review.md`; sin tag ni publicación |

## 17. Limitaciones de la primera release

- Solo Linux x86_64; sin soporte GPU validado.
- Un único nodo y una única base SQLite; sin alta disponibilidad ni clúster.
- Diarización automática y actas siguen siendo **experimentales** (D-09/D-10).
- Detección de prompt injection con límites conocidos (D-13).
- Diarización de una hora **no validada**; el límite sigue siendo configurable
  y conservador.
- Qwen3-1.7B se documenta como insuficiente para actas; no es el modelo
  recomendado.
- Se mantienen la excepción M5-AC11, las preguntas Q-14/Q-15 y M4-B pendiente.
- La versión es **alpha**: esquema y configuración pueden cambiar con
  migraciones documentadas.

## 18. Fuera de alcance

- Publicar en PyPI, GHCR o crear releases/tags.
- Ejecutar M4-B o declarar soporte GPU.
- Añadir funcionalidades de producto nuevas.
- Instalar servicios o modificar el anfitrión sin permiso.
- Redistribuir pesos de modelos sin verificar su licencia.

## 19. Evidencia y disciplina

Cada subtarea termina con: implementación acotada, diff revisado, pruebas
específicas, evidencias y **commit local independiente**. No se acumula toda la
implementación en un único árbol sin commits. Los artefactos de build y las
bases de prueba se generan en directorios temporales y no se versionan.
