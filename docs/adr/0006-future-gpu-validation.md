# ADR 0006 — Validación en el host objetivo diferida (R9700 futura)

- **Estado:** Aceptado
- **Fecha:** 2026-12-08
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, ADR 0004, `docs/research/hardware_compatibility.md`,
  `docs/risks.md` (R-23)

## Contexto

El brief define un host objetivo con Ryzen 9 9900X, 32 GB de RAM, una Radeon AI PRO
R9700 (32 GB) y una Intel Arc Pro B50 (16 GB). El propietario ha confirmado que la
**R9700 es hardware futuro**: no está instalada en el equipo donde se ejecuta M1.

El host real de ejecución es un Ryzen 7 7730U (8C/16T, AVX2), 11 GiB de RAM, GPU
integrada Barceló y sin ROCm. Por tanto, no es posible validar RTF, VRAM, ROCm, Vulkan
ni el rendimiento del 9900X desde aquí.

## Decisión

1. **M1 y M2 se ejecutan en CPU** en el host actual.
2. La validación GPU (ROCm/vLLM, Vulkan/CrispASR, Intel XPU) se planifica como
   **Fase B**, cuando el propietario confirme la disponibilidad del hardware.
3. Las metas de `docs/requirements.md` referidas al host objetivo (NFR-07, NFR-08,
   NFR-09) **no se consideran validadas** por los resultados de M1.
4. Todo resultado debe registrar el host real (fingerprint) y etiquetarse como
   "host actual" o "host objetivo".
5. No se extrapolan cifras del portátil al 9900X/R9700. Si se necesita una estimación,
   se presenta como hipótesis, nunca como medición.
6. La ausencia de GPU **no bloquea** los criterios obligatorios de M1 ni el cierre de
   M0.

## Consecuencias

### Positivas

- El proyecto avanza sin depender de un hardware que aún no existe.
- Los resultados de M1 son honestos y reproducibles en el equipo disponible.
- La Fase B tiene un criterio claro de activación: disponibilidad del hardware.

### Negativas

- La calidad/rendimiento real en la R9700 sigue siendo desconocida.
- El rendimiento del 9900X (AVX-512, 12 núcleos) no se puede confirmar.
- Habrá que repetir benchmarks y posiblemente ajustar defaults (hilos, quantización)
  cuando llegue el hardware.

### Neutras

- La arquitectura no cambia: los motores siguen fuera de proceso y el adaptador GPU
  ya está diseñado.

## Verificación

- `docs/research/hardware_compatibility.md` §0 distingue host actual y objetivo.
- `docs/project_status.md` registra el host real y la limitación.
- `docs/benchmarks/m1.md` etiqueta cada cifra con el host.
- `docs/roadmap.md` mantiene la Fase B fuera de los criterios de M1.
- Los tests y benchmarks no fallan por ausencia de GPU.
