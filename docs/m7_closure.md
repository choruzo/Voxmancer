# M7 — Cierre de ingeniería y aprobación del propietario

**Fecha:** 2026-12-13  
**Rama integrada:** `feat/m7-distribution`  
**Commit revisado:** `c9158a3a62e28a0f92a9bcf3017da3d8ff3874d3`  
**CI revisado:** https://github.com/choruzo/Voxmancer/actions/runs/49156273664  
**Versión pública:** `v0.1.0-alpha`  
**Versión Python:** `0.1.0a0`

## 1. Aprobación

El propietario aprueba el cierre de ingeniería de **M7.0 a M7.9**. Se autoriza:

- abrir un PR de `feat/m7-distribution` a `main`;
- fusionar conservando la historia cuando los checks sean satisfactorios;
- crear el tag `v0.1.0-alpha` y una GitHub Release marcada como prerelease;
- adjuntar wheel, sdist, locks, `SHA256SUMS`, SBOM y release notes;
- verificar los hashes de los artefactos publicados.

No se autoriza publicar en PyPI ni en GHCR, redistribuir pesos o binarios de
terceros, publicar datos privados, iniciar M4-B ni introducir funcionalidades
nuevas. No se usará `force-push` y la rama de desarrollo se conserva.

## 2. Excepciones aceptadas

| Excepción | Decisión |
|---|---|
| El último preflight sobre el código corregido duró 300 s, no los 900 s del protocolo | **Aceptada**. Se mantiene documentado que el protocolo exigía 900 s; el preflight de 900 s existe pero es anterior a dos correcciones. No se repite el soak. |
| El espacio libre exacto al cierre del soak no se instrumentó | **Aceptada**. El criterio queda como **no evaluable durante la ventana**; se conservan 83,46 GiB libres como comprobación post-hoc. No se repite el soak. |

No se modifican retrospectivamente criterios ni resultados. El veredicto
histórico `stable=False` de M4 se conserva, con sus dos umbrales incumplidos:
RSS de API desde el arranque (+21,54 %) y crecimiento SQLite por trabajo
(25 742 B/trabajo).

## 3. Identidad de la release

Los artefactos revisados en la puerta inicial procedían de `9f41cae`. Para la
publicación se reconstruyeron desde `95026f2`, el HEAD de la rama que incluye el
cierre documental y las excepciones aceptadas. Esa diferencia se documenta y no
se oculta.

La reconstrucción recalculó los hashes, actualizó el inventario, regeneró los
SBOM y repitió las comprobaciones de empaquetado, instalación aislada, imagen,
Live, backup/restauración y auditoría. No se atribuyen hashes antiguos a los
artefactos nuevos.

El tag `v0.1.0-alpha` apuntará al commit de merge en `main`. Se comparará el
árbol de código del commit de artefactos (`95026f2`) con el del merge para
dejar constancia de que la release publicada contiene el mismo código; los
cambios posteriores serán solo de documentación y metadatos de release.

El soak de 8 h sigue atribuido a `6914e59` y a la imagen
`sha256:5ac74080…6433`; no se atribuye al HEAD final ni a la revisión integrada.

## 4. Comunicación de capacidades

Voxmancer se presenta como **self-hosted, privacy-first speech-to-text engine**.

Confirmado:

- transcripción local con CrispASR y Cohere Transcribe 2.0;
- Linux x86_64 CPU;
- API REST y compatibilidad parcial con OpenAI;
- interfaz web;
- transcripción incremental en directo;
- scheduler persistente;
- búsqueda FTS5;
- exportaciones;
- observabilidad;
- backup y restauración;
- instalación nativa y Docker.

Experimental o no plenamente validado:

- diarización;
- actas y resúmenes mediante LLM;
- limitaciones de integridad de Live (M5-AC11);
- integraciones opcionales no validadas completamente (LiteLLM, perfiles de
  observabilidad).

El ASR es local por defecto. Los análisis LLM pueden enviar transcripciones a
destinos autorizados por el operador; no se presenta como local por defecto. No
se declara soporte GPU validado.

## 5. Seguridad y deudas

Se mantienen documentadas las vulnerabilidades residuales y su exposición en
[`docs/m7_security.md`](m7_security.md). La auditoría no es una certificación de
seguridad. Durante la fase alpha se recomienda instalación privada y clientes de
confianza.

Deudas conservadas: M4-B, Q-14/Q-15, M5-AC11, D-09/D-10/D-13, diarización
prolongada no validada, crecimiento SQLite por trabajo, sandbox systemd y los
resultados negativos de Qwen3-1.7B.

## 6. Evidencia

- Candidata y revisión: [`docs/m7_review.md`](m7_review.md)
- Soak: [`docs/benchmarks/m7_soak.md`](benchmarks/m7_soak.md) y
  [`docs/benchmarks/m7_soak_evidence.md`](benchmarks/m7_soak_evidence.md)
- Inventario final: [`docs/releases/artifacts.md`](releases/artifacts.md)
- Release notes: [`docs/releases/0.1.0-alpha.md`](releases/0.1.0-alpha.md)
- Compatibilidad: [`docs/releases/compatibility.md`](releases/compatibility.md)
- Instalación: [`docs/quickstart.md`](quickstart.md)
- Estado: [`docs/project_status.md`](project_status.md)

La evidencia persistente del soak y de la validación de la candidata vive en
`<validation-dir>/results/`, fuera del repositorio y de `/tmp`.
