# ADR 0010 — Cierre de M1, traslado de AC-09 y deuda experimental

- **Estado:** Aceptado
- **Fecha:** 2026-12-09
- **Decisores:** propietario del proyecto
- **Relacionado:** ADR 0002, ADR 0006, `docs/m1_closure.md`,
  `docs/experimental_debt.md`

## Contexto

M1 tenía un conjunto de criterios de aceptación definidos antes de conocer que la R9700
es hardware futuro y antes de implementar el servicio HTTP. La auditoría de cierre
revisó cada criterio, ejecutó de nuevo las pruebas y comprobó reproducibilidad,
licencias e historial.

Dos criterios no encajan en el alcance real de M1:

- **AC-09 (cancelación de trabajos)** presupone un gestor de trabajos; M1 es una CLI
  síncrona sin cola ni servicio que cancelar.
- **AC-12 (vLLM en R9700)** depende de hardware futuro (ADR 0006).

Además, la ampliación de la muestra, los intervalos de confianza, el set técnico, el
2B y la GPU no son necesarios para cerrar el PoC CPU, pero sí para M4.

## Decisión

1. **M1 se cierra** con los criterios obligatorios restantes satisfechos; el detalle
   está en `docs/m1_closure.md`.
2. **AC-09 se traslada a M2**, no se marca como superado ni se elimina. Su criterio
   sigue siendo: cancelar un job (en cola o activo) y confirmar la liberación de
   recursos en ≤ 5 s, o documentar la limitación del backend.
3. **AC-12 se difiere a la Fase B** (hardware futuro), fuera de M1.
4. **AC-13 (energía)** queda pendiente y no bloqueante; `turbostat` existe pero no se
   instrumentó en la tanda de M1.
5. Se registra la **deuda experimental** en `docs/experimental_debt.md`:
   ampliación de clips e IC bootstrap, set técnico español, 2B, ROCm/Vulkan/XPU y
   energía. Cada una tiene hito y criterios de aceptación.
6. **No se extrapolan** resultados de Nano a 2B ni de CPU a GPU.
7. Se autoriza **M2** una vez publicado el cierre de M1, con el alcance de
   `docs/m2_plan.md`; M2 no se publica sin revisión.

## Consecuencias

### Positivas

- El cierre refleja lo que realmente se probó, sin inflar criterios.
- AC-09 conserva su exigencia para el hito donde tiene sentido.
- La deuda experimental queda visible y priorizable, no enterrada.

### Negativas

- M1 no valida cancelación ni GPU; el usuario debe saber que esas capacidades llegan
  después.
- El WER de 5 clips tiene alta varianza (0–13 %); no es una estimación estable.
- La deuda experimental puede crecer si no se revisa en cada hito.

## Verificación

- `docs/m1_closure.md` lista cada AC como superado, trasladado, diferido, pendiente o
  no aplicable, con evidencia.
- AC-09 aparece en M2 con su criterio original y una prueba de liberación de recursos.
- `docs/experimental_debt.md` tiene hitos y criterios medibles.
- `docs/project_status.md` marca M1 cerrado y M2 en curso.
