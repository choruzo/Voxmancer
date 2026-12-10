# ADR 0012 — Observabilidad de GPU y semántica de disponibilidad

- **Estado:** Propuesto
- **Fecha:** 2026-12-10
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m4_plan.md` §7, `docs/benchmark_protocol.md` §15,
  `docs/architecture.md` §11, ADR 0006 (validación GPU futura),
  `docs/research/hardware_compatibility.md`

## Contexto

M4.1 exige métricas de sistema e inferencia, incluidas GPU para AMD ROCm e Intel XPU.
El host actual no tiene GPU discreta ni ROCm: la R9700 es hardware futuro (ADR 0006).
El riesgo es doble:

1. **Inventar métricas.** Rellenar VRAM, utilización o potencia con 0 cuando no hay
   hardware, o estimarlas, rompe la regla de evidencia del proyecto.
2. **Coste en el camino de la petición.** Invocar `rocm-smi`/`xpu-smi`/`nvidia-smi` en
   cada scrape o cada request añade latencia y puede bloquearse si el driver falla.

Se necesita una interfaz común que devuelva datos reales cuando existen y una
declaración honesta de indisponibilidad cuando no.

## Decisión

1. **Interfaz de proveedor por backend.** Cada backend implementa un contrato
   `GpuMetricsProvider` que devuelve un `GpuSnapshot` (campos medidos) o un estado
   `GpuUnavailable` con un `reason` de un enum acotado (`no_device`, `not_supported`,
   `no_permission`, `timeout`, `provider_error`, `not_configured`). No hay un proveedor
   "genérico" que adivine.
2. **Backends previstos:**
   - AMD ROCm: `rocm-smi --json`.
   - Intel XPU: `xpu-smi stats`.
   - NVIDIA (si existiera): `nvidia-smi --query-gpu`.
   - Vulkan: sin contadores de rendimiento fiables; se declara `not_supported`.
3. **Sin scraping no acotado en el camino de la petición.** El muestreo de GPU corre en
   un colector periódico con timeout, caché y TTL. Si se consulta bajo demanda, debe
   tener presupuesto de tiempo acotado y no bloquear el event loop.
4. **Sin valores falsos.** Una métrica ausente es `null` con `reason` en la API; en
   Prometheus se omite la serie numérica y se expone `voxmancer_gpu_available 0`. Nunca
   se emite 0 W / 0 % / 0 bytes como si fuera una medición.
5. **Etiquetas de baja cardinalidad.** `vendor` y `device` (índices acotados);
   prohibidos `job_id`, nombre de fichero, ruta, usuario o hash. Un label nuevo exige
   revisión de cardinalidad.
6. **Validación futura en M4-B.** La interfaz y los adaptadores se preparan ahora, pero
   no se declara soporte GPU real hasta probarlos en la R9700/B50 con driver, ROCm,
   Vulkan y oneAPI reales. M4-B no bloquea M4-A.

### Contrato (firma, sin implementación)

```python
class GpuMetricsProvider(Protocol):
    vendor: str  # "amd" | "intel" | "nvidia" | "vulkan"

    def snapshot(self) -> GpuSnapshot | GpuUnavailable: ...

@dataclass(frozen=True)
class GpuSnapshot:
    device: int
    memory_used_bytes: int | None
    memory_total_bytes: int | None
    utilization_ratio: float | None
    temperature_celsius: float | None
    power_watts: float | None
    source: str

@dataclass(frozen=True)
class GpuUnavailable:
    reason: str  # enum acotado
    detail: str | None = None
```

## Alternativas consideradas

- **Un único colector que pruebe todos los comandos en cada scrape.** Simple, pero
  añade latencia, depende de binarios ausentes y puede bloquearse; descartado.
- **Métricas simuladas o estimadas mientras no hay GPU.** Prohibido por las reglas del
  proyecto: una cifra inventada no es evidencia.
- **Solo `/api/v1/system`, sin Prometheus.** Insuficiente para dashboards y para el
  histórico; se mantienen ambos, con la misma semántica.
- **Etiquetar por `job_id` para atribuir consumo por trabajo.** Alta cardinalidad y
  riesgo de fuga de metadatos; se descarta. La atribución se hace por motor/modelo.

## Consecuencias

### Positivas

- El dashboard y `/metrics` son honestos: muestran "no disponible" en vez de ceros.
- La interfaz es común para ROCm, XPU, NVIDIA y Vulkan, y se puede probar con un
  proveedor falso.
- El coste en el camino de la petición queda acotado por diseño.

### Negativas

- Añade un colector y una capa de proveedores que hay que mantener y probar.
- La disponibilidad depende de binarios y permisos del host; hay que documentar cada
  `reason`.
- Vulkan queda sin métricas de rendimiento fiables, lo que limita M4-B por esa vía.

## Verificación

- Test con proveedor falso: devuelve snapshot y, sin dispositivo, `GpuUnavailable` con
  `reason`, sin ceros.
- Test de que `/metrics` no emite series GPU numéricas cuando no hay GPU y sí
  `voxmancer_gpu_available 0`.
- Test de cardinalidad: las etiquetas pertenecen al conjunto acotado.
- En M4-B: comparar los valores con `rocm-smi`/`xpu-smi` reales y registrar driver,
  versión y hardware en el fingerprint.
