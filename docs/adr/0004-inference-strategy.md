# ADR 0004 — Estrategia de motores de inferencia

- **Estado:** Aceptado
- **Fecha:** 2026-12-08
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, `docs/research/inference_backends.md`

## Contexto

Cohere Transcribe 2.0 puede ejecutarse con varios motores, con madurez, plataformas y
características distintas. El host objetivo tiene una R9700 (ROCm/Vulkan) y una B50
(Vulkan/XPU), pero las GPUs se comparten y la validación en nuestro hardware aún no
existe.

## Decisión

| Papel | Motor | Estado |
|---|---|---|
| CPU principal (M1) | **CrispASR + GGUF Nano Q8_0** | Candidato a validar |
| Referencia de calidad | **transformers 5.27.0** | Solo validación/benchmark |
| GPU de calidad | **vLLM** (imagen de Cohere por digest) | Evaluación cuando la R9700 esté disponible (hardware futuro) |
| Experimental | **cohere_transcribe_rs** | No bloquea M1 |
| Exploratorio | Intel Arc (Vulkan/XPU) | Sin soporte obligatorio |
| Descartado en MVP | fast-gpu-asr, mlx-audio, SGLang, NeMo runtime | — |

Reglas:

1. Todos los motores viven **fuera del proceso** de la app y se acceden por HTTP o CLI.
2. Cada adaptador declara capacidades; no se infieren por introspección.
3. La GPU **no bloquea** los criterios obligatorios de M1. La R9700 es hardware futuro:
   M1 se ejecuta solo en CPU. Si ROCm falla cuando el hardware esté disponible, se
   documenta el bloqueo, se prueba Vulkan si el tiempo lo permite y se continúa con CPU.
4. El esfuerzo en un backend tiene un **timebox**; no se agota el presupuesto en
   problemas estructurales de un driver. La validación GPU se planifica cuando exista
   el hardware, no se simula.
5. El modelo y la cuantización usados se registran en cada resultado; nunca se cambia
   en silencio.
6. La resolución de timestamps se declara: 10 ms en CrispASR/transformers, 80 ms en
   vLLM.

## Consecuencias

### Positivas

- La ruta CPU es la más probable y no depende de drivers.
- La referencia Transformers permite validar textos/tiempos de los demás motores.
- El adaptador aísla la volatilidad de los motores.

### Negativas

- La calidad GPU real puede quedar pendiente al cerrar M1.
- CrispASR y el port Rust son proyectos jóvenes; hay que fijar versiones.
- El 2B en CPU es lento y consume RAM; el MVP se centra en Nano.

## Verificación

- `docs/research/inference_backends.md` refleja los papeles aprobados.
- M1 tiene un criterio GPU **deseable**, no obligatorio.
- Los resultados registran motor, versión, modelo, quantización y dispositivo.
