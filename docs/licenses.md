# Inventario de licencias

**Fecha:** 2026-12-10. Revisión de M4-A; se actualiza en cada hito que añada
dependencias, modelos o datasets.

Regla: ninguna dependencia GPL/AGPL entra en el runtime del backend sin aprobación
explícita. Las licencias se revisan antes de empaquetar (M7).

## 1. Runtime del MVP (M1)

| Componente | Versión | Licencia | Uso | Obligaciones |
|---|---|---|---|---|
| Python | 3.11/3.12 | PSF-2.0 | Runtime | Ninguna relevante |
| CrispASR | v0.8.57 | MIT | Motor CPU/GGUF | Conservar copyright/licencia al redistribuir binario |
| Cohere Transcribe 2.0 / Nano | 2026-12-07 | Apache-2.0 | Pesos | Aviso de licencia; sin endoso |
| FFmpeg / ffprobe | 8.0.1 (Ubuntu) | **GPL-2.0+** en este build | Preprocesado | **No redistribuir** este binario en un producto propietario; usar build LGPL o cumplir GPL en M7 |

Nota: el build de Ubuntu tiene `--enable-gpl`. Voxmancer lo invoca como proceso del
sistema, no lo redistribuye en M1. Para Docker/releases hay que elegir un build LGPL o
asumir las obligaciones GPL.

## 1.1. Dependencias Python de M2 (runtime de la API)

| Componente | Licencia | Uso |
|---|---|---|
| FastAPI | MIT | API HTTP |
| Uvicorn | BSD-3-Clause | Servidor ASGI |
| SQLAlchemy | MIT | ORM y SQLite async |
| Alembic | MIT | Migraciones |
| aiosqlite | MIT | Driver SQLite async |
| greenlet | MIT | Requisito de SQLAlchemy async |
| pydantic / pydantic-settings | MIT | Esquemas y configuración |
| python-multipart | Apache-2.0 | Subidas multipart |
| argon2-cffi | MIT | Hash Argon2id |
| prometheus-client | Apache-2.0 | Métricas |
| httpx | BSD-3-Clause | Cliente HTTP y tests |

## 2. Desarrollo (no runtime)

| Componente | Licencia | Uso |
|---|---|---|
| pytest | MIT | Tests |
| ruff | MIT | Lint/format |
| mypy | MIT | Tipado |
| hatchling | MIT | Build del paquete |
| pyarrow | Apache-2.0 | Extracción puntual de FLEURS; no runtime |
| eSpeak NG | GPL-3.0 | Generación del set técnico **sintético** de M4; herramienta, no runtime; el audio no se redistribuye |
| openai (cliente) | Apache-2.0 | Validación de contrato |
| litellm | MIT | Validación de contrato; no runtime |
| ONNX Runtime | MIT | Extra opcional `silero`; no es dependencia del runtime base |
| NumPy | BSD-3-Clause | Extra opcional `silero`; no es dependencia del runtime base |
| Silero VAD V5 (modelo y código) | MIT | Adaptador opcional y comparación; el modelo no se redistribuye |

## 3. Referencia de calidad (entorno separado, no runtime)

| Componente | Licencia | Uso |
|---|---|---|
| PyTorch | BSD-3-Clause | Referencia/inferencia |
| transformers | Apache-2.0 | Referencia |
| soundfile | BSD-3-Clause | Carga de audio en referencia |
| libsndfile | LGPL-2.1 | Dependencia de soundfile |
| soxr / libsoxr | LGPL-2.1 | Resampling de referencia |

Este entorno no se distribuye en M1; si se empaqueta, revisar LGPL (enlace dinámico,
atribución y posibilidad de sustituir la biblioteca).

## 3.1. Dependencias de la interfaz web (M3)

| Componente | Licencia | Uso |
|---|---|---|
| React / React DOM | MIT | Runtime de la UI |
| React Router | MIT | Navegación SPA |
| openapi-fetch | MIT | Cliente tipado desde OpenAPI |
| Vite | MIT | Build y servidor de desarrollo |
| TypeScript | Apache-2.0 | Compilación y tipos |
| Vitest | MIT | Pruebas unitarias |
| jsdom | MIT | Entorno DOM de pruebas |
| Testing Library | MIT | Pruebas de componentes |
| Playwright | Apache-2.0 | E2E de navegador |
| axe-core / @axe-core/playwright | MPL-2.0 | Escaneo de accesibilidad en pruebas; no runtime |

Grafana: el dashboard `deploy/grafana/voxmancer.json` es un artefacto de configuración
opcional; Grafana no es dependencia de Voxmancer ni se distribuye con él.

Ninguna se sirve desde una CDN. `package-lock.json` fija las versiones; antes de
distribuir un bundle conviene regenerar el inventario con la herramienta del
ecosistema y conservar los avisos de licencia.

## 4. Datos

| Dataset | Licencia | Uso | Obligaciones |
|---|---|---|---|
| FLEURS (`google/fleurs`, `es_419`) | CC-BY-4.0 | Evaluación WER | Atribución a Google/FLEURS |
| Audio del repo del modelo | Apache-2.0 | Clips de prueba | Aviso de licencia |
| Set técnico sintético (eSpeak NG) | Generado localmente; herramienta GPL-3.0 | Complemento M4-E05 | Audio no redistribuido; etiquetado sintético |
| MUSAN (previsto M4) | CC-BY-4.0 | Ruido | Atribución |
| Common Voice 17.0 `es` | CC0-1.0 | Corpus natural leído M4-E05 | Ninguna; no se redistribuye audio en Git |
| Bricolabs Podcast #07 | CC BY-SA 4.0 | Conversación técnica M4 (30 extractos) | Atribución y compartir igual; audio fuera de Git; no se usa como oro |
| AMI (previsto M4) | CC-BY-4.0 | Conversaciones | Atribución |

M5 no añade dependencias obligatorias para VAD: el VAD de energía es propio y Silero
se instala con el extra opcional `silero` (`onnxruntime` + `numpy`). El modelo V5 se
obtiene aparte, no se versiona y su licencia es MIT; antes de empaquetarlo hay que
conservar aviso y copyright. La comparación se ejecuta en local (ADR 0017). No se
publican audios privados. Los clips de M1 son públicos y se referencian por hash y
nombre; no se copian al repositorio.

## 5. Riesgos abiertos

1. **FFmpeg GPL** en el build del host: decide el modelo de distribución de M7.
2. **CrispASR MIT** permite uso comercial; conservar avisos.
3. **Modelos Apache-2.0**: permiten uso comercial; no implican endoso de Cohere.
4. **Datasets**: FLEURS/AMI/MUSAN requieren atribución; no redistribuir audio sin
   revisar.
5. **Diarización futura**: pyannote y modelos asociados tienen condiciones propias;
   revisar antes de M6.

## 6. Verificación

- `pyproject.toml` no declara dependencias de runtime.
- `pip list` del entorno de la app solo contiene el proyecto y herramientas de
  desarrollo.
- Antes de M7: inventario generado automáticamente y revisión de FFmpeg LGPL/GPL.
