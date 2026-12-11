# ADR 0020 — Diarización local como post-proceso opcional

- **Estado:** Propuesto (pendiente de aprobación del propietario)
- **Fecha:** 2026-12-11
- **Decisores:** propietario del proyecto
- **Relacionado:** `docs/m6_plan.md` §3, ADR 0001 (alcance), ADR 0007
  (retención), ADR 0017 (VAD), R-15 (licencias), R-33

## Contexto

M6 debe separar hablantes sin convertir la GPU en requisito ni asumir que un
hablante es una persona conocida. El motor ASR de Voxmancer **no diariza**. Hay que
elegir modalidad (tiempo real frente a post-proceso), backend y contrato de salida.

Alternativas evaluadas:

| Opción | Dependencias | Hardware | Licencia | Notas |
|---|---|---|---|---|
| `sherpa-onnx` (segmentación + embeddings ONNX) | `onnxruntime`, `numpy` | CPU; GPU opcional | Apache-2.0 (código); modelos aparte | ligero, sin PyTorch, modelos locales |
| `pyannote.audio` 3.x | `torch`, `torchaudio`, `pyannote` | CPU lenta; GPU recomendada | MIT (código); modelos con acceso condicional | calidad alta, instalación pesada y descarga de modelos |
| NeMo / Sortformer | `torch`, `nemo_toolkit` | GPU práctica | Apache-2.0 | muy pesado para el host actual |
| Agrupación por energía/VAD | ninguna | CPU | propia | **no distingue hablantes**; solo válido como doble sintético de tests |

El host de desarrollo tiene 11 GiB, CPU sin AVX-512 y sin GPU utilizable (R-23).
Añadir PyTorch al entorno base contradice NFR-06 (CPU sin CUDA) y el presupuesto de
dependencias de ADR 0003.

## Decisión

1. **Modalidad inicial: post-proceso del audio completo** de un job terminado. No
   hay diarización en vivo en M6; el resultado se calcula cuando el usuario lo pide.
2. La interfaz `Diarizer` es un protocolo (`diarize(request) -> DiarizationResult`)
   con capacidades declaradas. El núcleo no importa ningún backend.
3. **Adaptador de referencia para evaluar: `sherpa-onnx`**, instalado con el extra
   `voxmancer[diarization]`. Los modelos se referencian por ruta local
   (`VOXMANCER_DIARIZATION_SEGMENTATION_MODEL`,
   `VOXMANCER_DIARIZATION_EMBEDDING_MODEL`); **no se descargan automáticamente** y no
   se versionan en Git.
4. `pyannote.audio` se mantiene como alternativa documentada y no implementada por
   defecto: exige PyTorch y modelos con acceso condicional. Solo se adopta si la
   comparación medida demuestra una ventaja que justifique el coste.
5. Un adaptador **sintético determinista** (alternancia por silencios) existe solo
   para tests de contrato y CI. Nunca se expone como resultado de producto.
6. Salida: turnos `{start, end, speaker, confidence}` con etiquetas `S1..Sn`,
   `speaker_count`, backend/versión y advertencias. **No se almacenan embeddings,
   nombres ni identificadores biométricos.**
7. El hablante de cada segmento del ASR se deriva por **mayor solapamiento**; si no
   hay solapamiento, `speaker=null`. El texto y los timestamps del ASR no se
   modifican.
8. Los resultados son datos derivados sensibles: misma autenticación, retención,
   borrado y limpieza que los artefactos (ADR 0007).

## Consecuencias

### Positivas

- CPU-capable y sin GPU obligatoria; el entorno base no crece.
- El contrato es independiente del backend y testeable sin modelos.
- No se confunde hablante con identidad: la UI y la API dicen `S1..Sn`.
- Los modelos son responsabilidad del operador; nada se descarga en segundo plano.

### Negativas

- La diarización real no funciona sin instalar el extra y aportar modelos.
- La calidad de `sherpa-onnx` en conversación solapada puede ser inferior a
  `pyannote`; hay que medirla y publicar el caso peor.
- El post-proceso no sirve para etiquetar en directo; eso queda para una fase
  posterior con un protocolo propio.

### Neutras

- El audio no se copia: se reutiliza el fichero original del job.
- El coste de CPU es secuencial respecto del ASR, no compite por el semáforo de
  motor.

## Verificación

- Tests de contrato con el adaptador sintético: turnos, solapamiento, huecos,
  `speaker=null`, `speaker_count`.
- Test de que el texto/timestamps del ASR no cambian tras diarizar.
- Test de que sin extra/modelos el endpoint devuelve `diarization_unavailable` y no
  inventa hablantes.
- Evaluación con DER y matriz de confusión sobre un conjunto sintético y, si hay
  consentimiento, uno real; se reportan también los peores casos.
- Revisión de licencias de los modelos usados antes de redistribuir cualquier cosa.
