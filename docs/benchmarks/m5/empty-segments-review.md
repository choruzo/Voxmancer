# Revisión local de los segmentos vacíos (replay 10 min)

- **Fecha:** 2026-12-11.
- **Sesión:** `live-real-10min-20261211`, energía VAD, Nano Q4_K, final-only/partial+final.
- **Resultado original:** 99 segmentos esperados, 91 con texto, 8 vacíos. La sesión es
  **`completed_incomplete`** y no se reescribe.
- **Datos privados:** el WAV y los fragmentos no se versionan. Solo se publican
  métricas objetivas y una etiqueta candidata; la etiqueta humana queda pendiente.

## Procedimiento

```bash
.venv/bin/python tools/bench/review_live_empties.py \
  --wav "$VOXMANCER_PRIVATE_SESSION_WAV" \
  --full-json "$VOXMANCER_PRIVATE_FULL_JSON" \
  --ids 8,11,14,15,38,39,43,45 \
  --extract-dir "$VOXMANCER_PRIVATE_REVIEW_DIR" \
  --out docs/benchmarks/m5/empty-segments-20261211.json
```

El script reejecuta el mismo segmentador de energía sobre el WAV, extrae cada
fragmento a un directorio local y calcula RMS, pico, cobertura de palabras del archivo
completo y una categoría **candidata**. Después, una persona escucha los fragmentos y
elige una de estas etiquetas:

`silencio` · `ruido` · `voz de fondo` · `conversación cruzada` · `voz inteligible
omitida` · `fallo de segmentación` · `respuesta vacía del modelo`.

No se acepta una etiqueta automática como definitiva y no se cambia el resultado de
integridad.

## Evidencia objetiva

| ID | Intervalo | Dur. | RMS | Pico | Palabras del archivo completo | Silero (fracción de voz) | Candidata |
|---:|---|---:|---:|---:|---:|---:|---|
| 8 | 29,78–30,52 | 0,74 s | 0,00386 | 0,031 | 0 | 0,00 | ruido o voz de fondo |
| 11 | 44,04–44,92 | 0,88 s | 0,00524 | 0,045 | 0 | 0,00 | ruido o voz de fondo |
| 14 | 67,20–67,92 | 0,72 s | 0,00789 | 0,065 | 0 | 0,33 | ruido o voz de fondo |
| 15 | 72,18–74,38 | 2,20 s | 0,01356 | 0,129 | 0 | 0,05 | ruido o voz de fondo |
| 38 | 305,76–306,48 | 0,72 s | 0,00819 | 0,079 | 0 | 0,11 | ruido o voz de fondo |
| 39 | 306,88–308,32 | 1,44 s | 0,00685 | 0,068 | 0 | 0,03 | ruido o voz de fondo |
| 43 | 348,64–351,80 | 3,16 s | 0,05065 | 0,722 | 0 | 0,03 | ruido o voz de fondo |
| 45 | 354,88–356,80 | 1,92 s | 0,01790 | 0,280 | 0 | 0,04 | ruido o voz de fondo |

Ninguno tiene palabras del archivo completo solapadas según sus timestamps. Eso
**no** demuestra que sean silencio: pueden ser ruido, voz lejana o conversación
cruzada. El ID 43 tiene energía y pico altos, así que no se etiqueta como silencio.
Silero considera voz en muy pocos frames (0–33 %); tampoco se usa como etiqueta
definitiva. La clasificación final requiere escuchar los fragmentos.

## Lectura

- No se selecciona Silero solo porque reduzca segmentos vacíos; hay que comprobar que
  no elimina voz inteligible.
- La comparación de VAD de 10 min está en `vad-10min-20261211.json`.
- La matriz de aceptación mantiene la excepción `completed_incomplete` de M5-AC11.
## Comparación con Silero

Silero produjo 3 segmentos vacíos (18, 31, 32) frente a 8 del VAD de energía. Eso
**no** demuestra que sea mejor: los IDs 31 y 32 solapan palabras del archivo completo
y Silero marca voz en el 62–63 % de sus frames; son candidatos a **voz inteligible
omitida**, no a ruido. El ID 18 solapa parcialmente. La etiqueta humana sigue
pendiente y no se usa el conteo de vacíos como criterio de calidad.

| ID | Intervalo | RMS | Silero (fracción de voz) | Candidata |
|---:|---|---:|---:|---|
| 18 | 157,34–158,88 | 0,0118 | 0,195 | solapamiento parcial con voz |
| 31 | 198,52–201,50 | 0,0526 | 0,617 | voz presente en archivo completo |
| 32 | 202,16–204,06 | 0,0460 | 0,632 | voz presente en archivo completo |

Evidencia completa: `empty-segments-silero-20261211.json`.
