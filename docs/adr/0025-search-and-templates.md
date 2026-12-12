# ADR 0025 — Búsqueda FTS5 y plantillas de exportación declarativas

- **Estado:** Propuesto (pendiente de aprobación del propietario)
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m6_plan.md` §7 y §8, FR-43, FR-24/FR-25, ADR 0003,
  ADR 0007, R-38/R-39

## Contexto

M6 debe buscar en el historial y ofrecer exportaciones con hablantes, resumen y
trazabilidad. El almacén es SQLite (ADR 0003), sin servidor de búsqueda externo. Las
opciones de búsqueda son `LIKE` (simple pero lento y sin ranking) y FTS5 (incluido en
SQLite, con `bm25`, snippets y tokenizer Unicode). Para las plantillas, la opción
obvia es Jinja2; introducir un motor de plantillas con capacidad de ejecución amplía
la superficie de ataque y añade dependencia.

Alternativas de búsqueda:

| Opción | Coste | Ranking | Dependencia |
|---|---|---|---|
| `LIKE` sobre `segments` | lineal, sin índice | no | ninguna |
| FTS5 (contenido externo) | índice en disco, mantenido por triggers | `bm25`, `snippet` | FTS5 del SQLite del sistema |
| Servicio externo (Meilisearch, etc.) | alto | sí | servicio obligatorio, descartado |

## Decisión

### Búsqueda

1. Se crea una tabla virtual **FTS5 con contenido externo** sobre `segments`
   (columnas `text_raw` y `text_edited`, `content_rowid='id'`), mantenida por
   triggers `AFTER INSERT/UPDATE/DELETE`. El texto original y el editado se indexan
   por separado.
2. Tokenizer `unicode61 remove_diacritics 2` para español.
3. `GET /api/v1/search` devuelve `job_id`, `segment_idx`, tiempos, `snippet` y
   `rank` (`bm25`), con filtros por estado, modelo, idioma y rango de fechas, y
   paginación. Los jobs borrados desaparecen por la cascada y los triggers.
4. Una consulta inválida para FTS5 devuelve `invalid_query` (400), nunca 500.
5. Si el SQLite del sistema no tiene FTS5, la aplicación arranca en **modo degradado
   `LIKE`**, lo declara en `/api/v1/system` (`search.mode="like"`) y la UI lo
   muestra. No se finge ranking ni snippets.
6. El índice se puede reconstruir con un comando de mantenimiento; la migración y
   los tests cubren alta, edición, borrado y reconstrucción.

### Plantillas y exportación

7. Las plantillas son **JSON declarativos** con una lista cerrada de secciones
   (`metadata`, `integrity`, `diarization`, `summary`, `decisions`, `actions`,
   `transcript`, `warnings`, `provenance`) y opciones acotadas. No hay ejecución de
   código, expresiones ni Jinja.
8. Plantillas incorporadas en código (`default`, `meeting_minutes`, `interview`,
   `diarized_report`); las personalizadas se guardan en `export_templates` y se
   gestionan por API con scope `admin`.
9. Formatos: TXT, JSON, SRT, VTT, Markdown y **HTML** autocontenido. En HTML todo el
   contenido se escapa; no se permiten URLs ni scripts en la definición.
10. El JSON exportado incluye `derived` (diarización y análisis) y `provenance`; si
    no hay derivados, es `null`. SRT/VTT pueden prefijar `[S1]` de forma opt-in.
11. Los rangos/selecciones de FR-26 se aplican también a las plantillas, con tiempos
    absolutos.

## Consecuencias

### Positivas

- Búsqueda rápida, con ranking y sin servicio externo.
- La edición no destruye el texto del ASR: se indexan ambas columnas.
- Plantillas sin motor de ejecución: superficie de ataque mínima.
- El informe HTML es portable y no depende de la app para abrirse.

### Negativas

- FTS5 puede no estar compilado en algún SQLite; hay que mantener el camino `LIKE`.
- Los triggers añaden coste de escritura en cada edición de segmento (pequeño).
- La lista cerrada de secciones limita la personalización frente a Jinja.

### Neutras

- No se indexan resúmenes ni diarización en FTS5 en M6; el índice es de transcripción.
- Las plantillas no pueden incluir audio ni enlaces externos.

## Verificación

- Migración en base vacía, base M5 y downgrade; FTS5 presente.
- Tests de búsqueda: palabra, acentos, frase, prefijo, sin resultados, consulta
  inválida, job borrado y texto editado.
- Test del modo degradado con FTS5 deshabilitado (monkeypatch del detector).
- Tests de plantillas: secciones válidas/inválidas, escape HTML, rango de segmentos,
  plantilla inexistente y export con y sin derivados.
