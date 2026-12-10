# Subconjunto FLEURS `es_419` para M4-A (D-01)

**Fecha:** 2026-12-10
**Estado:** generado y verificado; audio fuera del repositorio.
**Relacionado:** `docs/experimental_debt.md` (D-01), `docs/m4_plan.md` (§6),
`docs/benchmark_protocol.md` (§4.1, §5, §9).

Este directorio contiene **solo** el manifiesto y el resumen del subconjunto de
evaluación. Los WAV no se versionan: el manifiesto guarda hashes, duraciones y
referencias, que es lo que el protocolo exige para reproducir y auditar las
mediciones sin publicar audio.

## 1. Fuente y licencia

| Campo | Valor |
|---|---|
| Dataset | `google/fleurs` (Hugging Face) |
| Configuración | `es_419` (español de América Latina) |
| Split | `test` |
| Filas del split | 908 (todas en español) |
| Licencia | **CC-BY-4.0** (atribución obligatoria a FLEURS/Google) |
| Parquet local | `es_test.parquet`, 703 040 007 bytes |
| SHA-256 del parquet | `f1e8b7f6eecb91d16b79d91bc1838d8b0e5ebc0b37b317e2b58eb8694c64d3c0` |

FLEURS se distribuye como lectura de frases (no habla espontánea). El audio del
parquet viene en WAV **float32, 16 kHz, mono** (`pcm_f32le`); los clips se escriben
byte a byte, sin recodificar.

## 2. Selección

- **40 clips**, semilla **20261210**, comando reproducible en §5.
- Algoritmo (`tools/datasets/build_fleurs_eval.py`):
  1. orden estable por `(source_id, source_row)`;
  2. cubos de duración: `short` ≤ 8 s, `medium` 8–15 s, `long` > 15 s;
  3. cuotas equilibradas por cubo y, dentro de cada cubo, por género;
  4. barajado con `random.Random(seed)` dentro de cada estrato `(cubo, género)`;
  5. ids `fleurs-es-0001`…`fleurs-es-0040` asignados por `(cubo, source_id,
     source_row)`.
- Estratos disjuntos: no hay clips repetidos. Misma semilla ⇒ mismo manifiesto
  byte a byte; otra semilla ⇒ otra muestra.

Distribución obtenida:

| Dimensión | Recuento |
|---|---|
| Total | 40 |
| `short` (≤ 8 s) | 14 |
| `medium` (8–15 s) | 13 |
| `long` (> 15 s) | 13 |
| Hombre | 21 |
| Mujer | 19 |
| Duración mínima / mediana / máxima | 5,58 s / 11,40 s / 26,64 s |
| Duración total | 474,84 s (7 min 54,84 s) |
| Bytes de audio | 30 392 080 (≈ 29 MB) |

## 3. Ficheros

| Fichero | Contenido |
|---|---|
| `dataset_manifest.jsonl` | Una línea por clip (40). SHA-256 `a150a7721cba13f469f8df34bd20840ad110862644bdda4285d1c4b4c09cec10` |
| `dataset_summary.json` | Recuentos, duraciones, género, licencia, semilla, SHA-256 del parquet y comando exacto |

Campos obligatorios por línea del manifiesto: `clip_id`, `source`,
`source_config`, `source_split`, `source_row`, `source_id`, `license`,
`audio_path`, `audio_sha256`, `duration_s`, `sample_rate_hz`, `channels`,
`reference`, `reference_raw`, `gender`, `language`, `domain`, `synthetic`,
`review`. Se añaden `source_sentence_id`, `audio_bytes`, `duration_bucket`,
`codec`, `bits_per_sample` y `reference_source`.

- `reference` = transcripción de FLEURS normalizada con el normalizador del
  scorer (NFKC, minúsculas, sin puntuación, tildes y `ñ` conservadas).
- `reference_raw` = transcripción original con puntuación y mayúsculas.
- `review.status = "source-reference"` y `review.reviewer = null`: **son
  referencias de la fuente, no han sido re-revisadas a mano.**
- `audio_path` es una ruta relativa al directorio donde se construyó el
  subconjunto (`clips/…`), no al directorio de este README. Al copiar el
  manifiesto aquí, las rutas siguen apuntando al directorio de construcción.

## 4. Verificación

Cada clip se comprueba dos veces antes de entrar en el manifiesto:

1. cabecera RIFF/WAVE: 16 kHz, mono, PCM 16-bit o float 32-bit, con `data`
   coherente con `num_samples`; si no, el script falla (no recodifica);
2. `ffprobe` sobre el fichero escrito: `sample_rate=16000`, `channels=1`,
   duración igual a la de la cabecera (±0,05 s) y `codec=pcm_f32le`;
3. SHA-256 calculado sobre los bytes exactos guardados.

Para auditar el commit:

```bash
sha256sum docs/benchmarks/m4/dataset_manifest.jsonl
# a150a7721cba13f469f8df34bd20840ad110862644bdda4285d1c4b4c09cec10
```

## 5. Reproducción

Requisitos: `pyarrow` en el entorno de herramientas (**no** es dependencia del
proyecto), `ffprobe` en `PATH` y el parquet de FLEURS local. Sin red.

```bash
python tools/datasets/build_fleurs_eval.py \
  --parquet /tmp/opencode/voxmancer-m1/es_test.parquet \
  --out /tmp/opencode/voxmancer-m4/dataset \
  --manifest /tmp/opencode/voxmancer-m4/dataset/dataset_manifest.jsonl \
  --summary /tmp/opencode/voxmancer-m4/dataset/dataset_summary.json \
  --count 40 --seed 20261210
```

`--dry-run` imprime la selección y el resumen sin escribir audio. El script
rechaza `--count` menor que 30, sobrescribir clips existentes sin `--force`, y
cualquier WAV que no sea 16 kHz mono.

Resultado esperado: `dataset_manifest.jsonl` idéntico byte a byte (incluido su
SHA-256). `dataset_summary.json` reproduce los mismos recuentos y hashes, pero su
campo `generated_at` cambia en cada ejecución.

## 6. Limitaciones

- **Lectura, no espontáneo.** FLEURS son frases leídas; no mide habla
  conversacional, ruido ni solapamientos.
- **Español `es_419`.** Acentos latinoamericanos; no representa por sí solo el
  castellano peninsular ni variantes concreto por región.
- **Sin dominio técnico.** No resuelve Q-14/D-02: no hay jerga IT, acrónimos ni
  nombres de producto. El set técnico es un artefacto separado.
- **Referencias no re-revisadas.** Son transcripciones de FLEURS normalizadas;
  si se detecta un error de la fuente, debe registrarse en el manifiesto como
  revisión manual, no corregirse en silencio.
- **Audio no versionado.** El repositorio solo guarda hashes y referencias; sin
  el parquet original no se pueden reconstruir los WAV.
- **Tamaño.** 40 clips bastan para IC bootstrap por clip (D-01), no para
  conclusiones por subgrupo de acento.
