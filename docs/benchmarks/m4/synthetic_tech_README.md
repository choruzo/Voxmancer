# Conjunto técnico **sintético** en español (complemento etiquetado, M4.3 / Q-14)

**Fecha:** 2026-12-10
**Estado:** generado y verificado; audio fuera del repositorio.
**Relacionado:** `docs/m4_plan.md` (§6), `docs/benchmark_protocol.md` (§4.2, §5, §9,
§12), `docs/benchmarks/m4/dataset_README.md` (subconjunto FLEURS), Q-14,
`tools/datasets/build_synthetic_tech.py`.

> **Advertencia.** Esto es audio **sintético** generado con TTS a partir de un guion.
> **No es habla natural, no sustituye al conjunto técnico natural de Q-14 y no
> resuelve Q-14.** Sirve como complemento reproducible y claramente etiquetado
> (`synthetic: true`, `domain: "tech-synthetic"`). Sus resultados se reportan
> **separados** de FLEURS y del audio natural y nunca se presentan como la medición
> de calidad en español técnico real.

## 1. Motivación y alcance

Q-14 pide medir calidad en español técnico con habla natural y referencias revisadas
por una persona. Ese conjunto todavía no existe. Este artefacto cubre un hueco
distinto y más modesto: un conjunto **determinista y reproducible**, sin red ni datos
privados, que ejercita jerga IT, acrónimos, comandos, direcciones IP, versiones y
mezcla español/inglés para:

- probar el arnés de evaluación (`term_recall`, manifiestos, bootstrap por clip) sin
  depender de audio privado;
- disponer de una referencia **exacta por construcción** (el guion es la verdad);
- detectar regresiones gruesas de terminología mientras se construye el set natural.

Lo que **no** hace: medir prosodia, acentos, ruido, habla espontánea ni calidad
percibida. Un WER bajo aquí no implica buen rendimiento con personas reales.

## 2. Composición

- **36 guiones curados** (2–4 frases, 42–53 palabras) en `tools/datasets/`;
  `--count` por defecto **30**, mínimo 30, máximo 36.
- Semilla de selección por defecto **20261210**. La selección es determinista: se
  incluye un guion "ancla" por término técnico obligatorio (API, GPU, CPU, RAM, SQL,
  HTTP, `systemctl status`, `docker compose up`, `ffmpeg`, `10.0.0.12`, `2.4.1`,
  `deployment`) y el resto de huecos se reparten con `random.Random(seed)`. Los
  guiones seleccionados conservan el orden curado, así que los `clip_id` son
  estables para una semilla dada.
- Categorías del set de 30 clips generado:

| Categoría | Clips |
|---|---|
| `it-terminology` | 10 |
| `linux-commands` | 7 |
| `technology-names` | 4 |
| `network-ip-version` | 3 |
| `conversational` | 2 |
| `code-mixing` | 2 |
| `acronyms` | 2 |

- Cobertura deliberada: español conversacional, terminología IT, acrónimos (API, GPU,
  CPU, RAM, SQL, HTTP), nombres de tecnología (Kubernetes, Postgres, Redis,
  Prometheus, Grafana, Terraform), comandos Linux (`systemctl status`, `journalctl`,
  `docker compose up`, `docker compose stop`, `ffmpeg`, `ffprobe`, `git pull`, `grep`,
  `tail`, `ssh`), direcciones IP y versiones (`10.0.0.12`, `8080`, `2.4.1`, `2.5`) y
  mezcla español/inglés (`deployment`, `pipeline`, `rollback`, `cluster`,
  `feedback`, `logs`, `sprint`, `onboarding`, `dashboard`).

## 3. Herramientas y método

| Elemento | Valor |
|---|---|
| TTS | `espeak-ng` 1.52.0, voz `es`, `-s 150` wpm, `-p 45` |
| Conversión | `ffmpeg` 8.0.1 (`-ar 16000 -ac 1 -c:a pcm_s16le`) |
| Verificación | `ffprobe` 8.0.1 sobre cada WAV escrito |
| Formato | WAV PCM 16 bits, 16 kHz, mono, `pcm_s16le` |
| Duración | 15–45 s por clip, dentro de `max(2 s, 25 %)` de la estimación del guion |
| Referencia | el propio guion: `reference` normalizado, `reference_raw` literal |

Metodología del script:

1. valida los guiones (ids únicos, 2–4 frases, ≥ 42 palabras, cada término declarado
   presente de forma literal en la referencia normalizada);
2. selecciona `count` guiones de forma determinista (anclas + barajado con semilla);
3. sintetiza con `espeak-ng` a un WAV temporal y convierte con `ffmpeg`;
4. mide cada fichero con `ffprobe` (16 kHz, mono, `pcm_s16le`, duración dentro de
   rango y de la tolerancia) y calcula su SHA-256 sobre los bytes guardados;
5. escribe el manifiesto JSONL y el resumen.

No usa red, no descarga modelos y no contiene datos personales: todo el texto es
prosa técnica inventada.

## 4. Ficheros entregados

| Fichero | Contenido |
|---|---|
| `synthetic_tech_manifest.jsonl` | Una línea por clip (30). `clip_id` `tech-syn-0001`…`tech-syn-0030` |
| `synthetic_tech_summary.json` | Recuentos, duraciones, versión de herramientas, comando, glosario y limitaciones |

El audio **no** se versiona: se genera en
`/tmp/opencode/voxmancer-m4/tech-synthetic/clips/tech-syn-0001.wav` … `0030.wav` y el
manifiesto solo guarda hashes, duraciones y referencias.

Campos por línea del manifiesto: `clip_id`, `source` (`synthetic-espeak-ng`),
`source_config` (`es`), `source_split` (`synthetic`), `script_id`, `category`,
`license`, `audio_path`, `audio_sha256`, `audio_bytes`, `duration_s`,
`duration_bucket`, `sample_rate_hz` (16000), `channels` (1), `codec` (`pcm_s16le`),
`bits_per_sample`, `reference`, `reference_raw`, `gender` (`unknown`), `language`
(`Spanish`), `domain` (`tech-synthetic`), `synthetic` (`true`), `terms`, `review`,
`tts`.

- `reference` se obtiene con el mismo normalizador que el scorer
  (`tools/bench/scoring.py:normalize`: NFKC, minúsculas, sin puntuación, tildes y `ñ`
  conservadas). No se replica: se importa.
- `reference_raw` es el guion exacto, con puntuación y mayúsculas.
- `review.status = "script-reference"` y `review.reviewer = null`: la verdad es el
  guion del TTS; **no hay hablante ni segunda revisión**.
- `terms` es la lista de términos técnicos del clip; el resumen agrega el glosario
  (117 términos), utilizable para `term_recall` por subgrupo.
- `audio_path` es relativo al directorio de construcción (`clips/…`), no a este
  README. Al copiar el manifiesto aquí, las rutas siguen apuntando al directorio de
  construcción, igual que en `dataset_README.md`.

## 5. Reproducción

Requisitos del sistema: `espeak-ng`, `ffmpeg` y `ffprobe` (el script falla con un
mensaje claro si falta alguno). Sin red y sin dependencias Python nuevas.

```bash
.venv/bin/python tools/datasets/build_synthetic_tech.py \
  --out /tmp/opencode/voxmancer-m4/tech-synthetic \
  --manifest /tmp/opencode/voxmancer-m4/tech-synthetic/synthetic_tech_manifest.jsonl \
  --summary /tmp/opencode/voxmancer-m4/tech-synthetic/synthetic_tech_summary.json \
  --count 30 --seed 20261210
```

- `--dry-run` imprime la selección y las duraciones estimadas sin sintetizar nada y
  sin resolver las herramientas externas.
- `--count` debe ser ≥ 30 y ≤ 36 (tamaño del pool curado).
- `--seed` cambia qué guiones no ancla entran; el conjunto de anclas se mantiene.
- `--force` sobrescribe clips existentes; sin él, el script se niega a pisar audio.

Reconstruir con la misma semilla produce un **manifiesto byte a byte idéntico**
(incluido su SHA-256) porque el manifiesto no lleva marca de tiempo. Solo
`summary.generated_at` cambia en cada ejecución.

## 6. Verificación

```bash
sha256sum docs/benchmarks/m4/synthetic_tech_manifest.jsonl
# b27c188e28efeef7b7526b0cc9cda10a7737a1d1d86810334d3d2f85dd349cb6

.venv/bin/python -m pytest -q -p no:warnings tests/unit/test_synthetic_tech.py
# 32 passed (incluye un test de integración que genera los 30 clips de verdad)
```

Resultado de la ejecución registrada (semilla 20261210, 30 clips):

| Métrica | Valor |
|---|---|
| Clips | 30 |
| Duración mínima / mediana / máxima | 16,63 s / 18,51 s / 22,87 s |
| Duración total | 569,14 s (9 min 29 s) |
| Bytes de audio | 18 214 874 (≈ 17,4 MiB) |
| Hashes únicos | 30 |
| Términos del glosario | 117 |

Cada clip se comprueba con `ffprobe` (`sample_rate=16000`, `channels=1`,
`codec=pcm_s16le`), la duración frente a la estimación del guion y el SHA-256 frente
a los bytes escritos. El manifiesto es aceptado por `tools/bench/m4.py`
(`load_manifest`: `clip_id`, `audio_path`, `audio_sha256`, `duration_s`,
`reference`).

## 7. Limitaciones

- **Sintético.** Prosodia, ritmo y entonación robóticos; no representa habla natural.
- **Una sola voz** con tasa y tono fijos: sin género, acento ni variación regional.
- **Sin ruido, sin reverberación, sin solapamientos ni disfluencias.**
- **Sin revisión humana.** El guion es la verdad; no hay hablante ni segunda persona.
- **No es el set de Q-14** ni lo resuelve; es un complemento etiquetado.
- **Pronunciación TTS.** Los acrónimos, comandos y términos ingleses se pronuncian
  como los lee el motor, no como los diría una persona; el WER mide además la
  distancia entre esa salida y el guion, no la calidad del ASR en habla real.
- **Duraciones agrupadas** en 16–23 s: no cubre el rango largo (30–60 s) del set
  natural.
- **Sin audio en Git:** sin reconstruir el conjunto no se pueden auditar los WAV; solo
  hashes y referencias quedan versionados.

## 8. Uso previsto en M4

- Etiquetar siempre los resultados como `synthetic` y reportarlos **aparte** de
  FLEURS y del futuro set natural (`M4-E05`, `docs/m4_plan.md` §6.1).
- Nunca cerrar Q-14 ni `M4-AC06` con este conjunto: el criterio exige referencia
  humana revisada y audio natural.
- Usarlo para validar el arnés (`term_recall`, manifiestos, bootstrap por clip) y
  como control de regresión de terminología, con `audio_sha256` como ancla.
