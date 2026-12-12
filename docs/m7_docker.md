# M7.2 — Docker y Compose

**Estado:** implementado y validado en el host de desarrollo (2026-12-12). La
imagen y Compose son locales; **no se publica** en GHCR ni se crea ningún tag.

## 1. Imagen

`deploy/docker/Dockerfile` es multietapa:

1. **web**: `node:22-bookworm-slim` construye la SPA. Node no pasa de aquí.
2. **builder**: `python:3.12-slim-bookworm` instala las dependencias con
   `deploy/requirements/release.lock` (`uv pip install --require-hashes`) y
   construye el wheel con la SPA, `alembic.ini` y `migrations`.
3. **runtime**: solo Python 3.12, `ffmpeg`/`ffprobe`, `tini` y el venv. Sin
   compiladores, sin Node y sin herramientas de build.

Bases fijadas por digest:

| Imagen | Digest |
|---|---|
| `python:3.12-slim-bookworm` | `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64` |
| `node:22-bookworm-slim` | `sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070` |
| `ghcr.io/astral-sh/uv:0.13.14` | `sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8` |

Tamaño de la imagen construida: **660 589 904 bytes (≈630 MiB)**.
Versiones dentro de la imagen: Python 3.12.16, `voxmancer 0.1.0a0`, ffmpeg
5.1.9-0+deb12u1. Build: uv 0.13.14, hatchling 1.33.0, Node v22.23.2.

El wheel dentro de la imagen usa el mismo `SOURCE_DATE_EPOCH` que se pasa como
build arg; Compose lo toma de `${SOURCE_DATE_EPOCH:-0}`. El `apt-get install`
de ffmpeg/tini no es bit-reproducible entre snapshots del repositorio Debian:
la base sí está fijada por digest y la versión de ffmpeg se registra. **No se
afirma reproducibilidad bit a bit de la imagen completa.**

## 2. Seguridad de ejecución

- Usuario `10001:10001` sin privilegios; el proceso no es root.
- `read_only: true` en el sistema de ficheros; solo `/data` (volumen) y `/tmp`
  (tmpfs de 256 MiB) son escribibles.
- `cap_drop: [ALL]` y `security_opt: [no-new-privileges:true]`.
- Sin socket Docker dentro del contenedor y sin `network_mode: host`.
- El puerto se publica en `127.0.0.1` por defecto; exponerlo fuera exige un
  proxy TLS y autenticación.
- `VOXMANCER_HOST=0.0.0.0` dentro del contenedor implica auth obligatoria
  (`VOXMANCER_AUTH_REQUIRED=true`); la aplicación rechaza arrancar sin auth en
  una interfaz de red.
- Sin pesos, modelos, secretos ni `.env` en la imagen (`/models` y
  `/opt/crispasr` están vacíos; comprobado).

## 3. Procesos, señales y apagado

- `tini -g -e 143` es PID 1: reenvía señales al grupo, recolecta hijos
  (`ffmpeg`, `crispasr`) y normaliza el código de salida por SIGTERM a 0.
- `stop_grace_period` por defecto: 45 s.
- Uvicorn registra `Shutting down` → `Application shutdown complete`.
- Parada con un trabajo real en curso: 585 ms, salida 0, sin procesos
  `crispasr` residuales en el host.
- Cancelación de un trabajo: el proceso hijo `crispasr` desaparece y el estado
  queda `cancelled`.

## 4. Motor y modelos externos

La imagen no incluye CrispASR ni GGUF. `entrypoint.sh` verifica, solo cuando
`VOXMANCER_ENGINE=crispasr-cli`:

1. que `VOXMANCER_CRISPASR_BIN` existe y es ejecutable;
2. que `VOXMANCER_CRISPASR_MODEL` es legible;
3. que el binario arranca (`--version`), lo que detecta arquitectura o
   bibliotecas incompatibles;
4. imprime versión y SHA-256 del binario en **stderr** (stdout queda limpio
   para la CLI).

Montajes de solo lectura:

```text
./crispasr  -> /opt/crispasr:ro   # binario + bibliotecas
./models    -> /models:ro         # GGUF
```

## 5. Uso

```bash
cp deploy/docker/voxmancer.env.example .env   # editar rutas y límites
docker compose build voxmancer

# Inicialización explícita (nunca automática en el arranque)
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
# Clave de solo lectura para Prometheus; el fichero debe ser legible por el
# usuario del contenedor (nobody), por eso 0644. No se commitea.
docker compose run --rm voxmancer keys create --name prometheus --scopes read
printf '%s' '<clave>' > deploy/prometheus/token && chmod 644 deploy/prometheus/token
docker compose --profile observability up -d prometheus grafana
```

- Prometheus hace scrape de `voxmancer:8080/metrics` con el token montado como
  secreto de Compose (`/run/secrets/metrics_token`).
- Grafana provisiona la fuente Prometheus y el dashboard `Voxmancer`.
- Puertos en loopback: 9090 y 3000 (configurables).

### LiteLLM opcional

`docker compose --profile litellm up -d litellm` con
`deploy/litellm/config.example.yaml`. No es un requisito de despliegue, no se
incluye en la validación de release y las funciones LLM siguen desactivadas por
defecto; D-10 sigue abierta.

## 6. Validación ejecutada

| Prueba | Resultado |
|---|---|
| `docker compose config` (incl. perfiles) | válido |
| Build multietapa | correcto; imagen 630 MiB |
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
| Observabilidad | Prometheus target `up`, Grafana 12.4.0 con fuente y dashboard |

La transcripción real se hizo con un clip **generado por TTS** de los fixtures
de M6; demuestra el motor y el modelo, no la calidad sobre voz humana. D-09,
D-10 y la diarización de una hora siguen abiertas.

## 7. Limitaciones

- Solo Linux x86_64 CPU; sin GPU declarada (M4-B sigue bloqueada).
- La imagen completa no es bit-reproducible por los paquetes `apt`; el wheel sí
  lo es.
- ffmpeg es 5.1.9 (Debian 12); no se redistribuye ni se fija su parche exacto.
- El perfil LiteLLM se valida solo como configuración de Compose, no en
  ejecución.
- El dashboard de Grafana conserva la variable `DS_PROMETHEUS`; si no se
  selecciona la fuente, hay que elegirla una vez en la UI.
- Un único nodo y una única base SQLite; sin alta disponibilidad.
