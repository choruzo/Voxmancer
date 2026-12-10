# ADR 0013 — Perfiles de ejecución para CPU

- **Estado:** Propuesto
- **Fecha:** 2026-12-10
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m4_plan.md` §9, `docs/benchmarks/m4.md` (M4-E02/E06),
  `docs/benchmark_protocol.md` v0.2, ADR 0004 (motores), ADR 0006 (GPU futura)

## Contexto

M4-E02 midió Nano Q8_0 y Q4_K en 40 clips FLEURS: Q4_K usó ~9,6 % menos tiempo de
motor y ~42 % menos RSS pico, sin diferencia de WER/CER demostrable en esa muestra.
M4-E06 midió concurrencia 1/2/4 con Q4_K: el throughput sube de 6,6 a 9,7 y 10,5
audio-s/s, pero 4 jobs satura la CPU y duplica la latencia p95. La RAM escala con el
número de procesos porque cada job carga su propia copia del modelo.

Falta el set técnico **natural** y la validación en el hardware objetivo. Cualquier
perfil por defecto debe ser reversible y no puede presentarse como óptimo universal.

## Decisión

1. Se definen cuatro perfiles conceptuales, configurables por entorno:
   - **Eco:** CPU, 1 job, Q4_K, hilos moderados; servicio permanente y convivencia.
   - **Balanced:** CPU, 2 jobs, Q4_K, 4 hilos; recomendado provisional en este host.
     Requiere **ambos** `VOXMANCER_MAX_CONCURRENT_JOBS=2` y
     `VOXMANCER_CRISPASR_MAX_CONCURRENCY=2`; si solo se sube el primero, el semáforo
     del motor sigue serializando y el segundo job espera.
   - **Performance:** CPU, 4 jobs, Q4_K, 4 hilos; solo con presupuesto de RAM/CPU y
     aceptando mayor latencia; requiere ambos límites a 4. GPU cuando M4-B la valide.
   - **Benchmark:** flags fijos, sin auto-ajuste, un job; reproducible.
2. Los valores concretos salen de M4-E02/E06 y se revisan al cerrar M4-E08 con el set
   técnico natural. No se extrapolan hilos 2/8/16 ni GPU.
3. **No se cambia el valor por defecto actual** (`max_concurrent_jobs=1`,
   `crispasr_max_concurrency=1`) hasta que el propietario apruebe el perfil Balanced
   como default y exista evidencia con el set natural. La recomendación provisional es
   Q4_K + 4 hilos + 2 jobs.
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
- Balanced (2 jobs) mejora el throughput ~46 % frente a 1 job con latencia p95 ~2,1 s
  y ~0,8 GB de RSS de inferencia en este host.
- Performance (4 jobs) solo añade ~8 % de throughput frente a 2 y duplica la latencia;
  no se recomienda como default.
- La decisión es revisable al completar M4-E05 natural, M4-E08 y M4-B.

## Verificación

- [x] M4-E02: Q8_0 vs Q4_K con IC bootstrap.
- [x] M4-E06: concurrencia 1/2/4 con recursos y latencia.
- [ ] M4-E05 natural: calidad en español técnico con referencia humana.
- [ ] M4-E08: perfil Balanced como default, si el propietario lo aprueba.
- [ ] M4-B: perfiles GPU solo con hardware real.
