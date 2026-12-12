# M7.3 — Instalación nativa

**Estado:** implementado y validado en el host de desarrollo (2026-12-12). Los
servicios systemd se entregan como plantillas y **no se instalan ni activan**.

## 1. Requisitos

| Elemento | Requisito | Validado aquí |
|---|---|---|
| Plataforma | Linux x86_64 | Ubuntu 26.04 / Debian 12 (contenedor) |
| Python | 3.11 o 3.12, gestionado por `uv` | 3.12.16 (3.11.15 en la verificación del wheel) |
| `uv` | 0.13.x | 0.13.14 |
| ffmpeg/ffprobe | ≥ 6.1 documentado; probado con 8.0.1, 7.1.6 y 5.1.9 | 8.0.1 |
| CrispASR | binario Linux x86_64 y sus `.so` | 0.8.57 |
| Modelo | GGUF externo (p. ej. Nano Q4_K) | `cohere-transcribe-2-nano-q4_k.gguf` |
| Disco | venv ≈ 77 MiB + modelo + datos | 77 MiB de venv |
| RAM | presupuesto conservador 3 GiB; 1 trabajo a la vez | perfil por defecto |

No se descargan modelos ni se instalan paquetes del sistema durante la
instalación. `ffmpeg`, el binario CrispASR y los pesos son responsabilidad del
operador.

## 2. Instalación aislada con `uv`

Se recomienda un directorio versionado y un enlace `venv` estable, para que la
actualización y el rollback no dependan de sobrescribir un entorno en caliente.

```bash
export VOXMANCER_HOME="$HOME/.local/share/voxmancer"
export VOXMANCER_VERSION="0.1.0a0"
mkdir -p "$VOXMANCER_HOME"/{data,models,crispasr}

# 1. Entorno aislado con la versión de Python elegida.
uv venv --python 3.12 "$VOXMANCER_HOME/venv-$VOXMANCER_VERSION"

# 2. Dependencias reproducibles desde el lock con hashes.
uv pip install \
  --python "$VOXMANCER_HOME/venv-$VOXMANCER_VERSION/bin/python" \
  --require-hashes -r deploy/requirements/release.lock

# 3. El wheel (sin volver a resolver dependencias).
uv pip install \
  --python "$VOXMANCER_HOME/venv-$VOXMANCER_VERSION/bin/python" \
  --no-deps /ruta/a/voxmancer-0.1.0a0-py3-none-any.whl

# 4. Enlace estable usado por el servicio.
ln -sfn "venv-$VOXMANCER_VERSION" "$VOXMANCER_HOME/venv"
"$VOXMANCER_HOME/venv/bin/voxmancer" --version
```

Extras opcionales (cada uno en su propio entorno si se quiere aislar). Usa el
lock del extra, no `pip install "paquete[extra]"`, que resolvería versiones
nuevas:

```bash
# Silero
uv pip install --python "$VOXMANCER_HOME/venv/bin/python" \
  --require-hashes -r deploy/requirements/release-silero.lock
# Diarización
uv pip install --python "$VOXMANCER_HOME/venv/bin/python" \
  --require-hashes -r deploy/requirements/release-diarization.lock
```

En Docker, el equivalente es `VOXMANCER_EXTRAS=silero|diarization|all` (ver
`docs/m7_docker.md`).

`pip install voxmancer` sin restricciones resolvería versiones nuevas y no es
reproducible; para producción se usan el lock y el wheel.

### Estructura resultante

```text
~/.local/share/voxmancer/
├── venv -> venv-0.1.0a0        # enlace estable
├── venv-0.1.0a0/               # entorno de la versión
├── data/                       # SQLite, audio, artefactos, temporales
├── models/                     # GGUF (solo lectura para el servicio)
└── crispasr/                   # binario + bibliotecas (solo lectura)
~/.config/voxmancer/env         # configuración, modo 0600
```

Permisos recomendados: `data/` solo para el usuario del servicio;
`models/` y `crispasr/` de solo lectura; `env` modo `0600`.

## 3. Configuración

Copia `deploy/systemd/voxmancer.env.example` a `~/.config/voxmancer/env` (o
`/etc/voxmancer/voxmancer.env` para el servicio de sistema) y ajusta:

- `VOXMANCER_DATA_DIR`, `VOXMANCER_HOST=127.0.0.1`, `VOXMANCER_PORT`.
- `VOXMANCER_AUTH_REQUIRED=true` si hay un proxy o cualquier cliente no
  loopback. **Un proxy en el mismo host conecta desde 127.0.0.1 y, sin esta
  variable, la autenticación sería opcional.**
- `VOXMANCER_TRUSTED_PROXIES=127.0.0.1` y
  `VOXMANCER_LIVE_ALLOWED_ORIGINS=https://tu-dominio` detrás de HTTPS.
- `VOXMANCER_CRISPASR_BIN` y `VOXMANCER_CRISPASR_MODEL` con rutas absolutas.
- `VOXMANCER_CRISPASR_SHA256` (opcional): SHA-256 esperado del binario; si se
  fija, el adaptador no ejecuta un binario que no coincida.

`chmod 600` sobre el fichero. No se registran claves ni rutas de audio.

## 4. Inicialización y migraciones

La migración es explícita y nunca ocurre al arrancar la API:

```bash
set -a; . ~/.config/voxmancer/env; set +a
"$VOXMANCER_HOME/venv/bin/voxmancer" db upgrade
"$VOXMANCER_HOME/venv/bin/voxmancer" db current   # c4d8f1a2b3e5 (head)

# Clave inicial (se muestra una sola vez)
"$VOXMANCER_HOME/venv/bin/voxmancer" keys create --name admin --scopes read,write,admin
```

Antes de migrar en producción: copia de seguridad de `data/voxmancer.db` con
checkpoint WAL (`docs/m7_plan.md`, backup y recuperación).

## 5. Primera transcripción

Con el mismo entorno:

```bash
"$VOXMANCER_HOME/venv/bin/voxmancer" transcribe \
  --audio /ruta/audio.wav --language es --format json
```

El CLI toma `VOXMANCER_CRISPASR_BIN` y `VOXMANCER_CRISPASR_MODEL` del entorno (o
`--binary`/`--model`). Devuelve segmentos, palabras, motor y avisos.

## 6. Arranque y parada

En primer plano, para diagnosticar:

```bash
set -a; . ~/.config/voxmancer/env; set +a
"$VOXMANCER_HOME/venv/bin/voxmancer" serve
```

Servicio systemd de usuario (plantilla `deploy/systemd/voxmancer.user.service`):

```bash
mkdir -p ~/.config/systemd/user
cp deploy/systemd/voxmancer.user.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now voxmancer
systemctl --user status voxmancer
```

Servicio de sistema (plantilla `deploy/systemd/voxmancer.service`): requiere
crear el usuario `voxmancer`, `/opt/voxmancer`, `/etc/voxmancer` y
`/var/lib/voxmancer` con permisos restrictivos. **No se ha instalado ni
activado en este host**; el procedimiento exacto está en la sección 9.

Las unidades usan:

- `Type=exec`, `Restart=on-failure`, `KillMode=mixed`.
- `TimeoutStopSec=45s` (el apagado de la app espera hasta 30 s a sus hijos).
- `SuccessExitStatus=SIGTERM` porque uvicorn puede terminar reelevando SIGTERM
  después de un apagado limpio.
- `UMask=0077`, `NoNewPrivileges`, `ProtectSystem=strict`, `PrivateTmp`,
  `ReadWritePaths` solo para datos y `ReadOnlyPaths` para modelos/CrispASR.

En una sesión `systemd --user` sin privilegios, las directivas que necesitan un
`mount` namespace (por ejemplo `ReadOnlyPaths` sobre rutas de `$HOME`) pueden no
materializarse. Los permisos de fichero (`chmod 0750/0550`, propietario del
servicio) son el control efectivo en ese caso. La unidad de sistema, ejecutada
por PID 1, sí aplica el sandbox; no se ejecutó aquí por la prohibición de
`sudo`.

## 7. Actualización, rollback y desinstalación

### Actualizar

1. Copia de seguridad de datos (con WAL checkpoint).
2. Instala la nueva versión en `venv-<nueva>` con el lock correspondiente.
3. `systemctl --user stop voxmancer` (o el servicio de sistema).
4. `db upgrade` con el binario nuevo.
5. `ln -sfn venv-<nueva> venv`, `systemctl --user start voxmancer`.
6. Verifica `/health`, `/ready` y una transcripción.

### Rollback

1. Detén el servicio.
2. `ln -sfn venv-<anterior> venv`.
3. Si la migración cambió el esquema, **restaura la copia de la base**; una
   versión antigua rechaza un esquema más nuevo (`require_schema`) y no migra
   hacia atrás automáticamente.
4. Arranca y verifica.

Conserva al menos un `venv-<versión>` anterior hasta confirmar la actualización.

### Desinstalar

```bash
systemctl --user disable --now voxmancer   # o el servicio de sistema
rm -f ~/.local/share/voxmancer/venv
rm -rf ~/.local/share/voxmancer/venv-0.1.0a0
# Los datos y modelos NO se borran por defecto:
#   ~/.local/share/voxmancer/data
#   ~/.local/share/voxmancer/models
#   ~/.local/share/voxmancer/crispasr
```

## 8. Proxy inverso HTTPS

Plantilla: `deploy/nginx/voxmancer.conf.example`. Incluye:

- TLS (certificados del operador) y redirección 80 → 443.
- `client_max_body_size 1024m` alineado con `VOXMANCER_MAX_UPLOAD_BYTES` y el
  overhead multipart.
- `proxy_read_timeout`/`proxy_send_timeout` de 3600 s para transcripciones
  largas y sesiones Live.
- WebSocket en `= /api/v1/live` con `Upgrade`/`Connection` y sin buffering.
- Cabeceras `X-Forwarded-*`; Voxmancer solo las confía si el par está en
  `VOXMANCER_TRUSTED_PROXIES`.

La captura de micrófono (`getUserMedia`) exige **contexto seguro**: sirve la UI
por HTTPS (o en `localhost`). Sin TLS, el navegador bloquea el micrófono aunque
la API funcione.

## 9. Servicio de sistema (procedimiento, no ejecutado)

```bash
# Crear usuario y directorios (requiere privilegios; no se ejecutó aquí).
sudo useradd --system --home /opt/voxmancer --shell /usr/sbin/nologin voxmancer
sudo install -d -o voxmancer -g voxmancer -m 0750 /opt/voxmancer /var/lib/voxmancer/data
sudo install -d -o voxmancer -g voxmancer -m 0550 /var/lib/voxmancer/models /var/lib/voxmancer/crispasr
sudo install -d -o root -g voxmancer -m 0750 /etc/voxmancer
sudo install -o root -g voxmancer -m 0640 deploy/systemd/voxmancer.env.example /etc/voxmancer/voxmancer.env
sudo cp deploy/systemd/voxmancer.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now voxmancer
```

Ajusta el `EnvironmentFile` y las rutas del apartado 2 a `/opt/voxmancer` y
`/var/lib/voxmancer`. La unidad de sistema no se ha habilitado en este host.

## 10. Validación ejecutada

Instalación en `/tmp/opencode/m73`, fuera del repositorio, con Python 3.12.16:

| Prueba | Resultado |
|---|---|
| `uv venv` + `--require-hashes -r release.lock` + wheel | correcto; venv 77 MiB |
| `voxmancer --version` | `voxmancer 0.1.0a0` |
| `voxmancer db upgrade` / `db current` | `c4d8f1a2b3e5 (head)` |
| `voxmancer keys create` | clave de 56 caracteres |
| **Transcripción real desde el paquete instalado** | CrispASR 0.8.57 + Nano Q4_K: «Somos nosotros quienes hacemos flaco favor a nuestra privacidad.» (clip TTS de 6,748 s) |
| `voxmancer serve` con el `EnvironmentFile` | `/health` y `/ready` 200; API 401 sin clave y 200 con clave; SPA 200 |
| SIGTERM | `Shutting down` → `Application shutdown complete`; sin procesos `crispasr` residuales |
| `systemd-analyze verify` | RC 0 en unidad de sistema y de usuario (copias temporales con rutas existentes) |
| Servicio de usuario transitorio (`systemd-run --user`) | inicio, `/health`, auth 401/200, reinicio tras SIGKILL y parada limpia con SIGTERM; sin procesos residuales |
| Directivas de montaje en `systemd --user` | **no verificables como usuario sin privilegios**: `ReadOnlyPaths`/`ProtectHome` no se materializaron en esta sesión; los permisos de fichero siguen siendo el control efectivo. La unidad de sistema no se ejecutó (sin `sudo`) |
| `nginx -t` (nginx 1.29) | sintaxis correcta con TLS y WebSocket |
| Cambio de versión por enlace `venv` | verificado (`venv -> venv-0.1.0a0`) |

No se ejecutó `sudo`, no se instalaron unidades systemd y no se modificó el
anfitrión.

## 11. Limitaciones

- Solo Linux x86_64 CPU; sin GPU declarada.
- Sin paquete del sistema (`deb`/`rpm`); la unidad systemd es una plantilla.
- El binario CrispASR y sus bibliotecas deben ser compatibles con la glibc del
  host; el entrypoint de Docker lo comprueba, el arranque nativo no lo valida
  más allá de ejecutar el binario en la primera transcripción.
- La transcripción de validación usa audio TTS, no un corpus humano; D-09/D-10
  y la diarización de una hora siguen abiertas.
- El servicio de sistema no se probó realmente por la prohibición de `sudo`;
  su sintaxis sí se verificó con `systemd-analyze`.
