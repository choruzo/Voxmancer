# ADR 0001 — Alcance del proyecto y forma del MVP

- **Estado:** Propuesto (pendiente de aprobación al cierre de M0)
- **Fecha:** 2026-12-08
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/requirements.md`, `docs/architecture.md`,
  `docs/open_questions.md` (Q-01..Q-06)

## Contexto

Voxmancer nace como una plataforma de transcripción local, privada y modular. El
primer caso de uso es transcribir audio y vídeo con Cohere Transcribe 2.0 y Nano en un
host Linux con una GPU AMD y una GPU Intel, compartidas con otros servicios de
inferencia.

Antes de escribir código hay tres incertidumbres que condicionan todo lo demás:

1. El modelo es nuevo y sus límites reales (streaming, timestamps, idioma, chunking)
   están documentados pero no validados en nuestro hardware.
2. Los motores disponibles tienen madurez y plataformas muy distintas.
3. El alcance puede crecer sin control (diarización, directo, LLM, lotes) y diluir el
   MVP.

Este ADR fija qué es el MVP, qué no lo es y qué decisiones estructurales se toman ahora
para no rediseñar después.

## Decisión

### 1. Producto

Voxmancer es una **plataforma de transcripción local de ficheros**, con un servicio CPU
permanente de bajo consumo y un camino GPU opcional para calidad/throughput. La
inferencia es local por defecto y no requiere servicios externos.

### 2. Alcance del MVP (M1–M4)

Dentro:

- Transcripción de ficheros de audio y vídeo (WAV, MP3, FLAC, OGG, M4A, MP4, WebM).
- Modelos Cohere Transcribe 2.0 y 2.0 Nano, 14 idiomas, español incluido.
- Segmentos y timestamps por palabra cuando el motor los produce.
- API REST versionada, incluido `POST /v1/audio/transcriptions` compatible con OpenAI.
- Cola de jobs persistente, progreso, cancelación, historial.
- Exportación TXT, JSON, SRT, VTT y Markdown.
- Interfaz web independiente del backend.
- Métricas Prometheus y benchmark reproducible.
- Autenticación por API key configurable.

Fuera (hitos posteriores o descartado):

- Diarización e identificación de hablantes (M6).
- Transcripción en directo con VAD/WebSocket (M5).
- Resúmenes/actas con LLM local (M6, opcional).
- Traducción (el modelo no traduce).
- Multiusuario, OIDC, Kubernetes.
- Fine-tuning o cuantización propia.
- Microservicios y colas distribuidas.

### 3. Arquitectura

- **Monolito modular** en Python 3.12 (FastAPI + SQLite + worker en proceso).
- **Motores fuera de proceso**, accesibles por HTTP con el subconjunto OpenAI de
  transcripción. La app no importa `torch`, `vllm` ni `transformers`.
- **Adaptadores** que declaran capacidades y normalizan resultados; sin `if engine ==`
  fuera de la capa de adaptadores.
- **Motor CPU por defecto:** CrispASR con GGUF (Nano Q8_0), a confirmar en M1.
- **Motor GPU:** vLLM con la imagen de Cohere fijada por digest, sujeto a validación en
  ROCm.
- **Referencia:** `transformers==5.27.0` en proceso separado, solo para validación y
  benchmark.

### 4. Reglas de evidencia

- Toda capacidad se etiqueta: confirmada, experimental, pendiente o no soportada.
- Las cifras de terceros se citan con hardware y versión; nunca se presentan como
  propias.
- Un hito se cierra con evidencias en `docs/project_status.md`.
- No se promete streaming nativo, diarización ni prompting de vocabulario.

### 5. Licencia y distribución

- Código Apache-2.0.
- Modelos Apache-2.0; motores con licencias compatibles (MIT/Apache-2.0).
- Dependencias GPL/AGPL solo con aprobación explícita.
- Distribución en M7 (Docker/Compose y nativo), no en el MVP.

## Consecuencias

### Positivas

- El MVP se puede construir y validar en semanas, no meses.
- La app es ligera y estable: un fallo del motor no tumba la API.
- El aislamiento de motores permite usar versiones de Python/PyTorch distintas y
  convivir con otros servicios en las GPUs.
- La abstracción se justifica con dos implementaciones reales desde M1.
- Las decisiones de calidad/rendimiento se toman con datos, no con marketing.

### Negativas / costes

- Hay que gestionar procesos de motor y sus versiones (aunque en el MVP los arranca el
  operador).
- La normalización entre motores añade código y tests de contrato.
- SQLite limita la concurrencia de escritura; habrá que migrar si M6 lo exige.
- El servicio CPU con Nano renuncia a la calidad del 2B; el 2B en CPU es lento y consume
  RAM.
- La GPU AMD no está garantizada hasta validar ROCm; el plan B es Vulkan o CPU.

### Neutras

- El frontend puede cambiar de framework sin tocar el backend.
- El modo directo (M5) no cambia la arquitectura: añade un canal y un pipeline de
  segmentación.

## Alternativas consideradas

| Alternativa | Por qué no ahora |
|---|---|
| Microservicios desde el día 1 | Sin necesidad de escalado independiente; coste operativo y de depuración alto. |
| Importar transformers en la API | Acopla versiones, arrastra PyTorch/CUDA y un OOM del motor tumba el servicio. |
| Empezar por la UI | Sin API estable ni motores validados, la UI se rediseña dos veces. |
| Empezar por el directo (streaming) | El modelo no lo soporta; habría que simularlo y ocultar la limitación. |
| Adoptar el port Rust como motor único | Rápido en CPU, pero joven, sin GPU en Linux y con 13 GB para el 2B. |
| Usar LiteLLM como gateway interno | Es un proxy, no un motor; añade un salto y configuración sin resolver nada. |
| SGLang como motor principal | Sin validación de esta arquitectura; se evalúa en M4. |
| Guardar todo en PostgreSQL | Un host, un escritor; complejidad innecesaria en el MVP. |

## Verificación

Este ADR se cumple si:

1. `docs/requirements.md` no incluye requisitos fuera del alcance sin marcarlos como
   posteriores.
2. `docs/architecture.md` describe el monolito modular y los motores fuera de proceso.
3. El plan de M1 no incluye UI, base de datos de jobs ni Docker.
4. Ningún documento afirma streaming nativo, diarización o prompting.
5. La aprobación de M0 queda registrada y M1 no empieza antes.

## Plantilla para futuros ADR

```markdown
# ADR NNNN — Título

- Estado: Propuesto | Aceptado | Reemplazado por ADR-XXXX
- Fecha: YYYY-MM-DD
- Decisores:

## Contexto
## Decisión
## Consecuencias
### Positivas
### Negativas
### Neutras
## Alternativas consideradas
## Verificación
## Referencias
```
