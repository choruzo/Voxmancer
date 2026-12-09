# Plan de M2 — Backend, API y trabajos

**Estado:** aprobado por el propietario; en ejecución tras el cierre de M1.
**Restricción:** M2 no se publica sin revisión. Nada de M3 hasta autorización.

## 1. Objetivo

Convertir el PoC en un servicio local con API REST, cola persistente, autenticación,
límites, retención y observabilidad, manteniendo el monolito modular y los motores
fuera de proceso.

## 2. Subtareas y criterios de aceptación

| ID | Subtarea | Entregable | Criterio de aceptación |
|---|---|---|---|
| M2.1 | Esqueleto de app y configuración | FastAPI, settings, errores, `/health`, `/ready` | Arranca sin GPU; `/health` 200; `/ready` 503 si el motor no está |
| M2.2 | Esquema y migraciones | SQLAlchemy 2 + Alembic + SQLite WAL | `alembic upgrade head` crea el esquema; tests usan una BD temporal |
| M2.3 | Máquina de estados | `queued→preprocessing→running→postprocessing→completed` + `cancelling→cancelled`, `failed` | Transiciones inválidas rechazadas; cada cambio persiste y emite evento |
| M2.4 | Ingesta de audio | Subida en streaming, límites, `ffprobe`, normalización, hash, limpieza | 413/422 correctos; RSS acotado; parcial borrado ante error/desconexión |
| M2.5 | Registro de motores | Registro por config, capacidades, motor falso | La API no importa CrispASR; un motor sin capacidad rechaza el parámetro |
| M2.6 | Gestor de trabajos | Worker asíncrono, concurrencia, backpressure, timeouts, recuperación | Cola FIFO; 429 al llenar; reinicio deja estado consistente; no bloquea el event loop |
| M2.7 | Autenticación | API keys Argon2id, scopes, revocación, rotación, loopback | 401/403; red sin auth no arranca; claves nunca en logs |
| M2.8 | API de jobs | Crear, listar, consultar, cancelar, borrar, exportar | Job de punta a punta con motor falso; cancelación con estado `cancelling` |
| M2.9 | Endpoint OpenAI | `/v1/audio/transcriptions` + reglas ADR 0005 | 422 para prompt/hotwords/temperature>0/stream; formatos json/text/verbose_json/srt/vtt |
| M2.10 | Retención | Barrido por TTL + borrado manual | Activos exentos; funciona tras reinicio; artefactos caducan |
| M2.11 | Observabilidad | `/metrics` Prometheus | Métricas de jobs, audio, RTF, cola, errores y RSS |
| M2.12 | Pruebas y docs | Unitarias, integración con motor falso, OpenAPI, guía | Suite verde sin GPU/modelo; OpenAPI válido; docs actualizadas |

## 3. Orden de ejecución

1. M2.1 + M2.2 + M2.3 (base).
2. M2.5 + M2.6 + M2.4 (flujo de trabajo).
3. M2.7 + M2.8 (API y seguridad).
4. M2.9 + M2.10 + M2.11 (contrato, retención, métricas).
5. M2.12 (cierre y revisión).

## 4. Fuera de M2

- UI (M3).
- Streaming/VAD (M5).
- Diarización (M6).
- OIDC, RBAC por recurso, multiusuario.
- Redis/Celery/PostgreSQL/Kubernetes.
- Arranque automático de motores externos.

## 5. Riesgos específicos

- **Cancelación de un CLI en vuelo:** no se puede garantizar ≤ 5 s; se documentará la
  limitación y se probará el camino con motor falso. AC-09 no se marca superado si no
  se libera el recurso.
- **SQLite y concurrencia:** un escritor; escrituras cortas y WAL.
- **Argon2 en cada request:** cachear verificaciones recientes o aceptar el coste.
- **Motores con capacidades distintas:** validar antes de encolar, no después.
- **Fuga de temporales:** `finally` + barrido al arrancar + test de desconexión.

## 6. Criterio de salida de M2

Todos los AM de la tabla en verde con tests, OpenAPI versionado, documentación
actualizada y revisión del propietario. Sin push de M2 sin autorización.
