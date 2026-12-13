# M7.7 — Trazabilidad de criterios y evidencias

**Run:** `soak-20261213T104720Z`  
**Ventana:** 28 800,405 s continuos  
**Commit de código:** `6914e59` (el HEAD del run, `4c5d0da`, solo añadía
documentación)  
**Informe principal:** [m7_soak.md](m7_soak.md)  
**Directorio persistente:**
`<validation-dir>/results/m7-soak/soak-20261213T104720Z/`

Este documento une cada criterio congelado de
[m7_soak_protocol.md](../m7_soak_protocol.md) con el dato y el fichero que lo
sostienen. No sustituye al informe ni cambia los criterios originales. Las
comprobaciones marcadas **post-hoc** se hicieron después del cierre sobre los
mismos ficheros conservados; no se presentan como muestras tomadas durante la
ventana.

## 1. Criterios de éxito (17)

| # | Criterio original | Resultado | Evidencia |
|---|---|---|---|
| 1 | Ventana efectiva ≥ 28 800 s | **28 800,405 s** | `summary.json` → `duration_s_actual` |
| 2 | Cero OOM/abortos; el API no muere solo | 0 abortos; `abort_reason=null`; `api_died=false`; 0 fallidos | `summary.json`; `observer/observer-summary.json`; `results.jsonl` |
| 3 | Integridad: `quick_check=ok`, `integrity_check=ok`, FK vacío | 451 muestras `quick_check=ok`; `integrity_ok=true`; FK sin filas (post-hoc) | `observer/observer.jsonl`; `summary.json` → `database`; `verification/integrity-post-run.txt` |
| 4 | Cero procesos hijos residuales | 0 | `summary.json` → `residual.processes=[]` |
| 5 | Cero temporales abandonados | 0 obsoletos; `tmp` 0 ficheros | `summary.json` → `retention.stale_files`, `retention.dirs.tmp` |
| 6 | Cero pérdidas silenciosas | 7 837 enviados = 6 716 completados + 1 121 cancelados + 0 fallidos; 24 Live, 1 diarización y 32 LLM en estado terminal; resultado restaurado legible | `results.jsonl`; `scenarios/scenarios.jsonl`; `post/restored-result.json` |
| 7 | Concurrencia ≤ 3 y ≤ configuración | máximo **2** (configurado 2 de lote + 1 Live) | `samples.jsonl` → `inference_in_flight`; `summary.json` |
| 8 | SQLite íntegro; WAL ≤ 4 MiB tras checkpoint | WAL **0 B**; DB 165,3 MiB | `summary.json` → `database`; `post/` |
| 9 | Trabajo nuevo al final y sobre la restauración | trabajos finales terminales; trabajo restaurado `completed`; nueva transcripción correcta | `results.jsonl`; `post/restored-job-id.txt`; `post/restored-result.json`; `post/new-transcription.json` |
| 10 | Salud p95 ≤ 100 ms, p99 ≤ 500 ms | p95 **26,056 ms**; p99 **132,09 ms** | `summary.json` → `health_ms` |
| 11 | RTF de pared p95 ≤ 0,30 para audio ≥ 30 s; pared p95 ≤ máx(10 s, 0,30 × duración) | RTF p95 **0,143**; pared p95 30 s **4,49 s** (límite 10), 60 s **7,41 s** (18), 114,9 s **12,70 s** (34,47), 298,8 s **29,72 s** (89,63) | `results.jsonl`; cálculo reproducible en §3 |
| 12 | RSS API tras 1 h ≤ +10 %; pico del árbol ≤ 4,5 GiB; RAM disponible ≥ 1 GiB | RSS **−3,98 %**; pico del árbol **1,74 GiB RSS / 1,68 GiB PSS**; RAM mínima **1,55 GiB** | `samples.jsonl`; `observer/observer.jsonl`; `verification/metrics.json` |
| 13 | Crecimiento del directorio de datos ≤ 10 GiB | **1,26 GiB** | `summary.json` → `resources.data_dir_total_bytes` |
| 14 | Descriptores e hilos del API sin fuga tras la primera hora | FDs **30 → 30** (máx. 34); hilos **15 → 14** (máx. 17); delta 0 / −1 | `observer/observer.jsonl`; `verification/metrics.json` |
| 15 | Live: todas las sesiones `completed` con texto no vacío | **24/24**, salida 0, dos finales y texto no vacío | `scenarios/scenarios.jsonl`; `scenarios/live/` |
| 16 | Diarización real `succeeded`, `speaker_count ≥ 1` | **1/1**, 2 hablantes, 3 turnos, 56,442 s | `scenarios/scenarios.jsonl`; `summary.json` |
| 17 | LLM simulado al menos una vez `succeeded` | **32/32** | `scenarios/scenarios.jsonl` |

**Resultado: 18/18 criterios del informe principal**, contando el criterio de
trabajo nuevo sobre la restauración como el número 18 del informe. Los 17
criterios de la lista del protocolo están cubiertos arriba.

## 2. Presupuesto de recursos y mediciones solicitadas

| Serie | Valor | Fuente |
|---|---|---|
| Descriptores del API, primera hora | 27 → 37, máximo 37 | observador |
| Descriptores del API, régimen (≥ 1 h) | 30 → 30, mínimo 29, máximo 34 | observador |
| Hilos del API, primera hora | 14 → 17, máximo 17 | observador |
| Hilos del API, régimen (≥ 1 h) | 15 → 14, mínimo 13, máximo 17 | observador |
| Descriptores de todo el árbol | mínimo 30, máximo 43 | observador |
| Hilos de todo el árbol | mínimo 13, máximo 81 | observador |
| PSS del API | mínimo 39,0 MiB, máximo 122,2 MiB | observador |
| PSS del árbol | mínimo 107,2 MiB, máximo **1,68 GiB** | observador |
| RSS del árbol | mínimo 114,6 MiB, máximo **1,74 GiB** | observador |
| Swap del API | máximo 78,6 MiB; último 6,4 MiB | observador |
| Swap del árbol | máximo **249,4 MiB**; último 6,4 MiB | observador |
| Swap libre del host | mínimo 32 KiB; último 9,0 MiB | observador |
| RAM disponible, observador | mínimo **1,72 GiB** | observador |
| RAM disponible, harness | mínimo **1,55 GiB** | `samples.jsonl` |
| Concurrencia de inferencia | máximo **2** | harness |
| `quick_check` | 451 muestras, todas `ok` | observador |
| `foreign_key_check` | sin violaciones (post-hoc) | `verification/integrity-post-run.txt` |
| Espacio libre final | **no instrumentado**; 83,46 GiB disponibles en la comprobación post-hoc | `verification/disk-free-post-run.txt` |

### 2.1. Conciliación de la memoria mínima

El informe principal mostraba dos cifras porque hay dos muestreadores
independientes:

- El **harness** (`samples.jsonl`, cada 5 s) vio un mínimo de
  **1 660 276 736 B = 1,55 GiB**.
- El **observador independiente** (`observer.jsonl`, cada 5 s con otro desfase)
  vio un mínimo de **1 849 827 328 B = 1,72 GiB**.

No son contradictorias: son instantes y procesos de medida distintos. Para no
elegir la favorable, el criterio se evalúa con el **límite inferior, 1,55 GiB**.
Sigue por encima del mínimo de 1 GiB. El informe y la puerta se corrigen a
1,55 GiB, con la cifra del observador como referencia.

### 2.2. Espacio libre final: excepción solicitada

El observador registró tamaño de datos, DB, WAL, audio, artefactos y `work`,
pero **no** el espacio libre del sistema de ficheros. No se inventa una cifra
final. La comprobación posterior en el mismo sistema de ficheros dio
**89 619 042 304 B = 83,46 GiB libres**, y el crecimiento de datos fue de
1,26 GiB. El umbral de aborto era 20 GiB y el presupuesto exigía ≥ 40 GiB al
terminar; no se acercó a ninguno.

Se solicita la **aceptación explícita de esta excepción**: el valor exacto al
cierre de la ventana no es evaluable; la cota post-hoc es 83,46 GiB libres y no
hay evidencia de presión de disco. No se repite el soak de 8 h.

## 3. Cálculo de latencia para audio ≥ 30 s

Sobre los 5 036 trabajos completados con `audio_seconds ≥ 30`:

| Duración | n | Pared p95 | Límite `máx(10 s, 0,30 × duración)` |
|---|---:|---:|---:|
| 30,0 s | 1 680 | 4,49 s | 10,00 s |
| 60,0 s | 1 678 | 7,41 s | 18,00 s |
| 114,9 s | 839 | 12,70 s | 34,47 s |
| 298,8 s | 839 | 29,72 s | 89,63 s |

RTF de pared p95 del conjunto ≥ 30 s: **0,143**. El valor 0,351 de la tabla
general del informe incluye los clips de 5 s y 15 s, que el protocolo pide
informar por separado porque el arranque y la carga de pesos dominan su pared.
No se usa para el criterio 11.

## 4. Cancelaciones: 1 119 programadas y 2 adicionales

El harness programa una cancelación cada 7 trabajos: `floor(7837 / 7) = 1119`.
Las otras **2** no son fallos ni cancelaciones espurias:

| Ordinal | Enviado en t | Cancelado en | Motivo |
|---:|---:|---:|---|
| 7836 | 28 795,28 s | 28 800,00 s (aprox.) | cierre de la ventana: el harness cancela los trabajos en vuelo (`state.finalizing`) |
| 7837 | 28 798,49 s | 28 800,00 s (aprox.) | cierre de la ventana |

Ambas fueron aceptadas (`cancel_accepted=true`) y terminaron `cancelled`. El
código está en `tools/bench/soak.py` (`state.finalizing` → `_request_cancel`).
No cuentan como fallos; el resumen las separa como `cancel_scheduled=1119` y
`cancelled=1121`.

## 5. Preflight: 900 s exigidos y 300 s finales

El protocolo exige un preflight de **900 s**. Sí existe:

| Run | Duración | Enviados | Completados | Cancelados | Fallidos |
|---|---:|---:|---:|---:|---:|
| `preflight-20261212T160242Z` | **900,403 s** | 235 | 200 | 35 | 0 |
| `preflight5-20261212T164139Z` | 300,404 s | 81 | 68 | 13 | 0 |

**Desviación registrada:** el preflight de 900 s se ejecutó **antes** de que los
preflights posteriores descubrieran dos defectos (sidecars SQLite posteriores al
manifiesto y filas `normalized_wav` huérfanas al cancelar). El último preflight
sobre el código corregido, `preflight5`, duró **300 s**, no 900 s. El soak se
inició después con esas correcciones y con la imagen `6914e59`.

No se cambia el criterio de 900 s ni se presenta el preflight de 300 s como
equivalente. Es una **desviación procedural**, no un criterio de éxito del soak.
Se solicita su aceptación explícita o, si el propietario lo prefiere, se puede
ejecutar un preflight de 900 s sobre el HEAD final antes de la publicación; no
se repite la ventana de 8 h.

## 6. `stable=False` de M4: dos umbrales históricos

El veredicto legacy se conserva sin reescribir. Sus dos comprobaciones
incumplidas son:

| Comprobación M4 | Valor | Límite | Por qué no contradice M7.7 |
|---|---:|---:|---|
| `api_rss_growth` | +22 634 496 B desde 105 074 688 B = **+21,54 %** | 10 % del primer valor, sobre toda la ventana | M7.7 mide el RSS **después de la primera hora** y obtiene **−3,98 %** |
| `db_growth_per_job` | 172 883 968 B / 6 716 = **25 742 B/trabajo** | 16 384 B/trabajo | M7.7 mide **crecimiento total de datos ≤ 10 GiB** (1,26 GiB); el crecimiento por trabajo sigue siendo una deuda documentada, no un fallo del soak |

El M4 legacy calcula desde la primera muestra, incluido el calentamiento, y
conserva su umbral por trabajo. No se usa para declarar el resultado de M7.7 ni
se reescribe el histórico.

## 7. Evidencias y hashes

| Fichero | Contenido |
|---|---|
| `<validation-dir>/results/m7-soak/soak-20261213T104720Z/summary.json` | resumen del harness, recursos, DB, retención, veredicto legacy |
| `.../samples.jsonl` | 5 513 muestras del harness (5 s) |
| `.../results.jsonl` | 7 837 registros de trabajos |
| `.../observer/observer.jsonl` | 5 391 registros del observador (5 s) |
| `.../observer/observer-summary.json` | agregados del observador |
| `.../scenarios/scenarios.jsonl` | 24 Live, 1 diarización, 32 LLM |
| `.../post/` | backup, verificación, restauración, trabajo y transcripción nuevos |
| `.../verification/metrics.json` | valores usados en este documento |
| `.../verification/integrity-post-run.txt` | `quick_check`/`foreign_key_check` post-hoc |
| `.../verification/disk-free-post-run.txt` | espacio libre post-hoc |
| `.../verification/database.sha256` | SHA-256 de la DB conservada |

`database.sha256` permite comprobar que la base no cambió después del cierre.
La comprobación de integridad post-hoc es de solo lectura y no modifica el
fichero.
