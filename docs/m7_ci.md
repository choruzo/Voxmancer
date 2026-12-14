# M7.6 — Integración continua

**Estado:** workflows añadidos y ejecutados en `feat/m7-distribution` el
2026-12-12. No publican paquetes ni imágenes y no crean releases ni tags.

## 1. Workflows

| Workflow | Disparo | Contenido | Permisos |
|---|---|---|---|
| `.github/workflows/ci.yml` | push a cualquier rama, PR y manual | Python 3.11/3.12, ruff, formato, mypy, pytest, Alembic e integridad SQLite; frontend (typecheck, vitest y build); wheel/sdist y verificación; imagen base con smoke de motor fake | `contents: read` |
| `.github/workflows/real-engine.yml` | solo manual | transcripción con CrispASR real en un runner **self-hosted** que ya tiene los artefactos | `contents: read` |

Los workflows no tienen `secrets`, no usan runners de producción y no
descargan modelos. `real-engine.yml` falla explícitamente si el runner no
dispone de `VOXMANCER_CRISPASR_BIN`, `VOXMANCER_CRISPASR_MODEL` y
`VOXMANCER_REAL_AUDIO`; no hay ninguna descarga automática.

Las acciones de terceros están fijadas por **SHA de commit**, no por tag móvil:

| Acción | Versión | SHA |
|---|---|---|
| `actions/checkout` | v7.0.1 | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | v7.1.0 | no se usa; `setup-uv` instala Python |
| `astral-sh/setup-uv` | v10.4.2 | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` |
| `actions/upload-artifact` | v7.0.2 | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` |
| `actions/setup-node` | v7.2.0 | `8fccf151e3ba8038c300f83b40c8fd1e94f9c5ce` |

`uv` se fija en `0.13.14` y `node` en la versión LTS 22. Las dependencias
Python salen de `uv.lock` con `--frozen`; las de la web, de
`web/package-lock.json` con `npm ci`.

## 2. Validaciones rápidas

El job `python` ejecuta en matriz 3.11 y 3.12:

```text
uv sync --frozen --all-extras
uv lock --check
uv run ruff check src tests tools migrations installer
uv run ruff format --check src tests tools migrations installer
uv run mypy src/voxmancer installer
uv run pytest -o addopts="" -q
uv run alembic upgrade head
uv run alembic check
PRAGMA integrity_check
```

`ruff` y `mypy` se declaran en el extra `dev` para que la matriz instale
exactamente lo que usa; antes estaban solo en el entorno local y el lock no los
contenía. El job `web` ejecuta `npm ci`, `npm run typecheck`, `npm test` y
`npm run build`.

## 3. Empaquetado

`tools/build_release.py` construye la SPA, el wheel y el sdist. El workflow
comprueba que el wheel contiene `voxmancer/alembic.ini`,
`voxmancer/webdist/index.html` y `voxmancer/migrations/`, que el sdist contiene
`web/dist/`, y que ninguno incluye `.opencode/`, `AGENTS.md`, `__pycache__`,
`.pyc`, audio ni pesos. Después instala el wheel desde un directorio ajeno al
repositorio con `tools/verify_wheel.py` (CLI, migraciones, SPA, `/health` y
extras) y publica los artefactos y `SHA256SUMS` como artefacto de CI con
retención de 7 días. No se sube nada a PyPI.

### Instaladores posteriores a M7

El trabajo de empaquetado genera el ZIP de Windows, el tar.gz de Linux y
un `install.sh` autónomo con el tar.gz en base64, junto con `SHA256SUMS` en
`dist/installers`. Extrae el paquete Linux, abre el asistente sin navegador
y comprueba la ayuda del archivo único con `curl | sh`.
`windows-installer` extrae el ZIP en una ruta con espacios y prueba el
lanzador en Windows. Ambos comprueban el estado inicial y el cierre mediante
`tools/verify_installer.py`. No inician Docker ni descargan modelos. El
análisis estricto de JavaScript del asistente forma parte de `web`. La prueba
con Playwright se puede repetir desde `web` con
`npm run e2e -- e2e/installer.spec.ts`.

### Actualizar la revisión usada por el lanzador Linux del repositorio

El lanzador que se sirve desde GitHub usa una revisión inmutable que ya
contiene el módulo `installer`. Al preparar otra versión, elige el commit del
contenido antes de actualizar `revision` y `digest` en `install.sh`. Verifica
que el commit sea accesible en GitHub antes de anunciar la URL. Para obtener
el digest desde la raíz de la copia local, indica el commit en `ref`.

```sh
ref=f117e8ef6c3b319f393208e59bee318d5f7b05d4
(
  set -eu
  temp=$(mktemp -d)
  trap 'rm -rf -- "$temp"' EXIT
  git archive "$ref" > "$temp/source.tar"
  mkdir "$temp/source"
  cd "$temp/source"
  tar -xf "$temp/source.tar" --exclude=install.cmd
  find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum
)
```

La suma cubre el contenido ordenado y los nombres de los ficheros extraídos.
Se excluye el lanzador de Windows, que puede tener finales de línea distintos.
La recompresión del archivo por GitHub no afecta a la suma. El script autónomo
generado por `tools/build_installers.py` siempre usa el paquete de la compilación.

## 4. Docker

El job `docker` construye la imagen base desde el `Dockerfile` y comprueba:

- usuario `10001` (no root);
- `/health` y `/ready` responden 200;
- sin credenciales, `/api/v1/engines` responde 401; con clave, 200;
- la clave y la base sobreviven a un reinicio del contenedor;
- `docker stop -t 45` termina con código 0;
- `backup create` y `backup verify` funcionan dentro de la imagen.

El destino independiente `fixtures` genera siete entradas FR-02 y el job verifica
la normalización a WAV mono de 16 kHz, la ausencia de protocolos de red de
FFmpeg y el rechazo de un fichero corrupto. Trivy 0.77.0, fijado por digest,
analiza una exportación local sin acceso al socket Docker. Descarga su base de
avisos y bloquea el job ante cualquier hallazgo crítico, incluso sin parche.
Se conservan el JSON y el SBOM CycloneDX durante siete días. La imagen, los
modelos y los audios quedan fuera de esos artefactos. Ver
[ADR 0027](adr/0027-docker-local-media.md) para la cobertura de FFmpeg.

El motor fake se declara de forma explícita con `VOXMANCER_ENGINE=fake`,
`VOXMANCER_ALLOW_FAKE_ENGINE=true` y `VOXMANCER_TEST_MODE=true`. Este job **no**
valida calidad ASR ni usa modelos; esa validación es la del workflow manual con
runner propio o la del soak.

## 5. Motor real

`real-engine.yml` solo se ejecuta a mano en un runner con la etiqueta
`voxmancer-real-engine`. Verifica que el binario es ejecutable, que el modelo y
el audio existen, ejecuta `voxmancer transcribe` y exige texto no vacío y el
motor `crispasr-cli`. Los artefactos se aprovisionan fuera del workflow y nunca
se descargan en cada ejecución.

## 6. Límites

- GitHub Actions no es un entorno de rendimiento: los tiempos y la memoria de
  CI no son evidencia de M4 ni del soak.
- La matriz no ejecuta Playwright contra un navegador instalado; las pruebas
  Playwright se mantienen locales. El typecheck y vitest cubren la web.
- Un workflow verde no sustituye la puerta local completa ni la revisión del
  propietario.

## 7. Ejecución verificada

La rama `feat/m7-distribution` ejecutó el workflow completo el 2026-12-13 sobre
la candidata final:

- Run: https://github.com/choruzo/Voxmancer/actions/runs/49155778163
- Commit: `7ff1b69` (el commit de metadatos posterior a `9f41cae`; no cambia
  código de producto ni artefactos)
- Resultado: `Python 3.11`, `Python 3.12`, `Frontend`, `Wheel and sdist` y
  `Docker smoke (fake engine)` en verde.

La ejecución anterior del 2026-12-12 fue
https://github.com/choruzo/Voxmancer/actions/runs/48995834486 (`29ab9d5`), y la
del cierre de M7.7
https://github.com/choruzo/Voxmancer/actions/runs/49152035462 (`941ddc2`).

La primera ejecución detectó tres defectos reales del pipeline y se corrigieron
antes de darlo por bueno: `uv sync` intentaba construir el paquete sin
`web/dist`, el runner no tenía `ffmpeg` para las pruebas de audio y los dos
contenedores del smoke usaban tmpfs separados para el backup.
