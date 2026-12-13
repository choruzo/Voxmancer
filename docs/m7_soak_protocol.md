# M7.7 — Protocolo del soak de ocho horas

**Estado:** congelado antes de la ejecución. Los criterios de este documento no
se cambian después de observar resultados. Cualquier desviación se registra como
incidencia y no se presenta como cumplimiento.

## 1. Objetivo

Validar durante **28 800 s efectivos** (8 h) que el servicio sigue aceptando y
completando trabajos con inferencia real, sin fugas de memoria o descriptores,
sin procesos huérfanos, sin corrupción de SQLite y sin pérdida silenciosa de
resultados. No es una prueba de calidad ASR ni una validación de rendimiento
representativa de otro hardware.

## 2. Identidad congelada

| Campo | Valor |
|---|---|
| Rama | `feat/m7-distribution` |
| Commit | el HEAD anotado en `docs/benchmarks/m7_soak.md` al iniciar; sin cambios durante la ventana |
| Imagen Docker | `voxmancer:0.1.0-alpha` construida desde ese commit; digest e ID en el informe |
| Host | AMD Ryzen 7 7730U, 16 hilos, 11 334 MiB RAM, NVMe 282 GB, sin GPU |
| Sistema | Linux x86_64; versión de kernel en `fingerprint.json` |
| Python | 3.11.15 (venv local del repositorio) |
| CrispASR | 0.8.57, SHA-256 `4d29d4c23777ac9de64f2e122a1b575cb0ffb9eff224029f23d7cc3cb5d05f3b` |
| Modelo ASR | Cohere Transcribe 2.0 Nano Q4_K, SHA-256 `8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6` |
| Diarización | sherpa-onnx 2.0.4; segmentación `220ad67c…079`, embedding `f1ee61be…a1498` |
| ffmpeg | versión del host registrada en `fingerprint.json` |
| Configuración | motor `crispasr-cli`; 4 hilos; concurrencia de lote 2; diarización `sherpa-onnx`, máx. 2 hablantes y 60 s; retención audio 900 s, artefactos 1800 s, barrido 60 s; LLM local simulado |
| Artefactos | `<validation-dir>` (0700; ficheros 0600), fuera del repositorio y de `/tmp` |

El motor se verifica con `VOXMANCER_CRISPASR_SHA256` antes de ejecutarlo. La
imagen se construye desde el mismo commit y se ejecuta una transcripción real
con ella antes del soak.

## 3. Carga nominal

La ventana nominal no inyecta fallos. Las cancelaciones programadas son parte
del escenario nominal y se cuentan aparte de los fallos espontáneos.

- **ASR real por lotes:** ciclo determinista de ocho clips sintéticos locales
  (`es-005s`, `es-015s`, `es-030s`, `es-060s`, `es-120s`, `es-300s`,
  `es-diar-060s`, `en-030s`), con 2 trabajos en vuelo. El clip de 60 s con dos
  voces se usa además para la diarización. Semilla: no aplica; el orden es
  cíclico y las cancelaciones usan el ordinal.
- **Cancelaciones:** cada séptimo trabajo, a los 0,8 s de enviarse, en cola o en
  ejecución según el estado real. Una cancelación aceptada no es un fallo. Un
  trabajo que termina antes de la cancelación se registra como completado.
- **Live final-only:** replay reproducible del clip `es-030s` a tiempo real cada
  20 min (aprox. 24 sesiones), sin parciales, con la misma API y el mismo motor.
- **Diarización real:** una solicitud sobre el primer trabajo completado del
  clip de dos voces, con `num_speakers=2`, dentro de la duración validada (60 s).
- **LLM simulado:** una solicitud de resumen cada 15 min contra un stub local
  compatible con OpenAI. Valida el ciclo de vida, la cola y los estados; **no**
  valida calidad ni se presenta como inferencia LLM real.
- **Retención:** TTL de audio 900 s y artefactos 1800 s, barrido cada 60 s. Se
  conservan los trabajos y se comprueba que no queden referencias a ficheros
  caducados.

## 4. Muestreo y observador

- `tools/bench/soak.py`: una muestra cada 5 s; health cada 2 s; resultados y
  muestras en JSONL con `flush`.
- `tools/bench/soak_observer.py`: proceso independiente cada 5 s; PSS/RSS/swap,
  hilos y descriptores del API y de **todo su árbol**; RAM/swap del host, CPU,
  load, temperatura; tamaño de SQLite/WAL/SHM y de `audio`/`artifacts`/`work`/
  `tmp`; `PRAGMA quick_check` cada 60 s; resumen atómico cada minuto.
- `tools/bench/soak_scenarios.py`: Live, diarización y LLM; un JSONL aparte.
- La evidencia se escribe en
  `<validation-dir>/results/m7-soak/<run-id>/` y sobrevive a un
  reinicio del host. Si el host se reinicia, se conservan las líneas parciales,
  se registra la causa y **no se declara una ventana continua de 8 h**.

## 5. Presupuesto de recursos

| Recurso | Presupuesto | Aborto |
|---|---|---|
| CPU | 8 de 16 hilos para el soak; el resto para el sistema | no aplica |
| RAM | ≤ 6 GiB del árbol de inferencia + API | `MemAvailable` < 1 GiB |
| Disco | crecimiento ≤ 10 GiB; libre ≥ 40 GiB al terminar | libre < 20 GiB |
| Procesos | 1 API, ≤ 2 CrispASR de lote, ≤ 1 diarización, ≤ 1 Live | proceso ajeno al marcador del run |
| Descriptores | crecimiento del API ≤ 64 tras la primera hora | fuga sostenida > 1 fd/min |
| Hilos | crecimiento del API ≤ 20 tras la primera hora | fuga sostenida |

## 6. Criterios de éxito

Se exigen **todos**:

1. Ventana efectiva ≥ 28 800 s medida por el harness.
2. Cero OOM y cero abortos por memoria; el API nunca muere de forma espontánea.
3. Cero errores inesperados de integridad: `quick_check=ok` en cada muestra,
   `integrity_check=ok` y `foreign_key_check` vacío al final.
4. Cero procesos hijos residuales tras el drenaje.
5. Cero temporales abandonados tras la limpieza.
6. Cero pérdidas silenciosas: todo trabajo enviado tiene estado terminal; una
   muestra de resultados completados se puede leer; toda análisis solicitada
   termina en estado terminal.
7. Límite de concurrencia respetado: `voxmancer_inference_in_flight` ≤ 3
   (2 de lote + 1 Live) y nunca por encima de la configuración declarada.
8. SQLite íntegro y WAL recuperable: tras el checkpoint final, WAL ≤ 4 MiB.
9. El servicio acepta y completa un trabajo nuevo al final (y otro sobre la
   restauración del backup).
10. Salud: p95 ≤ 100 ms y p99 ≤ 500 ms.
11. Latencia de lote: RTF de pared p95 ≤ 0,30 y pared p95 ≤ máx(10 s,
    0,30 × duración del audio) para clips de **≥ 30 s**. Referencia M4: RTF
    0,081 con Nano Q8_0; se deja margen por la carga concurrente y el hardware
    compartido. Los clips de 5–15 s se informan aparte porque el arranque y la
    carga de pesos dominan su pared y no miden rendimiento sostenido. Esta
    precisión se fijó tras el preflight del 2026-12-12 y antes del soak.
12. Memoria: crecimiento de RSS del API ≤ 10 % tras la primera hora; pico del
    árbol ≤ 4,5 GiB; mínimo de RAM disponible ≥ 1 GiB.
13. Disco: crecimiento del directorio de datos ≤ 10 GiB.
14. Descriptores e hilos del API sin fuga sostenida tras la primera hora.
15. Live: todas las sesiones programadas terminan con evento `completed` y texto
    no vacío; se admite investigar una sesión fallida, pero no declarar éxito si
    hay más de una.
16. Diarización: al menos una solicitud real termina `succeeded` con
    `speaker_count ≥ 1` (se espera 2) y sin error.
17. LLM: al menos una solicitud termina `succeeded`; la calidad no se evalúa.

## 7. Criterios de aborto

Se aborta y se documenta si ocurre cualquiera de estos:

- `MemAvailable` < 1 GiB o el kernel mata un proceso (OOM).
- El API muere, deja de responder o el harness registra `server_died`.
- `quick_check` distinto de `ok`, corrupción de FTS5, o fallo de claves foráneas.
- Crecimiento de disco > 10 GiB o libre < 20 GiB.
- Fuga sostenida de descriptores o hilos que no se estabiliza.
- Más de una sesión Live fallida o una diarización con error de backend.
- Reinicio del host: se conserva lo parcial y se marca la ventana como
  interrumpida; no se declara continua.

## 8. Calentamiento y tendencia

Las primeras muestras incluyen arranque, carga de pesos y establecimiento de
cachés. El informe separa:

- **Calentamiento:** primeros 60 min, excluidos de los slopes de crecimiento.
- **Régimen:** desde el minuto 60 hasta el final, usado para RSS del API,
  descriptores, hilos, DB y disco.
- **Histórico M4:** se conserva el resultado `stable=False` original y no se
  reescribe con este run.

## 9. Procedimiento

1. Congelar commit, construir la imagen y ejecutar una transcripción real con
   CrispASR (no fake).
2. Ejecutar un **preflight de 900 s** con el mismo stack. No se inicia el soak si
   el preflight falla funcionalmente, no hay memoria o hay un problema de disco.
3. Ejecutar el soak nominal de 28 800 s con
   `tools/bench/run_m7_soak.sh`.
4. Drenar trabajos, comprobar procesos, hacer checkpoint WAL, integridad,
   revisar temporales, crear backup, restaurarlo y transcribir de nuevo.
5. Generar `docs/benchmarks/m7_soak.md` con tablas, gráficas, incidencias y
   limitaciones.

## 10. Protección frente a reinicios

Todo el harness, los logs, las muestras y los backups viven en el directorio
persistente de validación. No se usan `/tmp` ni el árbol del repositorio para
evidencias. Si hay un reinicio externo, se conservan las evidencias parciales,
se registra la causa y se distingue explícitamente entre prueba continua y
prueba acumulada. No se modifica la programación de reinicios, la energía ni la
configuración del kernel sin permiso del propietario.

## 11. Preflight

El procedimiento exigía **900 s**. Se ejecutaron varios preflights con el mismo
stack (motor real, Live, diarización y LLM simulado):

| Run | Duración | Trabajos | Resultado |
|---|---:|---|---|
| `preflight-20261212T160242Z` | **900,403 s** | 235 enviados, 200 completados, 35 cancelados, 0 fallidos | `ok` |
| `preflight5-20261212T164139Z` | 300,404 s | 81 enviados, 68 completados, 13 cancelados, 0 fallidos | `ok` |

El preflight de 900 s se ejecutó antes de que los preflights posteriores
descubrieran dos defectos: sidecars SQLite que aparecían después del manifiesto
y filas `normalized_wav` huérfanas al cancelar. Ambos se corrigieron con
pruebas. El último preflight sobre el código corregido, `preflight5`, duró
**300 s, no 900 s**.

**Desviación registrada (2026-12-13):** no se cambia el criterio de 900 s ni se
presenta el preflight de 300 s como equivalente. El soak se inició con las
correcciones y con la imagen `6914e59`, pero el código final corregido no tuvo
un preflight de 900 s completo. Es una desviación **procedural**, no un criterio
de éxito del soak; se solicita su aceptación explícita. Si el propietario lo
prefiere, puede ejecutarse un preflight de 900 s sobre el HEAD final antes de
publicar; no se repite la ventana de 8 h.

El preflight de 900 s validó salud, integridad/WAL, Live, diarización, LLM y
creación de backup; la verificación y restauración completas, con transcripción
nueva, se validaron en `preflight5` (300 s) y en la ventana de 8 h. La evidencia
está en `<validation-dir>/results/m7-soak/preflight-20261212T160242Z/` y
`.../preflight5-20261212T164139Z/`.
