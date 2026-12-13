# M7.7 — Soak de ocho horas

**Run:** `soak-20261213T104720Z`  
**Commit:** `4c5d0da1d4b17c0fb62d97e608686180a2dbb3c4`  
**Imagen:** `sha256:5ac740809434ecb4bdadc51d5218b8be0f4f4a6f8d41844d9ad701381e546433` (revisión `6914e59`)  
**Ventana efectiva:** 28800.4 s  
**Fecha del informe:** 2026-12-13T18:47:25.792484+00:00  
**Trazabilidad criterio → evidencia:** [m7_soak_evidence.md](m7_soak_evidence.md)

## 1. Veredicto

**18/18 criterios de éxito cumplidos.** Se registra además **una desviación
procedural**: el último preflight sobre el código corregido duró 300 s, no los
900 s del protocolo; el preflight de 900 s existe pero es anterior a dos
correcciones. Se detalla en [m7_soak_evidence.md](m7_soak_evidence.md) §5 y no se
presenta como equivalente ni cambia el criterio.

| Criterio | Resultado | Valor |
|---|---|---|
| Ventana efectiva ≥ 28 800 s | ✅ | 28800.4 s |
| Sin aborto por memoria o caída | ✅ | None |
| Sin trabajos fallidos inesperados | ✅ | 0 |
| Sin procesos residuales | ✅ | 0 |
| Sin temporales abandonados | ✅ | 0 |
| Integridad SQLite | ✅ | ok |
| WAL tras checkpoint ≤ 4 MiB | ✅ | 0.0 B |
| Health p95 ≤ 100 ms | ✅ | 26.056 ms |
| Health p99 ≤ 500 ms | ✅ | 132.09 ms |
| RTF de pared p95 ≤ 0,30 (audio ≥ 30 s) | ✅ | 0.143 |
| RSS API tras 1 h ≤ +10 % | ✅ | -4.0 % |
| Pico del árbol ≤ 4,5 GiB | ✅ | 1.74 GiB RSS / 1.68 GiB PSS |
| RAM disponible ≥ 1 GiB | ✅ | 1.55 GiB (observador: 1.72 GiB) |
| Crecimiento de datos ≤ 10 GiB | ✅ | 1.3 GiB |
| Live sin más de un fallo | ✅ | 24/24 |
| Diarización real correcta | ✅ | 1/1 |
| LLM simulado completa el ciclo | ✅ | 32/32 |
| Trabajo nuevo sobre la restauración | ✅ | completed |

El veredicto `stable` de M4 se conserva como referencia separada; no sustituye estos criterios.
Veredicto M4 del harness: `stable=False`.

El veredicto legacy de M4 se calcula sobre toda la ventana, incluido el calentamiento, y conserva su umbral de crecimiento de base por trabajo. Los criterios M7.7 usan RSS tras la primera hora y crecimiento total de disco; por eso pueden diferir sin contradecirse. Causas registradas: api_rss_growth: API RSS grew 22634496 B from 105074688 B; limit is 10% of the first value; db_growth_per_job: database grew 172883968 B over 6716 completed job(s) = 25742 B/job; limit 16384 B/job.

El `stable=False` de M4 lo producen sus umbrales de ventana completa (no los de este protocolo):

| Comprobación M4 | Detalle |
|---|---|
| db_growth_per_job | database grew 172883968 B over 6716 completed job(s) = 25742 B/job; limit 16384 B/job |

## 2. Identidad y configuración

| Campo | Valor |
|---|---|
| Commit del run | `4c5d0da1d4b17c0fb62d97e608686180a2dbb3c4` (solo documentación sobre `6914e59`) |
| Imagen | `sha256:5ac740809434ecb4bdadc51d5218b8be0f4f4a6f8d41844d9ad701381e546433` · revisión de código `6914e59` |
| Host | AMD Ryzen 7 7730U with Radeon Graphics · 11.1 GiB · kernel 7.0.0-48-generic |
| Python | 3.11.15 |
| Motor | crispasr-cli 0.8.57 |
| Modelo | nano q4_k · `8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6` |
| Concurrencia de lote | 2 |
| Duración solicitada | 28800.0 s |
| Retención | audio 900 s · artefactos 1800 s · barrido 60 s |

## 3. Carga y trabajos

| Métrica | Valor |
|---|---|
| Enviados | 7837 |
| Completados | 6716 |
| Cancelados | 1121 |
| Fallidos | 0 |
| Cancelaciones programadas | 1119 |
| Throughput de audio | 17.88 audio-s/s |
| Health p50 / p95 / p99 | 4.195 / 26.056 / 132.09 ms |
| RTF de pared p50 / p95 / p99 (todas las duraciones) | 0.122 / 0.351 / 0.385 |
| RTF de pared p95 (audio ≥ 30 s) | **0.143** |

### Por variante

| Variante | Completados | RTF p50 | RTF p95 |
|---|---|---|---|
| en-030s | 840 | 0.138 | 0.151 |
| es-005s | 840 | 0.350 | 0.394 |
| es-015s | 840 | 0.173 | 0.193 |
| es-030s | 840 | 0.134 | 0.149 |
| es-060s | 839 | 0.109 | 0.117 |
| es-120s | 839 | 0.103 | 0.110 |
| es-300s | 839 | 0.093 | 0.099 |
| es-diar-060s | 839 | 0.117 | 0.126 |

## 4. Recursos

![Memoria](m7/memory.svg)

![CPU](m7/cpu.svg)

![Almacenamiento](m7/storage.svg)

![Latencia](m7/latency.svg)

| Serie | Primero | Último | Mínimo | Máximo |
|---|---|---|---|---|
| api_rss_bytes | 100.2 MiB | 121.8 MiB | 46.9 MiB | 135.2 MiB |
| inference_rss_bytes | 1.0 GiB | 509.4 MiB | 51.3 MiB | 1.7 GiB |
| inference_pss_bytes | 981.5 MiB | 497.1 MiB | 36.1 MiB | 1.6 GiB |
| inference_processes | 0.00 | 3.00 | 0.00 | 5.00 |
| memory_available_bytes | 5.7 GiB | 4.1 GiB | 1.5 GiB | 6.4 GiB |
| temperature_celsius_max | 62.50 | 68.00 | 60.00 | 71.85 |
| cpu_utilization | 0.52 | 0.51 | 0.09 | 1.00 |
| queue_depth | 0.00 | 0.00 | 0.00 | 1.00 |
| inference_in_flight | 0.00 | 1.00 | 0.00 | 2.00 |
| db_wal_bytes | 365.0 KiB | 169.2 MiB | 365.0 KiB | 169.2 MiB |
| db_bytes | 196.0 KiB | 165.1 MiB | 196.0 KiB | 165.1 MiB |
| wal_bytes | 169.0 KiB | 4.1 MiB | 169.0 KiB | 4.1 MiB |
| data_dir_total_bytes | 709.7 KiB | 1.3 GiB | 709.7 KiB | 1.3 GiB |
| api_fds | 27 | 30 | 27 | 37 |
| api_fds tras 1 h | 30 | 30 | 29 | 34 |
| api_threads | 14 | 14 | 13 | 17 |
| api_threads tras 1 h | 15 | 14 | 13 | 17 |
| tree_pss_bytes | 359.2 MiB | 1.27 GiB | 107.2 MiB | 1.68 GiB |
| tree_rss_bytes | 420.3 MiB | 1.29 GiB | 114.6 MiB | 1.74 GiB |
| tree_swap_bytes | 0 B | 6.4 MiB | 0 B | 249.4 MiB |

## 5. Live, diarización y LLM

| Sesión | Salida | Finales | Pared | Texto |
|---|---|---|---|---|
| live-01 | 0 | 2 | 32.996 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-02 | 0 | 2 | 43.998 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-03 | 0 | 2 | 33.661 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-04 | 0 | 2 | 31.638 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-05 | 0 | 2 | 40.217 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-06 | 0 | 2 | 37.364 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-07 | 0 | 2 | 31.613 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-08 | 0 | 2 | 37.321 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-09 | 0 | 2 | 32.372 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-10 | 0 | 2 | 37.87 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-11 | 0 | 2 | 32.296 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-12 | 0 | 2 | 33.387 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-13 | 0 | 2 | 38.344 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-14 | 0 | 2 | 31.615 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-15 | 0 | 2 | 42.151 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-16 | 0 | 2 | 31.777 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-17 | 0 | 2 | 38.515 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-18 | 0 | 2 | 39.53 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-19 | 0 | 2 | 40.359 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-20 | 0 | 2 | 31.836 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-21 | 0 | 2 | 40.893 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-22 | 0 | 2 | 36.806 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-23 | 0 | 2 | 38.194 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |
| live-24 | 0 | 2 | 35.128 s | La reunión de seguimiento revisa el estado del servicio de transcripción. El equ |

| Diarización | Hablantes | Turnos | Pared |
|---|---|---|---|
| succeeded | 2 | 3 | 56.442 |

| LLM simulado | Pared |
|---|---|
| succeeded | 2.036 |
| succeeded | 2.028 |
| succeeded | 2.028 |
| succeeded | 2.022 |
| succeeded | 2.034 |
| succeeded | 2.032 |
| succeeded | 2.03 |
| succeeded | 2.039 |
| succeeded | 2.1 |
| succeeded | 2.022 |
| succeeded | 2.041 |
| succeeded | 2.038 |
| succeeded | 2.04 |
| succeeded | 2.044 |
| succeeded | 2.028 |
| succeeded | 2.04 |
| succeeded | 2.034 |
| succeeded | 2.027 |
| succeeded | 2.034 |
| succeeded | 2.037 |
| succeeded | 2.026 |
| succeeded | 2.034 |
| succeeded | 2.032 |
| succeeded | 2.066 |
| succeeded | 2.095 |
| succeeded | 2.04 |
| succeeded | 2.033 |
| succeeded | 2.036 |
| succeeded | 2.03 |
| succeeded | 2.04 |
| succeeded | 2.223 |
| succeeded | 2.032 |

## 6. Integridad, retención y procesos

| Comprobación | Valor |
|---|---|
| Integridad SQLite | ok |
| Tamaño DB | 165.3 MiB |
| WAL tras checkpoint | 0.0 B |
| Ficheros fuera de TTL | 0 |
| Procesos residuales | 0 |
| Procesos terminados por el drenaje | 0 |
| Temporales | 0 |
| `quick_check` (451 muestras) | `ok` |
| `foreign_key_check` (post-hoc) | sin violaciones |
| Espacio libre final | no instrumentado; 83.46 GiB en comprobación post-hoc |

## 7. Post-run: backup, restauración y transcripción nueva

| Paso | Resultado |
|---|---|
| Backup | 486 ficheros · 884.9 MiB · `c4d8f1a2b3e5` |
| Restauración | 486 ficheros · 485 rutas reescritas |
| Transcripción nueva | La reunión de seguimiento revisa el estado del servicio de transcripción. |
| Trabajo sobre la restauración | completed |

## 8. Incidencias y desviaciones

- No se inyectaron fallos en la ventana nominal; las cancelaciones programadas forman parte del escenario y se contabilizan aparte. De las 1 121 cancelaciones, 1 119 eran programadas y 2 fueron los trabajos en vuelo cancelados por el cierre de la ventana (`state.finalizing`, ordinales 7836 y 7837). No son fallos.
- El preflight de 900 s existe (`preflight-20261212T160242Z`, 900,403 s), pero los dos defectos que corrigieron los preflights posteriores se encontraron después; el último preflight sobre el código corregido duró 300 s (`preflight5`). Es una desviación procedural registrada, no un criterio de éxito.
- El espacio libre exacto al cierre no lo instrumentó el observador. La comprobación post-hoc en el mismo sistema de ficheros da 83,46 GiB libres; se solicita la aceptación explícita de la excepción (no se repite el soak).
- El LLM es un stub local: valida ciclo de vida y estados, no calidad.
- El host comparte CPU y RAM con otros procesos; las cifras no son un benchmark de producto.
- La ventana previa `soak-20261212T165203Z` se interrumpió a las 5 h 22 min al detener systemd el scope de la sesión del agente. Su evidencia parcial se conserva en `INTERRUPTED.md` y no se usa para este veredicto; la ventana de 8 h es `soak-20261213T104720Z`.
- Después del soak se corrigió el nombre accesible del enlace de trabajos del panel (solo frontend) para que la auditoría axe pase también cuando hay filas. La imagen del soak es `6914e59`; la imagen final se reconstruye con ese cambio y se valida de nuevo.

## 9. Limitaciones

- El barrido de retención limita su intervalo a 30 s como mínimo, aunque VOXMANCER_RETENTION_SWEEP_S sea menor.
- El `foreign_key_check` no se ejecutó dentro de la ventana: se hizo después, en solo lectura, sobre la base conservada. El `quick_check` sí se ejecutó cada 60 s (451 muestras).
- La cifra de memoria mínima se informa con el peor de los dos muestreadores (1,55 GiB), no con el más favorable.
- El informe se refiere al commit de código `6914e59` y a la imagen `sha256:5ac74080…6433`. Los commits posteriores hasta el HEAD final solo añaden documentación, pruebas y un arreglo de accesibilidad del frontend; no se atribuye a esos commits la ventana de 8 h.

El histórico M4 con `stable=False` se conserva sin reescribir. Este informe no declara seguridad de release ni sustituye la revisión del propietario.

