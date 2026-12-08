# ADR 0003 — Stack tecnológico del MVP

- **Estado:** Aceptado
- **Fecha:** 2026-12-08
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, `docs/requirements.md` (Q-03)

## Contexto

El MVP necesita una API, una cola persistente, procesamiento de audio, exportadores y
una interfaz web, en un solo host Linux. El ecosistema de los motores ASR es
Python/C++; la app es principalmente I/O bound.

## Decisión

| Capa | Elección | Versión/objetivo |
|---|---|---|
| Lenguaje backend | Python | 3.12 (objetivo); 3.11+ compatible |
| Gestor de entorno | `uv` | Última estable, entorno local del repo |
| API | FastAPI + Uvicorn | — |
| Validación/config | Pydantic v2 + Pydantic Settings | — |
| Persistencia | SQLAlchemy 2 + Alembic | — |
| Base de datos | SQLite en modo WAL | — |
| Cliente HTTP | httpx | — |
| Métricas | prometheus-client | — |
| Audio | `ffmpeg`/`ffprobe` del sistema | ≥ 6.1 |
| Frontend | React + TypeScript + Vite | Node LTS |
| Tests | pytest | — |
| Lint/format | ruff | — |
| Tipado | mypy | estricto en core/api |

Reglas:

1. **Sin dependencias prematuras.** Cada biblioteca entra cuando el hito la necesita,
   con justificación de problema, licencia y mantenimiento.
2. **La app no importa motores.** `torch`, `transformers` y `vllm` viven en procesos
   separados con su propio entorno.
3. **Un solo lenguaje en el backend.** No se introduce Go/Rust para el gateway en el
   MVP.
4. **La UI es una SPA independiente**, servida estáticamente por la API o por un proxy.

## Consecuencias

### Positivas

- Un solo stack para API, cola, audio y tests.
- SQLite elimina una dependencia operativa en el MVP.
- Los motores pueden usar otras versiones de Python/PyTorch sin conflicto.

### Negativas

- SQLite limita la concurrencia de escritura; se revisará en M6.
- Python 3.12 no está disponible en todos los hosts de desarrollo; el código debe
  funcionar en 3.11–3.12 y los benchmarks deben registrar la versión real.
- `uv` no está preinstalado en todos los entornos; se instala en el entorno del
  proyecto, no globalmente, o se usa `venv` + `pip` como alternativa documentada.

## Alternativas descartadas

| Alternativa | Motivo |
|---|---|
| Go/Rust para la API | Segundo lenguaje sin resolver el cuello de botella real (inferencia). |
| PostgreSQL | Un host, un escritor; complejidad innecesaria en MVP. |
| Redis/Celery | Cola externa para un solo proceso; SQLite basta. |
| Django | Más framework del necesario; FastAPI encaja mejor con OpenAPI/async. |

## Verificación

- `pyproject.toml` declara las dependencias por hito.
- Un entorno limpio puede ejecutar `pytest` sin GPU ni modelos.
- Ningún módulo de `src/voxmancer` importa `torch`, `transformers` o `vllm`.
