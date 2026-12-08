# ADR 0005 — Semántica del endpoint OpenAI-compatible

- **Estado:** Aceptado
- **Fecha:** 2026-12-08
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002 (Q-06), `docs/architecture.md` §10

## Contexto

Voxmancer expone `POST /v1/audio/transcriptions` para integrarse con clientes
existentes y con LiteLLM. Cohere Transcribe 2.0 no soporta prompts de vocabulario,
`hotwords`, traducción ni streaming nativo. Aceptar esos campos y ignorarlos en
silencio cambia la semántica de la petición y hace creer al cliente que se aplicaron.

## Decisión

### Reglas por parámetro

| Parámetro | Valor | Comportamiento |
|---|---|---|
| `file` | — | Requerido; validación real de audio |
| `model` | — | Requerido; alias o ID documentado |
| `language` | 14 códigos o `auto` | Aceptado; otro valor → 422 `unsupported_language` |
| `prompt` | vacío / solo espacios | Aceptado; no-op |
| `prompt` | no vacío | **422** `unsupported_parameter` (el modelo no acepta prompting libre) |
| `hotwords` (extensión) | vacío | Aceptado; no-op |
| `hotwords` (extensión) | no vacío | **422** `unsupported_parameter` |
| `temperature` | `0` | Aceptado si el motor decodifica greedy (comportamiento efectivo equivalente) |
| `temperature` | `> 0` | **422** `unsupported_parameter` salvo que el motor declare sampling real |
| `response_format` | `json`, `text`, `verbose_json`, `srt`, `vtt` | Aceptado |
| `response_format` | otro (p. ej. `diarized_json`) | 422 `unsupported_response_format` (sin diarización) |
| `timestamp_granularities[]` | `word` + `verbose_json` + motor con palabras | Aceptado |
| `timestamp_granularities[]` | `word` sin soporte del motor | **422** `unsupported_timestamp_granularity` |
| `timestamp_granularities[]` | `segment` | Aceptado (equivalente a los segmentos por defecto) |
| `stream` | `false` / ausente | Aceptado |
| `stream` | `true` | **422** `unsupported_parameter`: el modelo no tiene streaming nativo |
| Campos desconocidos | — | Se rechazan con 422 o se documentan como extensión explícita |

### Advertencias

`verbose_json` incluye un array `warnings` con objetos `{code, message, parameter?}`.
Se usa cuando:

- se acepta un valor por defecto equivalente (`temperature=0`, `prompt=""`);
- el motor devuelve una resolución de timestamps distinta de la esperada;
- `language=auto` no puede devolver la etiqueta detectada.

Las advertencias **no** sustituyen a un 422 cuando la petición pide algo que no se
puede cumplir.

### Diferencias documentadas con OpenAI

1. Código de error: Voxmancer usa **422** para parámetros no soportados; OpenAI suele
   usar 400. El cuerpo mantiene la forma `{"error": {...}}`.
2. `prompt` no se aplica: no hay vocabulario personalizado.
3. `hotwords` no se aplica.
4. `stream=true` no está disponible.
5. `diarized_json` no está disponible.
6. `temperature>0` no está disponible en los motores M1.
7. `language=auto` no devuelve etiqueta de idioma.
8. Resolución de timestamps dependiente del motor (10 ms u 80 ms), declarada en la
   respuesta.

### Compatibilidad con LiteLLM

- LiteLLM se configura con el provider `openai` y `api_base` apuntando a Voxmancer.
- Se añaden tests de contrato que ejecutan el cliente oficial de OpenAI y un proxy
  LiteLLM local contra un motor falso.
- Si LiteLLM reintenta o transforma un 422, se documenta; no se convierte en 200.

## Consecuencias

### Positivas

- Ningún cliente recibe una respuesta que sugiera que se aplicó un prompt inexistente.
- El contrato es testeable y documentado.
- La integración con LiteLLM se valida, no se supone.

### Negativas

- Clientes que envían `prompt` por costumbre fallarán con 422 y deberán ajustarse.
- La desviación 422 vs 400 puede sorprender; se documenta en la guía de integración.
- Más tests de contrato y compatibilidad.

## Verificación

- Tests de contrato por cada fila de la tabla.
- Test con el cliente OpenAI y con LiteLLM.
- OpenAPI documenta los códigos y el esquema de error.
- `docs/architecture.md` y la guía de integración reflejan las diferencias.
