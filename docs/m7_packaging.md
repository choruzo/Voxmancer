# M7.1 — Empaquetado reproducible

**Estado:** completado (2026-12-12). **No se publica** en PyPI ni en ningún
índice; los artefactos son locales.

## 1. Versión

- Nombre del paquete: `voxmancer`.
- Versión PEP 440: `0.1.0a0` (se muestra como `0.1.0-alpha` en la
  documentación).
- Licencia declarada: Apache-2.0 con `LICENSE` incluido.
- Comprobación de nombre: `https://pypi.org/pypi/voxmancer/json` devolvió
  **HTTP 404** el 2026-12-12, por lo que el nombre está disponible. Esto no
  reserva el nombre ni autoriza publicar.

## 2. Construcción

```bash
python tools/build_release.py            # npm ci + npm run build + uv build
python tools/build_release.py --skip-frontend  # reutiliza web/dist
python tools/repro_build.py              # dos árboles limpios + wheel desde sdist
python tools/verify_wheel.py --python 3.12 --python 3.11 dist/voxmancer-0.1.0a0-py3-none-any.whl
```

Herramientas fijadas y registradas (M7-R05): `hatchling==1.33.0` en
`[build-system]`, `uv 0.13.14`, Node `v22.23.2` (`.nvmrc`), npm `10.9.8`,
Python `3.11.15`/`3.12.16` y `ffmpeg 8.0.1`. `tools/build_release.py` imprime
las versiones usadas en cada build.

`SOURCE_DATE_EPOCH` se fija explícitamente (o al timestamp del commit actual)
para normalizar los timestamps de wheel y sdist. **No se afirma que
`SOURCE_DATE_EPOCH` por sí solo garantice reproducibilidad universal**: la
prueba real es `tools/repro_build.py`, que exporta dos árboles con
`git archive`, copia la misma SPA construida, compila ambos con el mismo epoch y
compara bytes. Después reconstruye el wheel desde el sdist con
`UV_OFFLINE=1` y **sin Node**.

Resultado (2026-12-12, commit `8095069`): los dos árboles limpios produjeron
wheel `63bfbec6…` y sdist `c1fe6b1c…` idénticos, y el wheel reconstruido desde
el sdist coincidió byte a byte. Un commit posterior cambia los hashes; se
recalculan en M7.9.

## 3. Contenido

### Wheel

- Paquete `voxmancer` y entrypoint `voxmancer = voxmancer.cli:main`.
- SPA construida en `voxmancer/webdist` (HTML, CSS y JS).
- `voxmancer/alembic.ini` y `voxmancer/migrations` para migrar sin el checkout.
- `LICENSE` y metadatos con los extras `dev`, `silero` y `diarization`.
- Sin tests, `__pycache__`, `.pyc`, `.opencode`, `AGENTS.md` ni `benchmarks`.
- Sin rutas absolutas del desarrollador.

### Sdist

- Código, tests, documentos, `deploy/`, configuración de Alembic y migraciones.
- Incluye `web/dist` para poder construir un wheel offline desde el sdist.
- Excluye `.opencode/`, `AGENTS.md`, `benchmarks/`, `node_modules/`, `.venv/` y
  cachés.

## 4. Frontend y migraciones en una instalación limpia

- `create_app` sirve `VOXMANCER_WEB_DIR` si está configurado; si no, busca
  `voxmancer/webdist` dentro del paquete instalado.
- `voxmancer db upgrade` y `voxmancer db current` usan el `alembic.ini` y las
  migraciones empaquetados; `voxmancer db upgrade` es el paso explícito previo
  al arranque.
- `voxmancer --version` informa la versión instalada.

## 5. Verificación en entorno limpio

`tools/verify_wheel.py` crea un venv temporal **fuera del repositorio**, ejecuta
todos los comandos desde un directorio de trabajo temporal y elimina
`PYTHONPATH`, `PYTHONHOME`, `VIRTUAL_ENV` y cualquier `VOXMANCER_*`/`PIP_*`
heredado. Comprueba:

1. `voxmancer --version` → `voxmancer 0.1.0a0`.
2. **Procedencia**: el paquete, `alembic.ini` y `webdist` resuelven dentro del
   venv (nunca en el checkout), igual que el `alembic.ini` que usa la CLI.
3. **Esquema**: con la base vacía el arranque falla con `not migrated`; con una
   revisión desconocida falla con `not supported by this build`.
4. `voxmancer db upgrade` → revisión `c4d8f1a2b3e5`; `db current` → head.
5. **Arranque con forma de producción**: `TEST_MODE=false`,
   `AUTH_REQUIRED=true` y una API key; `/health` y `/ready` responden 200, la
   API rechaza sin clave (401) y acepta con clave (200).
6. **SPA y recursos**: `/` sirve `<div id="root">`; cada `/assets/*.js|*.css`
   referenciado responde 200, tiene content-type correcto y su SHA-256 coincide
   con el fichero empaquetado.
7. **Extras reales**: venvs separados instalan `wheel[silero]` y
   `wheel[diarization]` y ejecutan `import onnxruntime, numpy` y
   `import sherpa_onnx, numpy` (`onnxruntime 1.32.0`, `sherpa-onnx 2.0.4`).

Resultado en **Python 3.12.16 y 3.11.15**: **VERIFICACIÓN CORRECTA**
(2026-12-12), incluidos los dos extras instalados de verdad.

El motor sintético se usa únicamente en esta verificación. La transcripción
real con CrispASR se prueba en M7.2 (Docker) y M7.3 (instalación nativa).

## 6. Reproducibilidad del wheel y del entorno de ejecución

Son dos problemas distintos (M7-R03):

- **Wheel/sdist**: bytes idénticos para el mismo árbol y `SOURCE_DATE_EPOCH`,
  comprobado por `tools/repro_build.py`.
- **Entorno de ejecución**: lo fijan `uv.lock` (Python) y
  `web/package-lock.json` (JS). Para despliegues reproducibles se instala con
  `uv sync --frozen` o con los locks exportados:
  - `deploy/requirements/release.lock`: runtime obligatorio con hashes.
  - `deploy/requirements/release-extras.lock`: runtime + extras `silero` y
    `diarization`, con hashes.
  - `deploy/requirements/release-silero.lock` y
    `release-diarization.lock`: un extra cada uno, usados por las variantes de
    imagen y por la instalación nativa selectiva.

  ```bash
  uv pip install --require-hashes -r deploy/requirements/release.lock
  uv pip install --no-deps dist/voxmancer-0.1.0a0-py3-none-any.whl
  ```

- **`pip install voxmancer` convencional**: resuelve las dependencias con los
  rangos de `pyproject.toml` en el momento de instalar, así que puede traer
  versiones más nuevas que el lock y no es reproducible por sí solo. Para una
  instalación reproducible, usar los locks; para una instalación cómoda,
  `pip` es aceptable pero debe registrarse la versión resultante.

## 7. Observaciones M7-R01 a M7-R06

| ID | Resolución | Evidencia |
|---|---|---|
| M7-R01 | Verificación desde directorio temporal ajeno al repo, sin `PYTHONPATH`/`VOXMANCER_*`; procedencia de migraciones y SPA; carga real de JS y CSS con comparación SHA-256 | `tools/verify_wheel.py` |
| M7-R02 | Arranque con forma de producción y rechazo de esquema no migrado/desconocido; motor sintético solo en pruebas | `tools/verify_wheel.py` |
| M7-R03 | Reproducibilidad de artefactos separada del entorno; locks `release.lock`/`release-extras.lock`; comportamiento de `pip` documentado | esta sección |
| M7-R04 | Extras instalados e importados en venvs aislados; siguen siendo opcionales | `tools/verify_wheel.py` |
| M7-R05 | `hatchling` fijado, versiones registradas, dos árboles limpios y wheel desde sdist sin Node y offline | `tools/repro_build.py` |
| M7-R06 | Python 3.11 y 3.12 verificados por separado con el wheel | `tools/verify_wheel.py --python …` |

## 8. Limitaciones

- El wheel es `py3-none-any`; los binarios y modelos externos (CrispASR, GGUF,
  `sherpa-onnx`, `onnxruntime`) no se incluyen.
- El sdist incorpora la SPA ya construida; reconstruirla requiere Node 22.
- La reconstrucción offline desde el sdist exige que `hatchling==1.33.0` esté ya
  en la caché de `uv`.
- No se ha publicado en PyPI, no se ha firmado y no se ha creado ningún tag.
- La instalación limpia se probó en el host de desarrollo (Linux x86_64); no se
  declara soporte de otras plataformas.
- M7.4 añade las variantes de imagen y M7.5 el CLI `voxmancer backup`; ambos se
  entregan en el wheel/sdist de la misma versión y se validaron por separado.
