# M7.4 — Seguridad, dependencias y procedencia

**Estado:** M7.4 implementado y auditado el 2026-12-12. Auditoría de una sola
fecha con herramientas aisladas; **no es una garantía de ausencia de
vulnerabilidades** ni de seguridad futura. No se publica nada.

## Corrección posterior a la auditoría de M7 (2026-12-13)

La imagen local `voxmancer:m7-minimal` incorpora [ADR 0027](adr/0027-docker-local-media.md).
La tabla de §4.1 corresponde a la imagen anterior. Se analizaron ambas con
Trivy 0.77.0 y la misma base del 13 de diciembre a las 13:00 UTC, sin exclusiones.

| Imagen | Críticas | Altas | Medias | Bajas | Desconocidas | Hallazgos | IDs distintos |
|---|---:|---:|---:|---:|---:|---:|---:|
| `22c734c1` | 3 | 71 | 345 | 223 | 47 | 689 | 326 |
| `d85296e7` | 0 | 47 | 64 | 69 | 16 | 196 | 97 |

Se retiraron libmbedcrypto16 (CVE-2026-115490 y CVE-2026-116375), librist4 y
libxml2 (CVE-2026-6653). Se verificaron el inventario Debian, las dependencias
dinámicas de ambos ejecutables y el resultado del control de críticas
(código 1 para la anterior y 0 para la nueva). Quedan 47 hallazgos altos.
El alcance es la imagen base. Los perfiles opcionales de §10 siguen separados.

El [inventario actualizado](../deploy/sbom/image-m7-minimal.cdx.json) incorpora
FFmpeg explícitamente. Trivy analiza los paquetes detectados de Debian y Python.
La compilación propia de FFmpeg requiere seguimiento separado de
[avisos de seguridad](https://ffmpeg.org/security.html).
La [comparación de tiempos](benchmarks/m7_media.md) documenta límites y reproducción.

## 1. Alcance y método

Se auditaron:

1. Dependencias Python obligatorias y extras (`silero`, `diarization`).
2. Dependencias JavaScript del frontend (prod + dev).
3. Imagen base y paquetes del sistema del runtime.
4. Componentes opcionales de Compose (Prometheus, Grafana, LiteLLM).
5. Licencias de código, pesos y derivados cuantizados.
6. Contenido efectivo de wheel, sdist e imagen (rutas locales y secretos).
7. Procedencia de motores y modelos mediante manifiestos y hashes esperados.

| Herramienta | Versión | Fuente de vulnerabilidades | Fecha |
|---|---|---|---|
| `pip-audit` | 2.10.1 (uvx aislado) | OSV / PyPI advisories | 2026-12-12 |
| `npm audit` | npm 10.9.8 | npm registry advisory DB | 2026-12-12 |
| Trivy | 0.58.1 (contenedor aislado) | Trivy DB actualizada 2026-12-12 13:08 UTC | 2026-12-12 |
| CycloneDX Python | 9.0.2 (uvx aislado) | SBOM desde `uv export` | 2026-12-12 |
| `pip-licenses` | uvx aislado | metadatos de las ruedas instaladas | 2026-12-12 |

No se instalaron herramientas globales: `uvx` y el contenedor de Trivy se usan
en entornos aislados.

## 2. Dependencias Python

Comando:

```bash
uv export --frozen --no-dev --no-emit-project --all-extras -o /tmp/all.lock
uvx --from pip-audit pip-audit -r /tmp/all.lock --progress-spinner off
```

Resultado: **`No known vulnerabilities found`** en las 50 dependencias resueltas
(obligatorias + `silero` + `diarization`).

Licencias del runtime obligatorio (37 paquetes del venv base):

| Licencia | Paquetes (ejemplos) |
|---|---|
| MIT | SQLAlchemy, Alembic, FastAPI, pydantic, pydantic-settings, aiosqlite, argon2-cffi, Mako, PyYAML, uvicorn, watchfiles |
| BSD-3-Clause | httpx, httpcore, starlette, idna, click, MarkupSafe, websockets, python-dotenv |
| Apache-2.0 | python-multipart, prometheus-client (Apache-2.0 AND BSD-2-Clause), opentelemetry-api |
| MPL-2.0 | certifi (copyleft débil a nivel de fichero; no afecta al código de Voxmancer) |
| MIT-0 | cffi |
| PSF-2.0 | typing_extensions |
| MIT AND PSF-2.0 | greenlet |

Extras: `onnxruntime` MIT, `sherpa-onnx` Apache-2.0, `numpy`
BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0. Todos son compatibles con la
distribución Apache-2.0 del proyecto. El inventario completo está en el SBOM y
en `THIRD_PARTY_NOTICES.md`.

## 3. Dependencias JavaScript

```bash
cd web && npm audit --json
```

Resultado: **0 vulnerabilidades** (0 info, 0 low, 0 moderate, 0 high,
0 critical) sobre 163 dependencias (12 prod, 152 dev). Licencias del SBOM web:
MIT (113), Apache-2.0 (9), MPL-2.0 (5), ISC (4), BSD-2-Clause (2),
BSD-3-Clause (2), Python-2.0 (1), BlueOak-1.0.0 (1).

## 4. Imagen y paquetes del sistema

La auditoría encontró que la base anterior (`python:3.12-slim-bookworm`,
ffmpeg 5.1.9) acumulaba **19 críticas y 546 altas**, en su mayoría del stack
ffmpeg 5.1 sin parche en Debian 12. Se cambió el runtime a
`python:3.12-slim-trixie` (Debian 13.8, ffmpeg 7.1.6) y se añadió
`apt-get upgrade` en el build. Es una actualización **justificada por
seguridad**, no un refresco indiscriminado; se revalidaron build, variantes,
transcripción real y auditoría.

| Base | Críticas | Altas | Medias | Bajas | Desconocidas | Total |
|---|---:|---:|---:|---:|---:|---:|
| bookworm + ffmpeg 5.1.9 | 19 | 546 | 1481 | 625 | 50 | 2721 |
| trixie + upgrade (actual) | **3** | **71** | 336 | 223 | 26 | 659 |

Críticas residuales (sin versión corregida en Debian 13 en la fecha):

| Paquete | CVE | Exposición en Voxmancer |
|---|---|---|
| `libmbedcrypto16` 3.6.6 | CVE-2026-115490, CVE-2026-116375 | TLS 1.3 en la librería mbedTLS; Voxmancer no termina TLS (lo hace el proxy) y no usa esa API. Dependencia de la base. |
| `libxml2` 2.12.7 | CVE-2026-6653 | Parseo XML (p. ej. manifiestos DASH de ffmpeg). Solo alcanzable procesando un fichero manipulado; el contenedor es no-root, sin capacidades y con root fs de solo lectura. |

Altas residuales: `libxml2` (6), `libcjson1` (5), `libexpat1` (5), util-linux
(28 entre varios paquetes), `libsqlite3-0` (3), X11/NCURSES/Perl y otras
dependencias transitivas de la base. La mayoría no tiene parche de Debian en la
fecha. Clasificación:

- **Exposición directa:** `libxml2` y `libsqlite3-0` pueden procesar entradas;
  se mitiga con validación de audio, límites de tamaño/duración, usuario sin
  privilegios, `cap_drop: ALL`, `no-new-privileges`, root fs de solo lectura y
  puerto en loopback.
- **Exposición baja o nula:** X11, NCURSES, Perl, util-linux y mbedTLS no forman
  parte de la ruta de una petición de transcripción. Se mantienen porque la base
  Debian las incluye; no se eliminan a mano sin romper `apt`.
- **Sin parche disponible:** no se aplica una actualización inventada. Se
  registra la limitación y se repetirá la auditoría antes de publicar.

Comandos:

```bash
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v /tmp/trivy-cache:/root/.cache/trivy \
  aquasec/trivy:0.58.1 image --scanners vuln voxmancer:m74-base
```

### 4.1. Auditoría final de los artefactos candidatos (2026-12-13)

Se repitió la auditoría sobre el wheel, el sdist y la imagen candidata
`sha256:22c734c1…c7630` (revisión `95026f2`, 676 912 219 B):

| Comprobación | Herramienta | Resultado |
|---|---|---|
| Dependencias Python (56 componentes, todos los extras) | `pip-audit` 2.10.1 sobre `uv export --all-extras` | `No known vulnerabilities found` |
| Dependencias JavaScript (138 componentes) | `npm audit` (npm 10.9.8) | 0 info, 0 low, 0 moderate, 0 high, 0 critical |
| Imagen candidata | Trivy 0.77.0, base 2026-12-13 | **3 críticas, 71 altas, 345 medias, 223 bajas, 47 desconocidas (689)** |
| Secretos en `dist/` | Trivy 0.77.0 `fs --scanners secret` | 0 hallazgos |
| Contenido del wheel/sdist | `tools/build_release.py` y comprobación manual | sin `.opencode`, `AGENTS.md`, `.env` reales, bases, audio, tokens ni modelos; sin rutas personales del desarrollador |

Las tres críticas son las mismas de la tabla anterior: dos en
`libmbedcrypto16` 3.6.6 (CVE-2026-115490, CVE-2026-116375) y una en `libxml2`
2.12.7 (CVE-2026-6653), sin versión corregida en Debian 13 en la fecha. Las
altas se concentran en `libxml2` (6), `libcjson1` (5), `libexpat1` (5),
util-linux (28 entre varios paquetes), `libsqlite3-0` (3) y dependencias
transitivas de la base. No se aplicó una actualización masiva.

Los SBOM regenerados son `python-runtime.cdx.json` (56), `web.cdx.json` (138) e
`image-0.1.0-alpha.cdx.json` (332). Evidencia:
`<validation-dir>/results/m7-release-final3/` (`pip-audit.txt`,
`npm-audit.json`, `trivy-image-final.json`, `trivy-fs-secret.json`).

## 5. Componentes opcionales de Compose

| Componente | Fijación | Auditoría |
|---|---|---|
| Prometheus `v3.9.1` | digest OCI | No se auditó su binario; perfil opcional, puerto loopback, token `metrics` |
| Grafana `12.4.0` | digest OCI | No se auditó su binario; perfil opcional, puerto loopback, contraseña explícita obligatoria |
| LiteLLM `main-stable` | digest OCI | Solo validación de configuración; no se ejecutó; no es requisito de release |

Los tres perfiles están desactivados por defecto y no son necesarios para
transcribir. Su superficie no se suma a la del servicio principal salvo que el
operador los active.

## 6. Contenido de los artefactos

- **Wheel:** 88 entradas; sin `.opencode`, `AGENTS.md`, `.env`, bases de datos,
  audio, GGUF, tokens ni claves privadas. No contiene rutas de directorio
  personal.
- **Sdist:** incluye el código, migraciones, SPA construida y los ficheros de
  despliegue (`compose.yaml`, `deploy/`, `Dockerfile`, plantillas systemd,
  `voxmancer.env` sin secretos). No incluye modelos, audio, bases ni tokens.
- **Imagen:** `/models` y `/opt/crispasr` vacíos; sin socket Docker; sin claves
  privadas detectadas en `/opt/venv`, `/app`, `/usr/local/bin` ni `/etc`. Los
  únicos ficheros bajo `/root` son `.bashrc`, `.profile` y `.wget-hsts` de la
  base, sin secretos.
- Los ficheros del propietario (`.opencode/opencode.jsonc`, `AGENTS.md`,
  `.opencode/d1-guard.json`) no se empaquetan.

## 7. Secretos

- La configuración de la aplicación llega por un EnvironmentFile explícito
  (`deploy/docker/voxmancer.env` o `VOXMANCER_CONTAINER_ENV_FILE`), nunca por
  variables incrustadas en `compose.yaml`.
- La contraseña de Grafana es obligatoria al activar el perfil y se rechaza el
  valor `change-me`. No se exige para arrancar Voxmancer sin observabilidad.
- Prometheus usa una clave con **solo** el scope `metrics`; no se recomienda
  `read` global.
- Un secreto de Docker Compose es un **bind mount**, no almacenamiento cifrado.
  Un montaje `:ro` no cifra ni oculta el fichero al anfitrión o a root.
- `.env`, `deploy/prometheus/token` y `data/` están en `.gitignore` y
  `.dockerignore`.
- Las claves de API se guardan hasheadas (Argon2id) en SQLite; la clave completa
  se muestra una sola vez.

## 8. Procedencia de motores y modelos

Manifiestos versionados en `deploy/models/manifests/`:

| Componente | Revisión | Licencia código / pesos / derivado | SHA-256 |
|---|---|---|---|
| CrispASR 0.8.57 | v0.8.57 | MIT / n/a / n/a | `4d29d4c2…d05f3b` |
| Cohere Nano F16 | `e6ea048e…` | Apache-2.0 / Apache-2.0 / Apache-2.0 | `c3dca055…824c` |
| Cohere Nano Q4_K | `e6ea048e…` | Apache-2.0 / Apache-2.0 / Apache-2.0 | `8371a9b6…b3b6` |
| Cohere Nano Q8_0 | `e6ea048e…` | Apache-2.0 / Apache-2.0 / Apache-2.0 | `190d17c4…9037` |
| Cohere 2B Q4_K | `22225efe…` | Apache-2.0 / Apache-2.0 / Apache-2.0 | `1d20179c…2960` |
| Cohere 2B Q8_0 | `22225efe…` | Apache-2.0 / Apache-2.0 / Apache-2.0 | `4f9e7fa9…1820` |
| Silero VAD v5 | sin revisión fijada | MIT / MIT / n/a | `f6f4407b…9b31` |
| Pyannote segmentation 3.0 (ONNX) | bundle 2024-10-08 | Apache-2.0 / MIT / MIT | `220ad67c…079` |
| 3D-Speaker ERes2Net base | sin revisión fijada | Apache-2.0 / Apache-2.0 / Apache-2.0 | `f1ee61be…a1498` |

Verificación explícita:

```bash
# Solo metadatos (sin tocar los ficheros)
python tools/verify_manifests.py

# Verificar tamaño y SHA-256 de los ficheros locales
python tools/verify_manifests.py --root /ruta/a/modelos

# Fallar si falta un hash esperado, un fichero o no coincide
python tools/verify_manifests.py --root /ruta/a/modelos --strict
```

En el contenedor, `VOXMANCER_CRISPASR_SHA256` y
`VOXMANCER_CRISPASR_MODEL_SHA256` activan la comparación en el entrypoint
(exit 65 si no coinciden). El modelo solo se hashea cuando hay hash esperado,
para no recalcular varios GiB en cada arranque. Un hash calculado al arrancar
**no** es prueba de procedencia si no existe un valor esperado.

La misma variable `VOXMANCER_CRISPASR_SHA256` se aplica **dentro del proceso**:
el adaptador `crispasr-cli` verifica el binario antes de ejecutar cualquier
comando, incluido `--version`. Si el hash no coincide, `version()` y la
transcripción fallan con `engine_unavailable` y el binario **no se ejecuta**;
`health()` devuelve `ok=false` sin lanzar el proceso. La comprobación se repite
cuando cambian tamaño, `mtime` o inodo, y se cachea mientras el fichero no
cambie. `voxmancer transcribe --binary-sha256` permite fijarlo en el CLI.

No se descargan ni redistribuyen pesos automáticamente. El embedding de
diarización se volvió a descargar el 2026-12-12 desde la release fijada de
k2-fsa; su SHA-256 completo (`f1ee61be…a1498`) coincide con el valor truncado
que M6 había registrado. Los nueve manifiestos pasan `--strict` con el
directorio persistente de validación. Si un artefacto se sustituye en el
futuro, debe documentarse el reemplazo y no se le atribuye el hash anterior.

## 9. SBOM

`deploy/sbom/` contiene los CycloneDX del candidato final: Python (56
componentes), web (138) e imagen `image-0.1.0-alpha.cdx.json` (332). Se
regeneraron el 2026-12-13 desde el lock de extras, `package-lock.json` y la
imagen candidata. Las imágenes opcionales conservan sus SBOM de M7-R20. Ver
[deploy/sbom/README.md](../deploy/sbom/README.md).

## 10. Imágenes opcionales (M7-R20)

Las tres imágenes de los perfiles opcionales están fijadas por digest en
`compose.yaml` y se escanearon con Trivy 0.77.0 y la base de datos del
2026-12-12. Los SBOM CycloneDX están en `deploy/sbom/image-*.cdx.json`.

| Imagen | Digest fijado | Base | Críticas | Altas | Medias | Bajas | Sin clasificar | Total |
|---|---|---|---|---|---|---|---|---|
| `prom/prometheus:v3.9.1` | `1f0f50f0…a702` | binario Go estático | 4 | 106 | 86 | 8 | 18 | 222 |
| `grafana/grafana:12.4.0` | `b0ae311a…de20` | Alpine 3.23.3 | 7 | 169 | 187 | 117 | 23 | 503 |
| `ghcr.io/berriai/litellm:main-stable` | `64fa7b03…3dbb` | Wolfi | 0 | 0 | 9 | 25 | 0 | 34 |

Hallazgos críticos:

- **Prometheus:** `google.golang.org/grpc` CVE-2026-33186 (corregido en 1.79.3)
  y el `stdlib` de Go CVE-2025-68121 (corregido en 1.25.7/1.26.0). La imagen
  fijada es de enero de 2026 y precede a esos parches.
- **Grafana:** `brotli-libs` CVE-2026-111497, `libcrypto3`/`libssl3`
  CVE-2026-31789, `kin-openapi` GHSA-r277-6w6q-xmqw, `pgx` CVE-2026-33815 y
  CVE-2026-33816 y `grpc` CVE-2026-33186. Todos tienen versión corregida
  publicada; no se actualiza la imagen en M7 para no introducir un cambio
  masivo sin revisión.
- **LiteLLM:** sin críticas ni altas; 9 medias y 25 bajas, todas con parche
  disponible en el ecosistema Wolfi/Python.

Exposición y límites:

- Los tres perfiles son **opcionales** y publican solo en `127.0.0.1`. No se
  activan por defecto y no son necesarios para transcribir.
- Prometheus recibe únicamente una clave con scope `metrics`; Grafana exige
  contraseña explícita y no permite registro ni acceso anónimo.
- LiteLLM es el componente con mayor exposición potencial porque maneja claves
  de proveedores; su perfil no se validó en ejecución, solo su configuración.
- Un contenedor no elimina una vulnerabilidad. Las cifras son las del escáner:
  no se afirma que no existan otras, ni que una CVE sea inalcanzable sin
  análisis de reachability.
- No se actualizan las imágenes en esta corrección. Cualquier actualización
  debe repetir el escaneo, el SBOM y la validación funcional del perfil.

## 11. Resolución de M7-R07 a M7-R21

| ID | Resolución | Evidencia |
|---|---|---|
| M7-R07 | EnvironmentFile explícito para Docker; cubre LLM/LiteLLM, diarización, Silero, retención, límites, concurrencia, perfiles, Origin y proxies; documenta `host.docker.internal` y que `127.0.0.1` no es el anfitrión | `compose.yaml`, `deploy/docker/voxmancer.env*`, `docs/m7_docker.md` §2 |
| M7-R08 | Variantes `base`, `silero`, `diarization`, `all` con locks por extra; sin modelos; tamaños medidos e imports/backend validados | `Dockerfile`, `release-silero.lock`, `release-diarization.lock`, §4 de este documento |
| M7-R09 | Grafana exige contraseña explícita y rechaza `change-me`; el perfil base no la exige | `compose.yaml`, `deploy/grafana/README.md` |
| M7-R10 | Scope `metrics` exclusivo para `/metrics`; UID/GID de Prometheus documentado; secretos de Compose como bind mounts, no cifrado | `security.py`, `deps.py`, `app.py`, `prometheus.yml` |
| M7-R11 | `Host`, `X-Forwarded-*` repetidos en la ubicación WebSocket; sesión real por HTTPS con Origin válido e inválido | `deploy/nginx/voxmancer.conf.example` |
| M7-R12 | Manifiestos con revisión, URL, licencias separadas, tamaño y SHA-256; verificación explícita `--strict`; sin descargas | `deploy/models/manifests`, `tools/verify_manifests.py` |
| M7-R13 | Backup de servicio detenido, restore verificado con reescritura de rutas, rollback M6→alpha→M6, slot retenido tras la gracia y limpieza de temporales | `src/voxmancer/backup.py`, `docs/m7_recovery.md` |
| M7-R14 | Unidad de usuario ejecutada de forma transitoria (inicio, reinicio, SIGTERM, sin residuos); comandos de instalación corregidos; sandbox de montaje no verificable sin privilegios | `docs/m7_install.md` §10, `docs/m7_recovery.md` §5 |
| M7-R15 | Rutas restauradas confinadas por componentes, no por prefijo; se rechazan `..`, rutas relativas que escapan y absolutas fuera del origen o destino | `src/voxmancer/backup.py`, `tests/unit/test_backup.py` |
| M7-R16 | TAR sin miembros ni entradas duplicadas, sin rutas no canónicas o equivalentes, solo ficheros y directorios; hash calculado al extraer del mismo descriptor | `src/voxmancer/backup.py`, `tests/unit/test_backup.py` |
| M7-R17 | Publicación con un único `rename(2)` atómico, también sobre un destino vacío preexistente; prueba de fallo sin restauración parcial | `src/voxmancer/backup.py`, `tests/unit/test_backup.py` |
| M7-R18 | Documentación separa metadatos normalizados, integridad verificable y reproducibilidad byte a byte; no se afirma determinismo entre ejecuciones | `docs/m7_recovery.md` §1–2 |
| M7-R19 | Hash del binario verificado antes de `--version` y de cualquier transcripción; el binario no se ejecuta si no coincide | `src/voxmancer/engines/crispasr.py`, `deploy/docker/entrypoint.sh`, `tests/unit/test_crispasr_hash.py`, `tests/unit/test_entrypoint.py` |
| M7-R20 | Auditoría Trivy 0.77.0 de Prometheus, Grafana y LiteLLM con digest, SBOM, recuentos, críticas y exposición | `docs/m7_security.md` §10, `deploy/sbom/image-*.cdx.json` |
| M7-R21 | CrispASR y embedding recuperados con hashes idénticos; nueve manifiestos `--strict`; imagen del soak `sha256:5ac74080…6433` (`6914e59`), imagen posterior `sha256:0b70d058…0df4` (`5f4470f`) e imagen candidata `sha256:22c734c1…c7630` (676 912 219 B, revisión `95026f2`) con UID 10001, health/ready 200, auth 401/200, SPA, transcripción real, Live, backup/restore y verificación | `docs/benchmarks/m7_soak.md`, `<validation-dir>/PROVENANCE.md`, `<validation-dir>/results/m7-image/`, `…/m7-image-final/` y `…/m7-release-final3/` |

## 12. Límites

- La ausencia de CVEs detectadas no garantiza seguridad: depende de la base de
  datos, de la versión de la herramienta y de que la vulnerabilidad sea
  alcanzable.
- No se hizo análisis dinámico (DAST), fuzzing ni pentest.
- La imagen completa no es bit-reproducible por `apt`; el wheel y el sdist sí.
- LiteLLM no se ejecutó; su perfil es solo configuración validada.
- El escaneo de la imagen candidata es de una sola fecha (2026-12-13) y no
  sustituye a un análisis de reachability ni a un pentest. Las cifras de las
  imágenes opcionales no se re-escanearon en M7.9 porque no se actualizaron.
- La exposición de las CVEs residuales se clasifica por revisión de la ruta de
  ejecución, no por explotación real.
- D-09, D-10, D-13, la diarización de una hora, Q-14/Q-15, M5-AC11 y M4-B siguen
  abiertos y no se resuelven con esta auditoría.
