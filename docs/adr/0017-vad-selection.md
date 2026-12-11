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
3. La interfaz `Vad` es un protocolo. Un adaptador **Silero ONNX** puede añadirse como
   extra opcional (`voxmancer[live-silero]`) sin cambiar el segmentador ni la API.
4. No se añade `onnxruntime`, `torch` ni `webrtcvad` a las dependencias de runtime de
   M5. Si en M7 se demuestra que el VAD de energía pierde voz en el dominio real, se
   adopta Silero con una dependencia justificada y se repiten las pruebas.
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
- El replay de M5 mide falsos positivos/negativos indirectamente (segmentos vacíos,
  texto espurio) y la latencia.

## Referencias

- Silero VAD: `github.com/snakers4/silero-vad` (MIT).
- WebRTC VAD: `github.com/wiseman/py-webrtcvad` (BSD-3).
- `docs/m5_plan.md` §6.
