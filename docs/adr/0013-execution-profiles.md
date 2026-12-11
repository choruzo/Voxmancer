# ADR 0013 — Perfiles de ejecución para CPU

- **Estado:** Propuesto (actualizado 2026-12-11 con M4-E04/E05/E06)
- **Fecha:** 2026-12-10
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m4_plan.md` §9, `docs/benchmarks/m4.md` (M4-E02/E06),
  `docs/benchmark_protocol.md` v0.2, ADR 0004 (motores), ADR 0006 (GPU futura)

## Contexto

M4-E02 midió Nano Q8_0 y Q4_K en 40 clips FLEURS: Q4_K usó ~9,6 % menos tiempo de
motor y ~42 % menos RSS pico, sin diferencia de WER/CER demostrable en esa muestra.
M4-E06 (2026-12-11) midió 1/2/4/8 hilos × 1/2/4 jobs × audio corto/medio/largo:
420 jobs, 0 fallos. El throughput sube con la concurrencia (p. ej. corto: 4,75 → 7,74
→ 9,58 audio-s/s), pero 4 jobs lleva la CPU al 100 % y casi duplica la latencia p95.
**El número de hilos por job (1/2/4/8) no cambió el throughput** (dispersión ≤6,8 %, sin tendencia sistemática):
no es un eje útil en este build. La RAM escala con el número de procesos porque cada
job carga su propia copia del modelo.

Falta el set técnico **natural** y la validación en el hardware objetivo. Cualquier
perfil por defecto debe ser reversible y no puede presentarse como óptimo universal.

## Decisión

1. Se definen cuatro perfiles conceptuales, configurables por entorno:
   - **Eco:** CPU, 1 job, Q4_K, hilos moderados; servicio permanente y convivencia.
   - **Balanced:** CPU, 2 jobs; cuantización **seleccionable** (Q8_0 como referencia
     de calidad, Q4_K cuando la RAM es el límite). Recomendado provisional en este
     host. Requiere **ambos** `VOXMANCER_MAX_CONCURRENT_JOBS=2` y
     `VOXMANCER_CRISPASR_MAX_CONCURRENCY=2`; si solo se sube el primero, el semáforo
     del motor sigue serializando y el segundo job espera.
   - **Performance:** CPU, 4 jobs, Q4_K; solo con presupuesto de RAM/CPU y aceptando
     mayor latencia; requiere ambos límites a 4. GPU cuando M4-B la valide.
   - **Benchmark:** flags fijos, sin auto-ajuste, un job; reproducible.
2. Los valores concretos salen de M4-E02/E06 y se revisan al cerrar M4-E08 con el set
   técnico natural. No se extrapolan hilos 2/8/16 ni GPU.
3. **No se cambia el valor por defecto actual** (`max_concurrent_jobs=1`,
   `crispasr_max_concurrency=1`) hasta que el propietario apruebe el perfil Balanced
   como default. La recomendación provisional es **2 jobs** con cuantización
   seleccionable; no se fijan hilos.
4. Los perfiles no modifican frecuencias, gobernadores, límites de potencia, BIOS ni
   configuración del host. Solo seleccionan parámetros de Voxmancer.
5. Cualquier perfil que aumente concurrencia debe declarar un presupuesto de RAM y
   abortar si la memoria disponible cae por debajo del umbral operativo.

## Alternativas consideradas

- **Mantener un único perfil fijo.** Simple, pero no responde a equipos compartidos ni a
  cargas por lotes; se descarta como única opción.
- **Cambiar el default a 4 jobs por el máximo throughput.** La latencia p95 se duplica
  y la CPU se satura; no es un buen default.
- **Elegir Q4_K como única cuantización.** La evidencia es solo FLEURS; el set técnico
  natural puede cambiar la decisión. Se mantiene Q8_0 como referencia.
- **Ajustar hilos automáticamente según la carga.** Sin evidencia y con riesgo de
  interferir con otros servicios; se descarta para M4-A.

## Consecuencias

- El operador puede elegir un perfil con una variable de entorno cuando se implemente;
  hasta entonces la recomendación está documentada y el default sigue siendo conservador.
- Balanced (2 jobs) mejora el throughput 40–63 % frente a 1 job, con p95 de
  1,6–7,0 s y 0,7–1,1 GB de RSS de inferencia en este host.
- Performance (4 jobs) añade 7,8–23,8 % frente a 2, con CPU al 100 % y latencia casi
  duplicada; no se recomienda como default.
- La decisión es revisable al validar humanamente M4-E05 natural y al llegar M4-B.

## Verificación

- [x] M4-E02: Q8_0 vs Q4_K con IC bootstrap.
- [x] M4-E06: concurrencia 1/2/4 con recursos y latencia.
- [~] M4-E05 natural: 60 clips CC0 ejecutados; referencias pendientes de validación
  humana, así que no se usa como oro.
- [ ] M4-E08: perfil Balanced como default, si el propietario lo aprueba.
- [ ] M4-B: perfiles GPU solo con hardware real.
