# ADR 0017 — VAD de energía con adaptador Silero opcional

- **Estado:** Aceptado
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m5_plan.md` §6, ADR 0016 (protocolo), ADR 0018
  (presupuesto), `docs/benchmarks/m5/vad_compare.json`

## Contexto

M5 necesita detectar voz en audio continuo para cerrar segmentos sin cortar las
primeras sílabas ni enviar silencio al modelo. El motor no hace VAD por sí mismo y la
API no debe importar PyTorch ni un runtime de inferencia pesado solo para detectar
actividad.

Alternativas consideradas:

| Opción | Dependencia | Coste CPU | Robustez esperada | Licencia |
|---|---|---|---|---|
| RMS/energía con suelo adaptativo | ninguna | muy bajo | media; confunde ruido estacionario fuerte | propia |
| Silero VAD (ONNX) | `onnxruntime` + modelo ~2,2 MB | bajo (RTF ~0,003) | alta en voz real | MIT (modelo y código) |
| WebRTC VAD (`webrtcvad`) | extensión C pequeña | muy bajo | media; modos agresivos cortan voz | BSD-3 |
| Silero VAD (torch) | `torch` + `torchaudio` | alto en RSS | alta | MIT |

## Evaluación realizada

Se comparó el VAD de energía con Silero VAD v5 (ONNX Runtime 1.32, CPU) sobre una
concatenación de 20,2 s con tres extractos reales de voz (Common Voice, 16 kHz),
1 s de silencio entre ellos y un estallido de ruido de 0,5 s en el silencio inicial.
La verdad terreno son los intervalos de voz, con 50 ms de margen en los bordes. El
detalle reproducible está en `tools/bench/vad_eval.py` y el resumen en
`docs/benchmarks/m5/vad_compare.json`.

| VAD | Precisión | Recall | F1 | RTF de CPU | Fracción de voz |
|---|---:|---:|---:|---:|---:|
| Energía, umbral 0,006 | 0,949 | 0,601 | 0,736 | **0,0015** | 0,498 |
| Energía, umbral 0,004 | 0,951 | 0,625 | 0,754 | **0,0015** | 0,517 |
| Silero VAD v5 ONNX | **1,000** | 0,592 | **0,744** | 0,0033 | 0,466 |

- Silero no produjo falsos positivos con el estallido de ruido; el VAD de energía sí
  detectó ~0,5 s de ese ruido.
- El recall es similar; la verdad terreno incluye partes de voz muy débiles y los
  bordes recortados, por lo que no se interpreta como calidad absoluta.
- Silero es ~2–3× más caro en CPU, pero sigue siendo despreciable frente al motor
  (RTF 0,003 frente a ~0,25 del 2B). La decisión no es de CPU sino de dependencia y
  superficie de mantenimiento.
- No se evaluó WebRTC VAD en esta ronda; queda como alternativa si se busca una
  extensión C sin ONNX Runtime.

## Decisión

1. **VAD de energía con suelo de ruido adaptativo** es la implementación base de M5:
   cero dependencias nuevas, determinista, testeable con señales sintéticas y RTF
   despreciable.
2. Umbral absoluto por defecto **0,006 RMS**, ratio de ruido 3×, suelo inicial 0,0025.
   Es un valor de arranque; se valida con el replay y se puede configurar.
3. La interfaz `Vad` es un protocolo. El adaptador **Silero V5 ONNX** está
   implementado como extra opcional (`voxmancer[silero]`, `VOXMANCER_LIVE_VAD=silero`)
   sin cambiar el segmentador ni la API. El modelo no se versiona.
4. `onnxruntime`, `numpy` y `torch` no son dependencias del runtime base. El VAD de
   energía sigue siendo el predeterminado.
5. La comparación de 10 min con Nano Q4_K y final-only no justifica cambiar el
   defecto: Silero generó 70 segmentos/3 vacíos frente a 99/8, pero su texto fue más
   largo y se alejó más del archivo completo (47,5 % de edición normalizada frente a
   16,1 %), con posibles voces omitidas en dos de sus vacíos. No se elige Silero por
   reducir el número de segmentos vacíos.
5. El VAD nunca decide el texto: solo propone segmentos. Un falso positivo se traduce
   en una llamada al motor y un posible segmento vacío, que se descarta sin enviar
   texto.

## Consecuencias

### Positivas

- Sin dependencias nuevas ni modelos extra en el arranque.
- Coste de CPU marginal; el presupuesto se dedica al motor.
- Fácil de testear y de explicar; los parámetros son visibles y configurables.
- La puerta a Silero queda abierta con una interfaz estable.

### Negativas

- Peor precisión que Silero en ruido no estacionario; puede enviar algún segmento de
  ruido al motor.
- El umbral requiere ajuste por entorno; se documenta y se mide.
- No detecta voz muy débil tan bien como un modelo entrenado.

### Neutras

- El adaptador Silero no cambia el protocolo ni los timestamps.

## Verificación

- Tests unitarios con silencio, tono, ruido y voz sintética: pre-roll, onset,
  silencio, máximo y flush.
- `tools/bench/vad_eval.py` reproduce la tabla anterior; no se ejecuta en CI.
- `tools/bench/compare_vad_10min.py` compara segmentos, voz, cobertura, falsos
  positivos y coste de VAD sobre la muestra de 10 min.
- `docs/benchmarks/m5/empty-segments-review.md` documenta los vacíos; no se
  reclasifican y la etiqueta humana queda pendiente.
- El replay de M5 mide falsos positivos/negativos indirectamente (segmentos vacíos,
  texto espurio) y la latencia.

## Referencias

- Silero VAD: `github.com/snakers4/silero-vad` (MIT); modelo V5 no redistribuido.
- `docs/benchmarks/m5.md` §6.7 y `docs/benchmarks/m5/vad-10min-20261211.json`.
- WebRTC VAD: `github.com/wiseman/py-webrtcvad` (BSD-3).
- `docs/m5_plan.md` §6.
