# M7.2 / M7.4 — Docker y Compose

**Estado:** implementado y validado en el host de desarrollo (2026-12-12). La
imagen y Compose son locales; **no se publica** en GHCR ni se crea ningún tag.
M7.4 añade configuración por fichero, variantes con extras, credenciales
explícitas de Grafana, token de métricas restringido y comprobación opcional de
hashes de motor/modelo.

## 1. Imagen y variantes

`deploy/docker/Dockerfile` es multietapa:

1. **web**: `node:22-bookworm-slim` construye la SPA. Node no pasa de aquí.
2. **builder**: Python 3.12 instala `deploy/requirements/release.lock`
   (`uv pip install --require-hashes`), construye el wheel con la SPA,
   `alembic.ini` y `migrations`, e instala **solo** el extra pedido.
3. **media** compila FFmpeg 7.1.6 desde la fuente oficial fijada por SHA-256.
   Solo habilita los protocolos locales `file` y `pipe`. La salida es WAV PCM
   de 16 bits. Los destinos de prueba `encoder` y `fixtures` quedan fuera de
   la imagen final. Ver [ADR 0027](adr/0027-docker-local-media.md).
4. **runtime**: Python 3.12, `ffmpeg`/`ffprobe`, `tini` y el venv. Sin
   compiladores, sin Node y sin herramientas de build.

Bases fijadas por digest (M7.4 movió el runtime a Debian 13 tras la auditoría de
vulnerabilidades):

| Imagen | Digest |
|---|---|
| `python:3.12-slim-trixie` | `sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` |
| `node:22-bookworm-slim` | `sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070` |
| `ghcr.io/astral-sh/uv:0.13.14` | `sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8` |

La base corregida local `voxmancer:m7-minimal` ocupa 234 535 010 B (224 MiB).
Compose usa por defecto `voxmancer:0.1.0-alpha.1` (versión 0.1.0a1)
para evitar reutilizar la etiqueta anterior. Un `VOXMANCER_IMAGE` explícito
sigue teniendo prioridad.
Un simple reinicio de una imagen anterior conserva los paquetes anteriores.
Para reconstruir desde el código actual, usar `docker compose build voxmancer`.

Mediciones históricas previas a ADR 0027 por variante (`--build-arg VOXMANCER_EXTRAS=…` o `VOXMANCER_EXTRAS` en Compose):

| Variante | Extras | Tamaño medido |
|---|---|---|
| `base` | ninguno | **676 885 611 B (≈646 MiB)** |
| `silero` | `onnxruntime`, `numpy` | **825 301 279 B (≈787 MiB)** |
| `diarization` | `sherpa-onnx`, `numpy` | **792 398 561 B (≈756 MiB)** |
| `all` | ambos | **876 049 653 B (≈835 MiB)** |

Ninguna variante incluye pesos de modelos: los extras solo añaden ruedas
Python. Los cuatro manifiestos instalan dependencias con hashes
(`release-silero.lock`, `release-diarization.lock`) y se validaron con imports y
backend real (ver §8).

Versiones de la base histórica: Python 3.12.16, `voxmancer 0.1.0a0`,
ffmpeg 7.1.6-0+deb13u1 (Debian 13.8). Build: uv 0.13.14, hatchling 1.33.0,
Node v22.23.2.

El wheel usa el mismo `SOURCE_DATE_EPOCH` que se pasa como build arg; Compose lo
toma de `${SOURCE_DATE_EPOCH:-0}`. El `apt-get install/upgrade` no es
bit-reproducible entre snapshots de Debian: la base sí está fijada por digest y
las versiones se registran. **No se afirma reproducibilidad bit a bit de la
imagen completa.**

## 2. Configuración sin editar Compose

`compose.yaml` lee un **EnvironmentFile explícito** para la aplicación:

```text
deploy/docker/voxmancer.env          # valores seguros por defecto (versionado)
VOXMANCER_CONTAINER_ENV_FILE=...     # ruta alternativa por host
```

El fichero `.env` del anfitrión sigue siendo solo para la interpolación de
Compose (rutas, puertos, imagen, límites). Las variables de la aplicación no se
duplican en `compose.yaml`: se añaden al env file. `compose.yaml` fija únicamente
los invariantes del contenedor (`/data`, `0.0.0.0`, puerto 8080 y
`AUTH_REQUIRED=true`).

Opciones cubiertas en `deploy/docker/voxmancer.env.example`:

| Función | Variables |
|---|---|
| Motor y modelo | `VOXMANCER_CRISPASR_*`, `VOXMANCER_ENGINE` |
| Límites de subida y duración | `VOXMANCER_MAX_UPLOAD_BYTES`, `_MULTIPART_OVERHEAD_BYTES`, `_DURATION_S` |
| Concurrencia y cola | `VOXMANCER_MAX_CONCURRENT_JOBS`, `_MAX_CONCURRENT_INFERENCE`, `_MAX_PENDING_JOBS`, `_CRISPASR_MAX_CONCURRENCY` |
| Retención | `VOXMANCER_RETENTION_{AUDIO,TRANSCRIPT,ARTIFACT}_S` |
| LLM / LiteLLM | `VOXMANCER_LLM_BASE_URL`, `_MODEL`, `_API_KEY_ENV`, `_ALLOW_REMOTE`, `_TIMEOUT_S`, `_PROXY_URL` |
| Diarización | `VOXMANCER_DIARIZATION_BACKEND`, `_SEGMENTATION_MODEL`, `_EMBEDDING_MODEL`, `_MAX_SPEAKERS`, `_MAX_DURATION_S` |
| Silero | `VOXMANCER_LIVE_VAD=silero`, `_LIVE_SILERO_MODEL`, `_LIVE_SILERO_THRESHOLD` |
| Live y proxy | `VOXMANCER_LIVE_ALLOWED_ORIGINS`, `VOXMANCER_TRUSTED_PROXIES` |
| Análisis | `VOXMANCER_ANALYSIS_CONCURRENCY`, `_MAX_PENDING`, `_MAX_ACTIVE`, `_TIMEOUT_S`, `_LLM_CONCURRENCY` |

Los secretos (clave del LLM) van en el fichero del host con modo `0600`, nunca en
Git. No se relajan `AUTH_REQUIRED` ni las restricciones de destino del LLM para
“hacer que funcione”: un endpoint no loopback exige
`VOXMANCER_LLM_ALLOW_REMOTE=true` de forma explícita.

### LiteLLM en el mismo anfitrión o en la red

`127.0.0.1` **dentro del contenedor es el propio contenedor**, no el anfitrión.

- LiteLLM en el anfitrión: `VOXMANCER_LLM_BASE_URL=http://host.docker.internal:4000/v1`.
  Compose añade `host.docker.internal:host-gateway`; en Docker Desktop ya existe.
- LiteLLM en otra máquina: `VOXMANCER_LLM_BASE_URL=http://192.0.2.10:4000/v1`.
- En ambos casos (`host.docker.internal` y LAN no son loopback) hace falta
  `VOXMANCER_LLM_ALLOW_REMOTE=true` y, si el gateway lo exige, su clave en
  `VOXMANCER_LLM_API_KEY`.
- El perfil `litellm` de Compose sigue siendo opcional y no se valida en
  ejecución como parte de la release.

### Proxy inverso y `TRUSTED_PROXIES`

Un nginx en el anfitrión llega al contenedor desde la **puerta de enlace del
bridge** (por ejemplo `172.17.0.1`), no desde `127.0.0.1`. Para que Voxmancer
acepte `X-Forwarded-Proto`/`Host` hay que declarar esa subred o la IP del
contenedor del proxy:

```text
VOXMANCER_TRUSTED_PROXIES=172.16.0.0/12
VOXMANCER_LIVE_ALLOWED_ORIGINS=https://voxmancer.example.com
```

Nunca se debe listar una dirección alcanzable por clientes no confiables.

## 3. Seguridad de ejecución

- Usuario `10001:10001` sin privilegios; el proceso no es root.
- `read_only: true`; solo `/data` (volumen) y `/tmp` (tmpfs de 256 MiB) son
  escribibles.
- `cap_drop: [ALL]` y `security_opt: [no-new-privileges:true]`.
- Sin socket Docker dentro del contenedor y sin `network_mode: host`.
- El puerto se publica en `127.0.0.1` por defecto; exponerlo fuera exige un
  proxy TLS y autenticación.
- `VOXMANCER_HOST=0.0.0.0` dentro del contenedor implica auth obligatoria; la
  aplicación rechaza arrancar sin auth en una interfaz de red.
- El runtime se construye sobre Debian 13 y aplica las actualizaciones de
  seguridad disponibles en el momento del build (`apt-get upgrade`). Las
  vulnerabilidades residuales se registran en [m7_security.md](m7_security.md).

## 4. Procesos, señales y apagado

- `tini -g -e 143` es PID 1: reenvía señales al grupo, recolecta hijos
  (`ffmpeg`, `crispasr`) y normaliza el código de salida por SIGTERM a 0.
- `stop_grace_period` por defecto: 45 s.
- Uvicorn registra `Shutting down` → `Application shutdown complete`.
- Parada con un trabajo real en curso: 585 ms, salida 0, sin procesos
  `crispasr` residuales en el host (M7.2).
- Cancelación de un trabajo: el proceso hijo `crispasr` desaparece y el estado
  queda `cancelled`.

## 5. Motor, modelos y procedencia

La imagen no incluye CrispASR ni GGUF. `entrypoint.sh` verifica, solo cuando
`VOXMANCER_ENGINE=crispasr-cli`:

1. que `VOXMANCER_CRISPASR_BIN` existe y es ejecutable;
2. que `VOXMANCER_CRISPASR_MODEL` es legible;
3. que el binario arranca (`--version`), lo que detecta arquitectura o
   bibliotecas incompatibles;
4. imprime versión y SHA-256 del binario en **stderr** (stdout queda limpio
   para la CLI).

La procedencia se verifica con hashes **esperados**, no con el hash calculado al
arrancar:

```text
VOXMANCER_CRISPASR_SHA256=<sha256 del binario>
VOXMANCER_CRISPASR_MODEL_SHA256=<sha256 del GGUF>
```

Si se definen y no coinciden, el entrypoint sale con código 65. El modelo solo
se hashea cuando se define su hash esperado, para no recalcular varios GiB en
cada arranque. Los manifiestos y el procedimiento están en
[deploy/models/manifests](../deploy/models/manifests) y
[`tools/verify_manifests.py`](../tools/verify_manifests.py); ver también
[m7_security.md](m7_security.md).

Montajes de solo lectura:

```text
./crispasr  -> /opt/crispasr:ro   # binario + bibliotecas
./models    -> /models:ro         # GGUF
```

## 6. Uso

```bash
# 1. Configuración de la aplicación (sin tocar compose.yaml)
cp deploy/docker/voxmancer.env.example deploy/docker/voxmancer.env.local
#    exporta VOXMANCER_CONTAINER_ENV_FILE=... para usar otro fichero

# 2. Rutas del anfitrión en .env (solo interpolación de Compose)
cp deploy/docker/voxmancer.env.example .env   # editar rutas y límites

docker compose build voxmancer

# 3. Inicialización explícita (nunca automática en el arranque)
docker compose run --rm voxmancer db upgrade
docker compose run --rm voxmancer keys create --name admin --scopes read,write,admin

docker compose up -d voxmancer
curl -fsS http://127.0.0.1:8080/health
curl -fsS http://127.0.0.1:8080/ready
```

- Datos: volumen `voxmancer-data` montado en `/data` (SQLite, audio, artefactos,
  temporales). Sobrevive a `docker compose down` sin `-v`.
- Modelos y CrispASR: bind mounts de solo lectura.
- Límites: `VOXMANCER_CPUS` y `VOXMANCER_MEMORY` (por defecto 2.0 y 3g).
- Un solo scheduler por SQLite: el `InstanceLock` impide un segundo proceso
  sobre el mismo `/data`.

### Observabilidad opcional

```bash
# Token con el scope mínimo: solo /metrics.
docker compose run --rm voxmancer keys create --name prometheus --scopes metrics
printf '%s' '<clave>' > deploy/prometheus/token && chmod 644 deploy/prometheus/token

# Grafana exige una contraseña explícita; el perfil no arranca con el valor
# por defecto.
export VOXMANCER_GRAFANA_PASSWORD='<contraseña única>'
docker compose --profile observability up -d prometheus grafana
```

- Prometheus hace scrape de `voxmancer:8080/metrics` con el token montado como
  secreto de Compose (`/run/secrets/metrics_token`). La imagen corre como
  `nobody` (65534); si se cambia el UID/GID, ajusta propietario y modo del
  fichero.
- Un secreto de Compose es un **bind mount**, no almacenamiento cifrado. El
  montaje de solo lectura no protege el fichero del anfitrión ni de root.
- Grafana provisiona la fuente Prometheus y el dashboard `Voxmancer`.
- Puertos en loopback: 9090 y 3000 (configurables).

## 7. Validación ejecutada

| Prueba | Resultado |
|---|---|
| `docker compose config` (incl. perfiles) | válido |
| Build multietapa | correcto; base 646 MiB, `all` 835 MiB |
| Arranque y healthcheck | `/health` 200, contenedor `healthy` |
| Readiness | `/ready` 200 con CrispASR real |
| Migración explícita | `db upgrade` → `c4d8f1a2b3e5 (head)` |
| Esquema vacío | arranque rechazado: `database schema is not migrated` (exit 3) |
| Autenticación | API 401 sin clave, 200 con clave; sin claves el arranque falla |
| SPA y estáticos | `/` y JS/CSS 200 con content-type correcto |
| Transcripción real | CrispASR 0.8.57 + Nano Q4_K: «Somos nosotros quienes hacemos flaco favor a nuestra privacidad.» (clip TTS de 6,748 s, no corpus humano) |
| Persistencia | tras reiniciar: clave válida y transcripción intacta |
| Cancelación | trabajo `running` → `cancelled`; proceso hijo terminado |
| Parada ordenada | salida 0; con trabajo activo, 585 ms; sin residuos |
| Ausencia de modelos/secretos | `/models` y `/opt/crispasr` vacíos; sin socket Docker; root fs de solo lectura |
| Variantes | `base`, `silero`, `diarization`, `all`: imports correctos; Silero real con ONNX; Sherpa con `sherpa_onnx` 2.0.4 (`validate()` solo falla por el modelo de embedding ausente en el host) |
| Token de métricas | clave `metrics` → 200 en `/metrics`, 403 en `/api/v1/engines`; clave `read` → 403 en `/metrics` |
| Grafana sin contraseña | el contenedor sale con error antes de arrancar |
| WebSocket por HTTPS | `Origin` válido → `ready`; `Origin` inválido → HTTP 403, con Host y `X-Forwarded-Proto` heredados en el upgrade |
| Procedencia | 5 GGUF/binary verificados por SHA-256; Silero y segmentación verificados; embedding sin hash completo → `unverified` |

La transcripción real se hizo con un clip **generado por TTS** de los fixtures
de M6; demuestra el motor y el modelo, no la calidad sobre voz humana. D-09,
D-10 y la diarización de una hora siguen abiertas.

## 8. Limitaciones

- Solo Linux x86_64 CPU; sin GPU declarada (M4-B sigue bloqueada).
- La imagen completa no es bit-reproducible por los paquetes `apt`; el wheel sí
  lo es.
- Quedan 3 CVEs críticas sin parche de Debian 13 en la base (`libmbedcrypto16`,
  `libxml2`) y varias altas; se documentan con su exposición en
  [m7_security.md](m7_security.md).
- El perfil LiteLLM se valida solo como configuración de Compose, no en
  ejecución.
- La diarización real dentro de la imagen no se ejecutó de extremo a extremo
  porque el modelo de embedding no está retenido en el host; se validaron el
  import, la API de configuración y el binario del extra.
- El dashboard de Grafana conserva la variable `DS_PROMETHEUS`; si no se
  selecciona la fuente, hay que elegirla una vez en la UI.
- Un único nodo y una única base SQLite; sin alta disponibilidad.
