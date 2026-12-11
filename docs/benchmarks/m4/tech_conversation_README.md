# Real Spanish technical conversation set (Q-14 companion)

- **Estado:** preparado; referencias **borrador de ASR**, pendientes de validación humana.
- **No es oro.** No se usa para afirmaciones de calidad hasta que el propietario lo revise.
- **Fuente:** Bricolabs Podcast #07, «Especial tecnología LoRa y LoRaWAN con Alex TC»
  (2019-08-04).
- **Licencia:** [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
- **Atribución:** hosts @caligari_pub, @SantiRey_TICs y @pepdiz; invitado Alex TC;
  producción de Jorge Lama (@raivenra). Extractos editados por duración.
- **Página:** <https://archive.org/details/BricolabsPodcast>
- **Audio:** <https://archive.org/download/BricolabsPodcast/07%20-%20Especial%20tecnolog%C3%ADa%20LoRa%20y%20LoRaWAN%20con%20Alex.mp3>
- **SHA-256 del episodio:** `a765fe0b872cc5e05d3f2b51031e41624906f3a22f3e8d9164cb8deb46d2232e`

## Qué contiene

30 extractos de 12 s (360 s en total), muestreados cada 48 s entre los minutos 1
y 25 del episodio. Son conversación real en español sobre LoRa, LoRaWAN, redes,
sensores, gateways y microcontroladores. El manifiesto está en
[`tech_conversation_manifest.jsonl`](tech_conversation_manifest.jsonl) y el
resumen en [`tech_conversation_summary.json`](tech_conversation_summary.json).

Cada fila incluye: URL y SHA-256 de la fuente, episodio, licencia, atribución,
minuto de corte, duración, SHA-256 del WAV, términos técnicos detectados y la
referencia.

## Por qué las referencias no son válidas todavía

No existe una transcripción humana publicada del episodio. Las referencias se
generaron con **Nano Q8_0** y llevan
`reference_status = "pending_human_validation_model_draft"`. Un ASR que se evalúa
con sus propias transcripciones se favorece a sí mismo; por eso:

- no se calcula WER/CER sobre este conjunto en M4-A;
- no se compara con el conjunto sintético ni con Common Voice;
- no se declara que el modelo «entiende conversación»;
- el conjunto solo pasa a `human_validated` tras la revisión del propietario.

## Cómo revisarlo

```bash
.venv/bin/python tools/datasets/review_natural_tech.py html \
  --manifest docs/benchmarks/m4/tech_conversation_manifest.jsonl \
  --audio-root /tmp/opencode/voxmancer-m4/tech-conversation \
  --out /tmp/opencode/voxmancer-review-conv
```

Abrir `review.html`, escuchar, aprobar/corregir/rechazar y descargar
`decisions.json`. Después:

```bash
.venv/bin/python tools/datasets/review_natural_tech.py apply \
  --manifest docs/benchmarks/m4/tech_conversation_manifest.jsonl \
  --decisions ~/Downloads/decisions.json \
  --out docs/benchmarks/m4/tech_conversation_manifest.validated.jsonl
```

`--allow-partial` permite escribir un manifiesto con clips rechazados o sin
decidir; sin él, la herramienta falla para que no se confunda «sin revisar» con
«validado».

## Cómo se generó

```bash
.venv/bin/python tools/datasets/build_tech_conversation.py \
  --work-dir /tmp/opencode/voxmancer-m4/tech-conversation \
  --manifest docs/benchmarks/m4/tech_conversation_manifest.jsonl \
  --summary docs/benchmarks/m4/tech_conversation_summary.json \
  --binary /ruta/crispasr --model /ruta/nano-q8_0.gguf \
  --start-s 60 --end-s 1500 --stride-s 48 --clip-s 12 --max-clips 30
```

El audio queda fuera del repositorio (32 MB el episodio, 12 MB los WAV). Solo se
versionan el manifiesto y los hashes. La licencia permite compartir con
atribución y share-alike; aun así no se redistribuye el audio en Git.

## Límites

- Es un podcast, no una reunión de trabajo: hay música de fondo, risas y turnos
  solapados.
- Los extractos son de 12 s; no cubren diálogos largos ni vocabulario de todos
  los dominios.
- Es un solo episodio, una sola grabación y unos pocos hablantes.
- La licencia CC BY-SA 4.0 exige atribución y compartir igual; revisar antes de
  publicar derivados.
- **Q-14 sigue abierto:** este conjunto complementa, no sustituye, la validación
  humana del corpus natural de Common Voice.
