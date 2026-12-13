# M7.9 — Revisión de la candidata `0.1.0-alpha`

**Estado:** candidata construida y validada; **M7 aprobado por el propietario**
el 2026-12-13 sobre `c9158a3` (CI `49156273664`). Se autoriza PR, merge
conservando historia, tag `v0.1.0-alpha` y GitHub Release prerelease; PyPI/GHCR
no se autorizan. Las dos excepciones del soak están aceptadas
([`docs/m7_closure.md`](m7_closure.md)).

**Rama:** `feat/m7-distribution`  
**Commit de origen de los artefactos:** `390030fb6748da6182fb15a05fecd79019034bf8`
**Versión:** `0.1.0-alpha` (PEP 440 `0.1.0a0`)  
**Inventario y hashes:** [docs/releases/artifacts.md](releases/artifacts.md)  
**Notas de release:** [docs/releases/0.1.0-alpha.md](releases/0.1.0-alpha.md)  
**Compatibilidad:** [docs/releases/compatibility.md](releases/compatibility.md)

## 1. Resumen ejecutivo

M7.8 y M7.9 están preparados. La candidata incluye:

- una guía de inicio rápido autocontenida y un README en inglés con capturas
  reales de la UI;
- wheel y sdist reproducibles, construidos desde un árbol limpio e identificable;
- una imagen Docker local validada con CrispASR real, Live, auth, SPA y
  backup/restauración;
- CHANGELOG, release notes, inventario de artefactos, `SHA256SUMS`, SBOM
  actualizados, matriz de compatibilidad, informe de validación, riesgos y
  límites;
- la trazabilidad completa del soak de 8 h y las dos excepciones que requieren
  aceptación explícita.

No se añadió funcionalidad de producto. El único cambio de producto posterior al
soak es el nombre accesible de un enlace del panel (frontend), con su propia
validación. El soak de 8 h sigue atribuido al commit de código `6914e59`, no al
HEAD final.

## 2. Identidad de la candidata

| Campo | Valor |
|---|---|
| Rama | `feat/m7-distribution` |
| Commit de artefactos | `390030fb6748da6182fb15a05fecd79019034bf8` |
| Wheel | `c384fa50ad6793fc383e77047ba9b69ceac157395375a20ff7292e8641fd2355` (319 581 B) |
| Sdist | `d255e513245f1ebc1eb793749a2276ba267d642edd00032a011e106c1b1bd006` (2 270 729 B) |
| Imagen local | `sha256:2f57a4e03910df3601ea060181ece99a2870763718127a8a619b003ad7f0496c` (676 910 552 B) |
| Revisión de imagen | `390030f` |
| `SOURCE_DATE_EPOCH` | `1797195037` |
| Python build/runtime | 3.11.15 / 3.12.16 (imagen) |
| Node/npm | 22.23.2 / 10.9.8 (solo build) |
| CrispASR | 0.8.57, SHA-256 `4d29d4c2…d05f3b` |
| Modelo | Nano Q4_K, SHA-256 `8371a9b6…b3b6` |

No existe un digest de registro porque la imagen **no se ha publicado**. El ID
local es la identidad de esta candidata.

## 3. M7.8 — Documentación de usuario

Entregado:

| Requisito | Entrega |
|---|---|
| Guía de inicio rápido sin conocimiento interno | [`docs/quickstart.md`](quickstart.md), 18 secciones |
| Instalación Docker | Guía §4; Compose, env file, migraciones, claves y primer uso |
| Instalación nativa | Guía §5–§8; `uv`, locks, wheel, systemd como plantilla |
| CrispASR: obtención y verificación | Guía §2; URL de release, tamaño, SHA-256 y rechazo si no coincide |
| Modelos: obtención y verificación | Guía §3; URL fijada, SHA-256 y manifiestos `--strict` |
| Configuración inicial | Guía §6; variables, límites, retención, proxy y auth |
| Migraciones | Guía §7; `db upgrade`/`db current`, nunca automáticas |
| Claves API | Guía §7; scopes `read`, `write`, `admin`, `metrics` |
| Primera transcripción | Guía §9; CLI y jobs API |
| Live | Guía §10; UI, HTTPS, proxy, incremental no streaming nativo |
| Diarización | Guía §11; extra, modelos, análisis y límites experimentales |
| LiteLLM | Guía §12; nativo y Docker, `host.docker.internal`, opt-in remoto |
| Actas y resúmenes | Guía §12; perfiles y groundings, calidad no validada |
| API compatible con OpenAI | Guía §13; formatos, 422 explícitos, sin streaming |
| Prometheus y Grafana | Guía §14; token `metrics`, contraseña obligatoria, loopback |
| Backup y restauración | Guía §15; servicio detenido, verify, restore, Docker |
| Actualización y desinstalación | Guía §16; nativa y Docker, conservar datos |
| Resolución de problemas | Guía §17; 17 síntomas y causas |
| README en inglés con capturas reales | README: quickstart, cinco capturas de `docs/screenshots/`, tabla de documentos |
| Experimentales marcadas | Diarización, LLM/actas, Live no nativo, GPU no soportada, plataformas |
| Sin extrapolación al 9900X/GPU | Guía §1 y §18; compatibilidad §1 |

La documentación técnica sigue en español; README, quickstart, release notes,
CHANGELOG y matriz de compatibilidad están en inglés para el usuario final.

## 4. M7.9 — Entregables de release

| Entregable | Estado | Ubicación |
|---|---|---|
| CHANGELOG | ✅ | [`CHANGELOG.md`](../CHANGELOG.md) |
| Release notes | ✅ | [`docs/releases/0.1.0-alpha.md`](releases/0.1.0-alpha.md) |
| Inventario de artefactos | ✅ | [`docs/releases/artifacts.md`](releases/artifacts.md) |
| `SHA256SUMS` | ✅ | [`docs/releases/SHA256SUMS`](releases/SHA256SUMS), `dist/SHA256SUMS`, `deploy/sbom/SHA256SUMS` |
| SBOM actualizado | ✅ | `deploy/sbom/python-runtime.cdx.json` (56), `web.cdx.json` (138), `image-0.1.0-alpha.cdx.json` (332) |
| Matriz de compatibilidad | ✅ | [`docs/releases/compatibility.md`](releases/compatibility.md) |
| Informe de validación | ✅ | este documento, §6 |
| Riesgos conocidos | ✅ | §7 y release notes |
| Limitaciones | ✅ | §8 y release notes |
| Guía de instalación | ✅ | [`docs/quickstart.md`](quickstart.md), [`docs/m7_install.md`](m7_install.md) |
| `docs/m7_review.md` | ✅ | este documento |

## 5. Congelación funcional: `6914e59..HEAD`

Se revisó el diff completo. Clasificación:

| Tipo | Cambios | Validación específica |
|---|---|---|
| **Producto (frontend)** | `web/src/pages/DashboardPage.tsx`: nombre accesible del enlace de trabajos; su test | Playwright 10/2 y auditoría axe; imagen candidata reconstruida y validada con la SPA |
| **Pruebas** | `tests/api/test_m4_aggregates.py`: espera del agregado idempotente; `tests/api/test_m6_7_hardening.py`: espera de la primera ejecución del análisis | CI de Python 3.11/3.12 en verde; no cambian producto |
| **Harness** | `tools/bench/m7_soak_report.py`, `tools/bench/run_m7_soak.sh`: generación del informe y orquestación | Solo afectan a la evidencia del soak; no al runtime |
| **Documentación** | `docs/benchmarks/m7_soak.md`, `m7_soak_evidence.md`, `m7_soak_protocol.md`, `m7_security.md`, `m7_recovery.md`, `project_status.md`, `README.md`, `quickstart.md`, `releases/*`, `CHANGELOG.md` | Revisión editorial y enlaces |
| **Contrato documentado** | `docs/openapi.json`: `limit`/`offset`, `num_speakers`, `stale` y `source_revision` | Campos ya implementados; regenerado con `tools/export_openapi.py`; no cambia el runtime |
| **Chore** | `.nvmrc` con `22.23.2` | Fija la versión de Node ya documentada; no entra en el wheel |

No hay cambios de producto en el backend después de `6914e59`. La ventana de
8 h se ejecutó sobre la imagen `sha256:5ac74080…6433` (revisión `6914e59`); **no
se atribuye al HEAD final**. El arreglo de accesibilidad del frontend se validó
por separado con Playwright y con la reconstrucción/validación de la imagen
candidata.

## 6. Validación de la candidata

### 6.1. Puertas de código

| Puerta | Resultado | Log |
|---|---|---|
| `ruff check` (src, tests, tools, migrations) | limpio | `m79-*` |
| `ruff format --check` (183 ficheros) | limpio | ídem |
| `mypy` (70 ficheros) | limpio | `m79-mypy.log` |
| `pytest` | **628 pasan, 10 omitidos** (638 recogidos) | `m79-pytest.log` |
| Vitest | **63 pasan** (13 ficheros) | `m79-web-test.log` |
| Playwright | **10 pasan, 2 omitidos** | `m79-playwright.log` |
| TypeScript | `tsc --noEmit` limpio | `m79-web-typecheck.log` |
| `uv lock --check` | resuelve 57 paquetes, sin cambios | `m79-*` |
| Alembic | `db upgrade` → `c4d8f1a2b3e5`; `alembic check` sin operaciones nuevas | `m79-alembic.log` |

### 6.2. Empaquetado

- `tools/build_release.py`: wheel y sdist correctos; SPA, `alembic.ini` y
  migraciones dentro del wheel; sin rutas personales del desarrollador, tests, `.opencode`,
  `AGENTS.md` ni artefactos de desarrollo.
- `tools/repro_build.py`: dos árboles limpios y wheel desde sdist offline
  producen **los mismos bytes** (`c384fa50…`, `d255e513…`).
- `tools/verify_wheel.py --python 3.12 --python 3.11`: procedencia, rechazo de
  esquema no migrado/desconocido, arranque de producción, auth 401/200, SPA y
  assets; extras `silero` y `diarization` instalados e importados.
- `tools/verify_manifests.py --root <validation-dir> --strict`: 9/9 verificados,
  0 sin verificar, 0 ausentes, 0 con hash distinto.

### 6.3. Imagen y runtime

| Prueba | Resultado |
|---|---|
| Health / ready | 200 / 200 |
| API sin clave / con clave | 401 / 200 |
| SPA y asset JS | 200 / 200 |
| Transcripción real CrispASR | texto correcto, motor 0.8.57, CPU |
| Live real | 2 finales, 458 caracteres, 0 errores |
| Backup create/verify | correcto, revisión `c4d8f1a2b3e5` |
| Restore + transcripción nueva | correcto, `rewritten_paths=0` (sin rutas de fichero en la DB de la prueba) |
| UID | 10001 |
| Modelos/engine dentro de la imagen | `/models` y `/opt/crispasr` vacíos; no hay socket Docker |
| `db current` | `c4d8f1a2b3e5 (head)` |

Evidencia: `<validation-dir>/results/m7-release-final2/`.

### 6.4. Seguridad

| Comprobación | Resultado |
|---|---|
| `pip-audit` (56 componentes, todos los extras) | sin vulnerabilidades conocidas |
| `npm audit` (138 componentes) | 0 vulnerabilidades |
| Trivy imagen candidata | 3 críticas, 71 altas, 345 medias, 223 bajas, 47 desconocidas (689) |
| Trivy secretos en `dist/` | 0 |
| Contenido de wheel/sdist | sin secretos, bases, audio, modelos, tokens ni archivos del propietario |

Las tres críticas son las mismas de M7.4: dos en `libmbedcrypto16` y una en
`libxml2`, sin parche de Debian 13 en la fecha. No se aplicó una actualización
masiva. Detalle y exposición en [`docs/m7_security.md`](m7_security.md) §4.1 y
§10.

### 6.5. Hallazgos de la revisión del PR #7

Dos hallazgos de la revisión automática se corrigieron antes del merge:

| Hallazgo | Corrección | Prueba |
|---|---|---|
| El entrypoint de Docker ejecutaba `--version` antes de comparar el hash del binario | El SHA-256 se calcula y compara **antes** de ejecutar cualquier comando; un binario no verificado sale con código 65 y no se ejecuta | `tests/unit/test_entrypoint.py` (binario falso que no debe dejar marcador) |
| La restauración trataba `data/audio/x.wav` como relativo al destino, no al `data_dir` relativo del proceso | Las rutas relativas al directorio de trabajo se rebasan al directorio de datos comparando por componentes, sin aceptar prefijos ni `..` | `tests/unit/test_backup.py::test_restore_rebases_relative_data_dir_paths` |

La suite final queda en **628 tests backend** (10 omitidos).

## 7. Riesgos conocidos

| Riesgo | Impacto | Mitigación / estado |
|---|---|---|
| CVEs residuales en Debian 13 | Potencial en `libxml2`/`libsqlite3-0` al procesar entradas | No-root, `cap_drop`, read-only, límites de subida/duración, loopback; auditoría de una fecha |
| Imágenes opcionales con CVEs | Prometheus/Grafana/LiteLLM | Perfiles off por defecto, loopback, token `metrics`, contraseña de Grafana; no actualizadas |
| LiteLLM solo configuración | Fallo al activar el perfil | No es requisito de release; se documenta como no validado en ejecución |
| Diarización experimental | Etiquetas incorrectas o hablantes no detectados | D-09 abierta; no se afirma calidad; `num_speakers` exacto |
| Actas/resúmenes experimentales | Contenido factual incorrecto o inyección | D-10/D-13; revisión humana obligatoria; no se presenta como validado |
| Live no nativo | Latencia/segmentación distinta de streaming | Etiquetado explícito; M5-AC11 aceptado como excepción |
| Crecimiento SQLite por trabajo | 25 742 B/trabajo > umbral M4 | Deuda documentada; M7.7 mide disco total (1,26 GiB) |
| Sin GPU validada | No se puede prometer rendimiento GPU | M4-B bloqueado; no se extrapola |
| Imagen no bit-reproducible | Deriva de `apt` | Base por digest y versiones registradas; wheel/sdist sí reproducibles |
| Sandbox systemd no ejecutado | Directivas de montaje no verificadas | Unidad de sistema requiere `sudo`; solo sintaxis y unidad de usuario |
| Alpha | Esquema/configuración pueden cambiar | Migraciones documentadas; sin garantía de estabilidad |

## 8. Deudas y limitaciones aceptadas

Se mantienen documentadas, sin reescribir resultados:

- **M4-B:** validación del servidor y GPU; hardware no disponible.
- **Q-14/Q-15:** corpus natural y preguntas abiertas de validación.
- **M5-AC11:** sesión Live ≥ 10 min con excepción de integridad aceptada.
- **D-09:** diarización natural y habla solapada.
- **D-10:** calidad factual de actas.
- **D-13:** límites de detección de inyección.
- **Diarización de una hora:** no validada.
- **Crecimiento SQLite por trabajo:** 25 742 B/trabajo; no se oculta.
- **Sandbox systemd:** no ejecutado sin privilegios.
- **Qwen3-1.7B:** resultados negativos para actas; no se recomienda como modelo
  de calidad.
- **`stable=False` de M4:** se conserva; sus dos umbrales históricos (RSS desde
  el arranque +21,54 % y 25 742 B/trabajo) no son los de M7.7.

## 9. Cierre del soak y excepciones

El soak `soak-20261213T104720Z` cumple **18/18 criterios de éxito**; la
trazabilidad está en
[`docs/benchmarks/m7_soak_evidence.md`](benchmarks/m7_soak_evidence.md). Las
cifras clave: 28 800,405 s; 6 716 completados, 1 121 cancelados (1 119
programados + 2 en vuelo al cierre), 0 fallidos; 24/24 Live; 1/1 diarización
real; 32/32 LLM simulado; SQLite `ok`, WAL 0 B; 0 residuos; backup/restauración
y transcripción nueva correctos.

Excepciones **aceptadas por el propietario** el 2026-12-13:

1. **Preflight:** el de 900 s existe (`preflight-20261212T160242Z`, 900,403 s),
   pero es anterior a dos correcciones; el último preflight sobre el código
   corregido duró 300 s (`preflight5`). Es una desviación procedural, no un
   criterio de éxito. No se repite el soak; si se desea, puede ejecutarse un
   preflight de 900 s sobre el HEAD final antes de publicar.
2. **Espacio libre final:** el observador no instrumentó el espacio libre del
   sistema de ficheros. La comprobación post-hoc da 83,46 GiB libres; los
   umbrales eran 20/40 GiB y no se acercó. Se marca como no evaluable en la
   ventana y se solicita la excepción.

No se fabricaron métricas ausentes. El `foreign_key_check` se hizo después, en
solo lectura, sobre la base conservada; el `quick_check` sí se ejecutó 451 veces
durante la ventana.

## 10. Decisión de la puerta

La candidata está **lista para la revisión y decisión del propietario**. No se
publica nada hasta que el propietario lo autorice. En particular:

- no se abre PR;
- no se fusiona en `main`;
- no se crea tag ni release;
- no se sube a PyPI ni a GHCR;
- no se ejecuta M4-B;
- no se añaden funcionalidades.

Si el propietario aprueba, la publicación debe usar exactamente los artefactos
del inventario (o reconstruirlos y volver a validar), mantener los hashes y no
presentar la imagen local como si tuviera un digest de registro.

## 11. Índice de evidencia

| Tema | Evidencia |
|---|---|
| Soak | `docs/benchmarks/m7_soak.md`, `m7_soak_evidence.md`, `<validation-dir>/results/m7-soak/soak-20261213T104720Z/` |
| Protocolo y preflight | `docs/m7_soak_protocol.md`, `<validation-dir>/results/m7-soak/preflight-*/` |
| CI | `docs/m7_ci.md`, run `49155778163` (commit `7ff1b69`) |
| Empaquetado | `docs/m7_packaging.md`, `docs/releases/artifacts.md`, `m79-*.log` |
| Docker | `docs/m7_docker.md`, `<validation-dir>/results/m7-release-final2/` |
| Seguridad | `docs/m7_security.md`, `deploy/sbom/`, `<validation-dir>/results/m7-release-final2/trivy-*.json` |
| Recovery | `docs/m7_recovery.md`, `src/voxmancer/backup.py` |
| Instalación | `docs/m7_install.md`, `docs/quickstart.md` |
| Estado | `docs/project_status.md` |
