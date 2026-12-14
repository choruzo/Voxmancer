# ADR 0021 — Integración LLM mediante API compatible con OpenAI

- **Estado:** Propuesto (pendiente de aprobación del propietario)
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m6_plan.md` §4, ADR 0003 (stack), ADR 0005
  (compatibilidad OpenAI), ADR 0022 (ciclo de vida), R-34/R-35/R-36

> M8 amplía los puntos 2, 4 y 5 mediante el [ADR 0030](0030-ai-providers.md).

## Contexto

M6 debe producir resúmenes, actas, decisiones y tareas sin depender de un proveedor
concreto ni enviar datos a servicios externos por defecto. El motor ASR es local y
la privacidad es un principio no negociable (AGENTS.md §1.1). A la vez, el ecosistema
local ya habla el subconjunto de chat completions de OpenAI: llama.cpp server, vLLM,
Ollama, LiteLLM y servidores propios.

La integración no puede compartir el ciclo de vida del ASR: una llamada LLM puede
tardar decenas de segundos y no debe retener el semáforo de inferencia de M2/M5.

## Decisión

1. **Transporte único: HTTP `POST {base_url}/chat/completions`** con el contrato de
   chat completions de OpenAI. No se implementan SDKs de proveedores ni se importa
   LiteLLM como biblioteca.
2. **Desactivado por defecto.** Sin `VOXMANCER_LLM_BASE_URL` no hay cliente activo y
   el endpoint responde `llm_disabled`.
3. **Loopback por defecto.** Una URL que no sea loopback requiere
   `VOXMANCER_LLM_ALLOW_REMOTE=true` explícito; la autorización se registra en el
   artefacto. Sin ella, se rechaza antes de enviar texto (`llm_remote_not_allowed`).
4. Configuración por entorno: `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY_ENV`,
   `LLM_TIMEOUT_S`, `LLM_MAX_CONTEXT_TOKENS`, `LLM_MAX_OUTPUT_TOKENS`,
   `LLM_TEMPERATURE`, `LLM_CONCURRENCY`, `LLM_JSON_MODE`. La clave se lee del entorno
   en el momento de la llamada; nunca se persiste, se registra ni se acepta en la
   petición.
5. **Salida estructurada validada con Pydantic.** Se pide JSON (`response_format` si
   el servidor lo soporta, con fallback documentado) y se valida contra un esquema
   cerrado por perfil (`summary`, `minutes`, `actions`, `custom`). Una respuesta
   inválida es `llm_invalid_response`, no se reproduce como resultado.
6. **Citas obligatorias cuando sea viable.** Cada tema, decisión, tarea y pregunta
   referencia `segment_ids` del job de origen. El validador descarta citas
   inexistentes con advertencia y marca `owner_unverified`/`date_unverified` cuando
   el segmento no contiene el dato. **No se inventan responsables ni fechas.**
7. **Segmentación y consolidación.** Las transcripciones que exceden el presupuesto
   se dividen por pausas, hablantes y límites de longitud (sin cortar palabras), se
   procesan en mapa y se consolidan jerárquicamente hasta un resultado único.
8. El prompt es versionado; se guarda su hash junto con modelo, host redactado,
   número de bloques y profundidad. La temperatura por defecto es 0, pero **no se
   promete determinismo del proveedor**.
9. El pipeline es independiente del motor ASR y tiene su propio presupuesto y
   cancelación (ADR 0022).

## Consecuencias

### Positivas

- Un solo contrato sirve para LiteLLM, vLLM, llama.cpp y Ollama; el usuario elige.
- Sin dependencia nueva de runtime: `httpx` ya está en el stack.
- Privacidad por defecto: nada sale del host sin una variable explícita.
- La trazabilidad a segmentos permite auditar y evaluar sin confiar en el LLM.

### Negativas

- Las respuestas de distintos proveedores varían; la calidad depende del modelo
  elegido y hay que medirla.
- `response_format=json_object` no está garantizado en todos los servidores; el
  fallback debe validar igual de estricto y puede requerir reintento.
- Un resumen siempre es una interpretación: se etiqueta como derivado, nunca como
  verdad.

### Neutras

- No se implementa function calling, herramientas ni agentes en M6.
- No se usa el LLM para transcribir ni para decidir si hay habla.

## Verificación

- Servidor falso de chat completions en tests: respuesta válida, JSON malformado,
  cita inexistente, `owner` inventado, fecha inválida, timeout, 429/500 y
  cancelación.
- Test de que sin URL el endpoint devuelve `llm_disabled`.
- Test de que una URL remota sin `LLM_ALLOW_REMOTE` no abre conexión.
- Test de chunking: transcripción mayor que el contexto produce varios bloques y una
  consolidación con citas válidas.
- Evaluación con referencias humanas y métricas de §9 de `m6_plan.md`; ningún
  resultado automático se presenta como calidad semántica.
