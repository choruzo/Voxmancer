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
python tools/verify_wheel.py dist/voxmancer-0.1.0a0-py3-none-any.whl
```

El script fija `SOURCE_DATE_EPOCH` al timestamp del commit actual, de modo que
el mismo árbol produce los mismos bytes. Dos construcciones consecutivas dieron
el mismo SHA-256 para wheel y sdist. Los hashes definitivos se congelan en M7.9;
un commit posterior cambia el sdist (incluye los documentos).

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

`tools/verify_wheel.py` crea un venv temporal, instala el wheel y comprueba:

1. `voxmancer --version` → `voxmancer 0.1.0a0`.
2. `voxmancer db upgrade` → revisión `c4d8f1a2b3e5`.
3. `voxmancer db current` → `c4d8f1a2b3e5 (head)`.
4. Arranque con motor falso → `/health` responde 200.
5. `/` sirve la SPA empaquetada (`<div id="root">`).
6. Resolución de los extras `silero` y `diarization` con `uv pip install
   --dry-run`.

Resultado: **VERIFICACIÓN CORRECTA** (2026-12-12).

## 6. Limitaciones

- El wheel es `py3-none-any`; los binarios y modelos externos (CrispASR, GGUF,
  `sherpa-onnx`, `onnxruntime`) no se incluyen.
- El sdist incorpora la SPA ya construida; reconstruirla requiere Node 22.
- No se ha publicado en PyPI, no se ha firmado y no se ha creado ningún tag.
- La instalación limpia se probó en el host de desarrollo (Linux x86_64); no se
  declara soporte de otras plataformas.
