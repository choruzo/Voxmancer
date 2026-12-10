# Revisión de M3 — cierre y hallazgos residuales

**Commit revisado:** `2ef4a8083cc44e02732f27d785acbe526a458822`
**Fecha de revisión:** 2026-12-10
**Resultado:** M3 aprobado y publicado. La revisión externa fue estática; las
evidencias de ejecución son las registradas en [m3_validation.md](m3_validation.md).

## 1. Evidencia aceptada

- 116 tests de backend recogidos; 116/116 con los artefactos reales (110 + 6 de
  integración).
- 34 tests de frontend en 9 ficheros.
- 5 recorridos E2E estándar y 1 recorrido E2E opt-in con CrispASR real.
- `npm run typecheck`, `npm run build`, `ruff check`, `ruff format --check` y
  `mypy --strict` en verde.
- Escaneo axe WCAG 2.1 A/AA sin violaciones en las vistas principales.
- Subida, reproducción, edición, restauración, exportación y borrado verificados.
- Claves API en memoria por defecto, con `sessionStorage` solo por opt-in.

## 2. Hallazgos residuales

Ninguno reabre M3. Los identificados como deuda se incorporan a las tareas de M4
que se indican; los que no tienen tarea asignada quedan documentados como
limitación conocida.

| ID | Hallazgo | Decisión | Destino |
|---|---|---|---|
| M3-R01 | El reproductor descarga el audio completo como blob; un audio grande consume memoria del navegador y no aprovecha `Range` para reproducción progresiva. | Integrar en M4.7. Mantener `Range` en la API y añadir reproducción progresiva cuando el navegador lo permita. | M4.7 |
| M3-R02 | `/api/v1/stats` expone el RTF medio aritmético; no es el RTF agregado ponderado por duración y puede sesgar la conclusión con clips cortos. | Integrar en M4.1/M4.7: exponer ambos, etiquetados, y usar el ponderado para capacidad. | M4.1, M4.7 |
| M3-R03 | Posible carrera entre la reproducción de audio y el barrido de retención que elimina el fichero. | Integrar en M4.7: coordinar acceso y borrado, con respuesta `410` consistente y sin dejar el reproductor roto. | M4.7 |
| M3-R04 | Las estadísticas históricas dependen de los trabajos que siguen retenidos; al expirar, el histórico agregado cambia. | Integrar en M4.7: separar estadísticas históricas de las calculadas sobre trabajos conservados. | M4.7 |
| M3-R05 | Sin validación en Firefox ni Safari; solo Chromium. | Deuda técnica documentada. No bloquea M3. | Deuda |
| M3-R06 | Incoherencia documental: el README y el plan de M3 decían que la clave se guardaba en `sessionStorage` por defecto. | **Corregido antes del cierre.** La implementación y la documentación indican memoria por defecto y `sessionStorage` solo con opt-in. | M3 |
| M3-R07 | Edición concurrente sin control de versiones; dos pestañas pueden sobrescribirse. | Deuda técnica documentada. No bloquea M3; se valorará en M6 (historial de versiones). | Deuda |

## 3. Detalle de M3-R06

El comportamiento final es:

1. La clave vive solo en memoria al introducirla.
2. «Recordar en esta pestaña» la guarda en `sessionStorage` y se borra al cerrar
   la pestaña.
3. Nunca se usa `localStorage`, el bundle ni una URL pública.
4. «Olvidar clave» elimina ambos estados.

Se corrigieron `README.md`, `docs/m3_plan.md` y la documentación web. El código ya
tenía el comportamiento correcto desde `d379762`; la revisión detectó solo la
contradicción documental.

## 4. Criterio de cierre

- [x] Hallazgos residuales registrados con destino.
- [x] M3-R06 corregido en documentación.
- [x] M3-R01 a M3-R04 asignados a M4.7/M4.1.
- [x] M3-R05 y M3-R07 declarados como deuda.
- [x] `docs/project_status.md` actualizado.
- [x] Sin defecto bloqueante detectado.

**M3 queda cerrado y publicado.** M4-A puede comenzar sin reabrir M3.
