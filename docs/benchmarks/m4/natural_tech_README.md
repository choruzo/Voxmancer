# Conjunto técnico **natural** en español (M4.3 / Q-14, M4-E05)

**Fecha:** 2026-12-11
**Estado:** **parcial** — 60 clips reales, 384,02 s, referencias humanas pendientes de validación por el propietario.
**Relacionado:** `docs/m4_plan.md` (§6), `docs/benchmark_protocol.md` (§4.2, §5, §9),
`docs/experimental_debt.md` (D-02), `docs/benchmarks/m4/synthetic_tech_README.md`,
`docs/benchmarks/m4/dataset_README.md`, `tools/datasets/build_natural_tech.py`.

> **Aviso.** Esto es audio **natural** (voces humanas reales), pero es **lectura de
> frases cortas**, no conversación espontánea ni una charla técnica. No es oro: cada
> clip lleva `reference_status = "pending_human_validation"`. **No cierra Q-14,
> D-02 ni M4-AC06**: faltan las referencias revisadas por una segunda persona y la
> cobertura de 20–60 s con jerga IT real.

## 1. Qué se ha construido (y qué no)

| Hecho | Valor |
|---|---|
| Clips | **60** (ids `tech-nat-0001` … `tech-nat-0060`) |
| Duración total | **384,024 s** (6 min 24 s) |
| Duración mínima / mediana / máxima | 4,128 s / 6,204 s / 14,256 s |
| Audio | WAV PCM 16 bits, **16 kHz, mono** (`pcm_s16le`), 12 293 448 bytes (≈ 11,7 MiB) |
| Hablantes | 60 grabaciones distintas (una por clip) |
| Glosario | **61 términos** técnicos, 1–3 por clip (mediana 1; 17 clips con ≥ 2; 9 con ≥ 3) |
| Categorías | 12 (`software-engineering` 20, `data-ai` 8, `hardware` 7, `networking` 6, `web` 5, `security` 3, `operating-systems` 3, `electronics` 2, `storage` 2, `technology` 2, `gaming` 1, `robotics` 1) |
| Licencia | **CC0-1.0** (Mozilla Common Voice) |
| Referencias | frases **escritas por personas** (Common Voice), validadas por la comunidad; **sin** re-revisión de Voxmancer |

El audio **no** está en Git: se construyó en
`/tmp/opencode/voxmancer-m4/natural-tech/clips/` (tmpfs, 12,3 MB). El repositorio
solo guarda manifiesto, hashes, referencias y metadatos.

## 2. Fuente y licencia exactas

| Campo | Valor |
|---|---|
| Corpus | Mozilla **Common Voice 17.0**, idioma `es`, split `test` |
| Espejo usado | [`fsicoli/common_voice_17_0`](https://huggingface.co/datasets/fsicoli/common_voice_17_0) (Hugging Face), revisión `8262c16bf297c87a9cd88c51997c4758ed7a8ba2` |
| URL del archivo | `https://huggingface.co/datasets/fsicoli/common_voice_17_0/resolve/8262c16bf297c87a9cd88c51997c4758ed7a8ba2/audio/es/test/es_test_0.tar` |
| SHA-256 del archivo | `16b33afe9c947ef4f1b0f55bcbc899e9024114484c7012cd1e0095df61788416` |
| Tamaño | 749 712 896 bytes (752 580 480 B < 1 GB) |
| Miembros del tar | 15 857 clips `es_test_0/common_voice_es_*.mp3` |
| Licencia registrada | `CC0-1.0` |
| URL de la licencia | <https://creativecommons.org/publicdomain/zero/1.0/> |
| Dónde se declara | `license: cc0-1.0` en la tarjeta del espejo: <https://huggingface.co/datasets/fsicoli/common_voice_17_0/raw/main/README.md> |
| Página oficial | <https://commonvoice.mozilla.org/en/datasets> |

**Cadena de evidencia y riesgo residual.** Mozilla publica los corpus de Common
Voice bajo CC0; la descarga oficial está condicionada a aceptar términos con una
cuenta, por lo que se usó un **espejo público** cuya tarjeta declara
`license: cc0-1.0`. No se ha podido comparar byte a byte con la descarga oficial:
la procedencia queda anclada por la revisión de Hugging Face y el SHA-256 del tar.
CC0 no exige atribución, pero se registra igualmente.

Cada fila del manifiesto guarda además `source_url` + `source_member`
(`es_test_0/common_voice_es_XXXXXXXX.mp3`), que localizan el clip exacto dentro
del archivo pinneado.

## 3. Composición y dominio

| Categoría (`category`) | Clips | Términos de ejemplo |
|---|---|---|
| `software-engineering` | 20 | software, código fuente, subrutinas, recursividad, interfaz, versión, Java |
| `data-ai` | 8 | base(s) de datos, datos, algoritmo, computación |
| `hardware` | 7 | chip, memoria, semiconductor, computadora, teclado, pantalla |
| `networking` | 6 | servidor(es), cliente, protocolo, correo electrónico, navegadores |
| `web` | 5 | página web, sitio web, blog, wiki, Jekyll |
| `security` | 3 | privacidad, cifrado, seguridad |
| `operating-systems` | 3 | sistema operativo, Slackware, Windows, `tar` |
| `electronics` | 2 | antena, sensores, fibra óptica |
| `storage` | 2 | fichero, almacenamiento, archivos |
| `technology` | 2 | digital, digitales |
| `gaming` | 1 | videojuegos |
| `robotics` | 1 | robot |

`domain_tags` es multivaluado; `category` es la categoría primaria que usa
`tools/bench/term_recall.py` para agrupar. El glosario completo (61 términos) está
en `natural_tech_summary.json:glossary`.

## 4. Selección (cómo se pasó de 15 857 a 60)

1. Filtro de calidad de la fuente: `up_votes >= 2` y `down_votes == 0` en
   `transcript/es/test.tsv` (la comunidad de Common Voice verifica que el audio
   dice la frase).
2. El clip tiene una duración publicada en `transcript/es/clip_durations.tsv`.
3. La frase contiene al menos un término del glosario técnico.
4. **Curación manual leyendo la frase**: se descartaron las coincidencias
   polisémicas aunque el término estuviera en el glosario — `red` de pesca,
   `batería` de artillería, `nube` de vapor, `foro` romano, `dominio` señorial,
   `virus` biológico, `cableado` de un conector, `programa` de televisión,
   `versión` musical, `memoria` histórica, `puerto` de montaña, `módulo` de FP.
5. La lista congelada con frase, `sentence_id`, votos, acento, género, duración y
   términos vive en `CURATION` dentro de `tools/datasets/build_natural_tech.py`.

El resultado no es una muestra aleatoria ni representativa de Common Voice: es una
selección sesgada a favor de clips con vocabulario técnico. No sirve para estimar
el WER global de Common Voice.

## 5. Referencias y verdad

- `reference_raw` es la frase exacta escrita por un voluntario de Common Voice.
- `reference` es esa frase normalizada con el mismo normalizador que el scorer
  (`tools/bench/scoring.py:normalize`: NFKC, minúsculas, sin puntuación, tildes y
  `ñ` conservadas). Se importa; no se replica.
- **No hay transcripciones ASR en este conjunto.** Ningún texto proviene de un
  modelo.
- Cada `terms` es una lista curada y el constructor falla si un término declarado
  no aparece literalmente en la referencia normalizada (misma semántica que
  `term_recall.clip_recall`).
- `review.source_validation` registra `up_votes`, `down_votes` y
  `validated_by = "Common Voice community listeners"`.
- `reference_status = "pending_human_validation"` en los 60 clips y
  `review.reviewer = null`. **El propietario debe escuchar y validar cada clip
  antes de tratar el conjunto como oro.** Hasta entonces, cualquier WER o
  `term_recall` calculado aquí es provisional.

## 6. Construcción reproducible

Requisitos: `ffmpeg` y `ffprobe` (probado con 8.0.1-3ubuntu2), Python del `.venv`.
Sin dependencias Python nuevas.

```bash
.venv/bin/python tools/datasets/build_natural_tech.py \
  --out /tmp/opencode/voxmancer-m4/natural-tech \
  --manifest docs/benchmarks/m4/natural_tech_manifest.jsonl \
  --summary docs/benchmarks/m4/natural_tech_summary.json \
  --archive /tmp/opencode/voxmancer-m4/natural-tech/work/es_test_0.tar
```

- Sin `--archive`, descarga el tar pinneado y **falla** si el SHA-256 o el tamaño
  no coinciden.
- `--dry-run` imprime la curación sin red, sin ffmpeg y sin escribir nada.
- `--force` sobrescribe los WAV existentes; sin él el script se niega a pisarlos.
- El constructor falla con un error explícito si: la licencia no está en la
  allow-list (`CC0`, `CC-BY-*`, dominio público; **nunca** NC/ND/SA), la URL de la
  licencia no coincide con la escritura, hay ids duplicados, un término no está en
  la referencia, un clip tiene votos negativos o < 2 positivos, el miembro no
  existe en el tar, el audio no es 16 kHz mono `pcm_s16le`, o la duración medida se
  desvía de la de origen más de `max(0,5 s, 5 %)`.

Formato: MP3 de origen → `ffmpeg -ar 16000 -ac 1 -c:a pcm_s16le`; comprobación con
`ffprobe` (frecuencia, canales, códec, duración) y SHA-256 sobre los bytes escritos.

El manifiesto no lleva marca de tiempo: reconstruirlo desde el mismo tar produce
un fichero **byte a byte idéntico**. Solo cambia `generated_at` en el resumen.

## 7. Verificación

```bash
.venv/bin/python -m pytest tests/unit/test_natural_tech.py -q
# 39 passed

.venv/bin/ruff check tools/datasets/build_natural_tech.py tests/unit/test_natural_tech.py
.venv/bin/ruff format --check tools/datasets/build_natural_tech.py tests/unit/test_natural_tech.py
# All checks passed / 2 files already formatted

sha256sum docs/benchmarks/m4/natural_tech_manifest.jsonl
# a985a29e32875d03bc7367218c14fda5f7370322fb34127aa3a7876989b9f052
```

Comprobaciones ejecutadas sobre el audio real (no solo sobre el manifiesto):

- los 60 WAV existen y su SHA-256 coincide con el manifiesto (0 discrepancias);
- `ffprobe` devuelve `pcm_s16le,16000,1` en los 60;
- los 60 hashes son distintos;
- `term_recall.clip_recall(terms, reference)` devuelve recall 1,0 en los 60
  (por construcción, el término está en la referencia; no mide al motor);
- `tools/bench/m4.py:load_manifest` acepta el JSONL (60 filas).

## 8. Limitaciones (explícitas)

1. **Es lectura, no habla espontánea.** Frases leídas por voluntarios; sin
   disfluencias, solapamientos, ruido ambiental ni entonación conversacional.
2. **Duración corta.** 56 clips ≤ 8 s y 4 entre 8 y 15 s (máximo 14,256 s). No
   cubre el objetivo de 20–60 s de Q-14 y no sirve para chunking ni long-form.
3. **Densidad técnica baja.** La mayoría de frases son prosa general que menciona
   un término; 43 clips tienen un solo término del glosario. No es discurso de
   sysadmin ni de desarrollo real.
4. **Sin comandos, IPs, versiones ni acrónimos modernos.** En el split `test`
   completo (15 857 frases) solo aparecen `Linux` (2 frases) y `Windows` (3);
   `RAM` no aparece como acrónimo —la única aparición de `ram` es el nombre propio
   *Ram*— y `API`, `GPU`, `CPU`, `SQL`, `HTTP`, `IP` o `TCP` no aparecen. Las dos
   frases con `Linux` tienen 1 voto negativo y quedaron fuera por el filtro de
   calidad.
5. **Metadatos de hablante incompletos.** Género desconocido en 55/60 y acento
   desconocido en 54/60; no hay análisis por subgrupo de acento.
6. **Referencias sin segunda revisión.** Frases humanas y audio validado por la
   comunidad, pero ningún revisor de Voxmancer las ha escuchado. `pending`.
7. **Espejo no oficial.** Ver §2: se ancla por revisión y SHA-256, no por la
   descarga oficial.
8. **Audio fuera de Git.** Sin el tar pinneado no se puede auditar el audio; solo
   se versionan hashes, referencias y metadatos.

## 9. Por qué no hay un conjunto de charlas/podcasts (evidencia del bloqueo)

Se buscaron fuentes con **habla técnica espontánea, transcripción humana y licencia
CC0/CC-BY**. Resultado de la prospección (comprobado en las fichas de cada fuente):

| Fuente | Licencia verificada | Motivo de descarte |
|---|---|---|
| KDE Express (`archive.org/details/62-kde-express`) | CC BY-SA 4.0 | SA fuera de la allow-list |
| Bricolabs Podcast (`archive.org/details/BricolabsPodcast`) | CC BY-SA 4.0 | Se usa **solo** en el conjunto de conversación separado, con atribución y sin redistribuir audio; ver `tech_conversation_README.md` |
| Taller ISOC LAC (`archive.org/details/isoc-latam-rd`) | CC BY-SA 4.0 | SA fuera de la allow-list |
| El DJ Informático, cap. Linux (`archive.org`, ítem `012LinuxParaNovatos…`) | CC BY-NC-ND 3.0 | NC y ND fuera de la allow-list |
| Libre Base Radio S01E02 y S01E04 (`archive.org/details/librebaseradios01e02`) | **CC BY 4.0** | Licencia válida, pero el ítem no publica transcripción; la referencia tendría que ser ASR (`pending`), así que no se usa como verdad |
| Autodefensa Informática 07 (`archive.org/details/AutodefensaInformatica07`) | Public Domain Mark 1.0 | Marca de dominio público aplicada por el subidor a un programa de radio de 2015 sin transcripción; procedencia demasiado débil |
| The Big Branch Theory (podcast de desarrollo, CC BY 4.0 según su ficha en Apple Podcasts) | no verificable | El dominio del podcast no resolvía al preparar el corpus y una entrega antigua en `archive.org` figura como CC BY-NC-SA 4.0; no se pudo confirmar la licencia en la fuente |
| VoxPopuli `es` | CC0 | El parquet de `test` pesa 994 MB (casi 1 GB) y el dominio es debate parlamentario, no IT; no se descargó |
| Common Voice `es` | CC0 | **Elegida**: frases humanas, audio validado, 750 MB y clips cortos |

No se encontró ninguna fuente pública con las tres condiciones a la vez (habla
técnica espontánea + transcripción humana + licencia permitida). Ese es el bloqueo
real de Q-14, no la falta de audio en español.

En la revisión final se preparó un conjunto separado de **conversación técnica
real** con Bricolabs Podcast #07 (LoRa/LoRaWAN, CC BY-SA 4.0): 30 extractos de 12 s,
audio fuera de Git y referencias **borrador de ASR**. No es oro y no se usa para WER
hasta que el propietario lo valide. Ver
[`tech_conversation_README.md`](tech_conversation_README.md).

## 10. Uso previsto y qué falta para cerrar Q-14

- Etiquetar siempre los resultados como `subset = natural` y reportarlos **aparte**
  de FLEURS (`dataset_README.md`) y del conjunto sintético
  (`synthetic_tech_README.md`).
- Se puede ejecutar ya con el runner y el scorer existentes:

  ```bash
  .venv/bin/python tools/bench/m4.py \
    --manifest docs/benchmarks/m4/natural_tech_manifest.jsonl \
    --audio-root /tmp/opencode/voxmancer-m4/natural-tech \
    --experiment-id M4-E05 --system S1 \
    --binary <crispasr> --model <nano-q8_0.gguf> --threads 4  # ver docs/benchmark_protocol.md

  .venv/bin/python tools/bench/term_recall.py \
    --manifest docs/benchmarks/m4/natural_tech_manifest.jsonl \
    --results benchmarks/m4/M4-E05/<run_id>/results.jsonl
  ```

- **No cerrar Q-14/D-02/M4-AC06 con este conjunto.** Para ello falta:
  1. validación humana de las 60 referencias con
     `tools/datasets/review_natural_tech.py` (y corregir el diff si aparece);
  2. validar las referencias del conjunto de conversación técnica real (30 extractos
     de 12 s) y, si se necesita, ampliar a diálogos de 20–60 s;
  3. cobertura de comandos, acrónimos, IPs y versiones, ausente en Common Voice.

## 11. Ficheros entregados

| Fichero | Contenido |
|---|---|
| `docs/benchmarks/m4/natural_tech_manifest.jsonl` | 60 líneas, una por clip; SHA-256 `a985a29e…b9f052` |
| `docs/benchmarks/m4/natural_tech_summary.json` | recuentos, duraciones, glosario, licencia, archivo pinneado, limitaciones |
| `tools/datasets/build_natural_tech.py` | constructor con la curación explícita y validación de licencia |
| `tests/unit/test_natural_tech.py` | 39 tests offline (licencia, esquema, hashes, tar sintético, rebuild determinista) |

`audio_path` es relativo al directorio de construcción (`clips/…`), no a este
README, igual que en `dataset_README.md`: el runner necesita `--audio-root`.
