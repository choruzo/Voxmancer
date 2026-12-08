# ADR 0002 — Aprobación de M0 y autorización de M1

- **Estado:** Aceptado
- **Fecha:** 2026-12-08
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0001, ADR 0003, ADR 0004, ADR 0005,
  `docs/open_questions.md` (Q-01..Q-06)

## Contexto

M0 se entregó con una propuesta de alcance, arquitectura, stack, motores y plan de M1.
El propietario revisó la propuesta y aprobó las decisiones bloqueantes Q-01 a Q-06 con
modificaciones en Q-06. La aprobación desbloquea el inicio de M1; M2 sigue condicionado
a la revisión de los resultados de M1.

## Decisión

Se aprueban las siguientes decisiones, que quedan registradas con su trazabilidad:

| ID | Decisión aprobada |
|---|---|
| **Q-01** | Documentación técnica interna en español. README público, código, identificadores y mensajes de API en inglés. |
| **Q-02** | M1 con CrispASR + Nano Q8_0 como candidato principal y Transformers como referencia. vLLM con esfuerzo limitado. Rust como vía experimental, sin bloquear M1. |
| **Q-03** | Stack: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, SQLite WAL, httpx, prometheus-client, FFmpeg, React, TypeScript y Vite. Sin dependencias antes de que sean necesarias para el hito. |
| **Q-04** | Prioridad ROCm/vLLM en la R9700; Vulkan/CrispASR como alternativa. No agotar el presupuesto en un backend: documentar bloqueos estructurales y continuar. La GPU no bloquea los criterios obligatorios de M1. **La R9700 es hardware futuro: la prioridad se aplica cuando esté disponible; M1 se ejecuta en CPU.** |
| **Q-05** | Intel Arc Pro B50 fuera del soporte obligatorio del MVP; pruebas exploratorias Vulkan/XPU permitidas si no comprometen el avance. |
| **Q-06** | Contrato OpenAI estricto y honesto: 422 para `prompt`/`hotwords` no vacíos no soportados; aceptar vacíos/defaults; `temperature=0` si es compatible; 422 para temperaturas no soportadas; advertencias en `verbose_json`; sin cambios silenciosos de semántica; diferencias documentadas; pruebas con LiteLLM. |

Además:

1. Se autoriza el inicio de M1.
2. M2 no comienza hasta revisar los resultados de M1.
3. Se autorizan commits locales por unidades verificables; el push remoto requiere
   autorización explícita adicional.
4. Q-07 a Q-15 se resuelven con evidencia experimental; las decisiones con impacto
   significativo en producto requieren aprobación.

## Consecuencias

### Positivas

- El proyecto pasa de diseño a ejecución con un alcance acotado y criterios claros.
- La prioridad CPU reduce el riesgo de depender de ROCm para cerrar M1.
- El contrato de API evita simular capacidades inexistentes.
- La política de dependencias mantiene el MVP pequeño.

### Negativas / costes

- El 422 en `prompt`/`hotwords` puede romper clientes que los envían por costumbre;
  exige documentación y tests con LiteLLM.
- La GPU queda como evaluación, no como requisito; el rendimiento GPU real puede
  quedar sin validar al cerrar M1.
- M1 deberá ejecutarse en el hardware disponible, que puede no coincidir con el host
  objetivo; las cifras deben etiquetarse.

### Neutras

- Q-01 no cambia la arquitectura; solo la convención documental.
- Q-05 deja la puerta abierta a pruebas exploratorias sin compromiso de soporte.

## Verificación

- `docs/open_questions.md` marca Q-01..Q-06 como resueltas con enlace a este ADR.
- `docs/requirements.md`, `docs/architecture.md`, `docs/risks.md`, `docs/roadmap.md` y
  `docs/project_status.md` reflejan las decisiones.
- M0 se declara cerrado solo si su checklist está completo.
- M1 no toca el alcance de M2 (API de jobs, UI, Docker).

## Referencias

- `docs/adr/0001-project-scope.md`
- `docs/adr/0003-technology-stack.md`
- `docs/adr/0004-inference-strategy.md`
- `docs/adr/0005-openai-compatibility.md`
