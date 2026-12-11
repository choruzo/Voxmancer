#!/usr/bin/env python3
"""Build the **natural** Spanish technical audio set for M4.3 / Q-14 (M4-E05).

What this is
------------
Q-14 asks for natural Spanish speech with IT vocabulary and human-written
references (``docs/m4_plan.md`` §6, ``docs/benchmark_protocol.md`` §4.2).
No public corpus of spontaneous Spanish IT discourse with human transcripts and
a redistributable licence was found (see ``docs/benchmarks/m4/natural_tech_README.md``).
This tool builds the largest honest subset it could verify instead: 60 real
recordings of Spanish speakers reading sentences that contain computing terms,
taken from **Mozilla Common Voice 17.0, ``es``, ``test`` split**.

Why Common Voice
----------------
- Licence **CC0-1.0**: no attribution obligation, reuse allowed (the dataset card
  and Mozilla's own licence statement are recorded in the manifest).
- The sentence that the speaker read is **human-written** by a volunteer, so the
  reference is not an ASR output and is not invented here.
- Each clip in the ``test`` split passed Common Voice community review
  (``up_votes >= 2`` and ``down_votes == 0`` in the published metadata): human
  listeners checked that the audio matches the sentence.
- 16 kHz mono PCM WAV is produced for parity with the FLEURS subset.

What it is not
--------------
- It is **read speech**, not spontaneous conversation or a lecture.
- Clips are **4-14 s**, not the 20-60 s Q-14 target: Common Voice clips are short.
- Most sentences are general prose that *mentions* a computing term; they are not
  sysadmin or developer discourse.
- References have **not** been re-listened to by a Voxmancer reviewer, so every
  clip is ``reference_status = "pending_human_validation"``. Do not treat this set
  as gold before the owner validates it.

Method
------
1. ``CURATION`` below is an explicit, reviewable list of clips: source archive
   member, the exact sentence, its ``sentence_id``, vote counts, speaker accent
   and gender metadata, the source duration, and the curated technical terms.
   Selection was made by reading the sentence; polysemous term hits (``red`` of a
   fishing net, ``batería`` of artillery, ``nube`` of vapour, ``foro`` Roman, a TV
   ``programa``) were rejected by hand rather than accepted by keyword match.
2. Every term declared for a clip must literally occur in the sentence, using the
   same normalizer as the WER scorer (``tools/bench/scoring.py``); otherwise the
   build fails.
3. The pinned archive is downloaded once (or passed with ``--archive``), its
   SHA-256 must match the pinned digest, and only the declared members are
   extracted.
4. Each member is transcoded with ``ffmpeg`` to 16 kHz mono ``pcm_s16le`` WAV,
   checked with ``ffprobe`` (rate, channels, codec, duration) and hashed.
5. A JSONL manifest (one row per clip) and a summary JSON are written unter the
   given paths. Audio stays outside the repository.

Usage::

    .venv/bin/python tools/datasets/build_natural_tech.py \\
      --out /tmp/opencode/voxmancer-m4/natural-tech \\
      --manifest docs/benchmarks/m4/natural_tech_manifest.jsonl \\
      --summary docs/benchmarks/m4/natural_tech_summary.json

``--archive`` skips the download; ``--dry-run`` prints the curation without
touching the network, ffmpeg or ffprobe.

The unit tests (``tests/unit/test_natural_tech.py``) run this module with a
synthetic tar and stubbed tools, so they need no network and no real audio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tarfile
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
for _extra in (REPO_ROOT / "src", REPO_ROOT / "tools" / "bench"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from scoring import normalize  # noqa: E402

from voxmancer.audio.probe import probe  # noqa: E402
from voxmancer.models import VoxmancerError  # noqa: E402

# --------------------------------------------------------------------------- #
# Source, licence and format
# --------------------------------------------------------------------------- #

SUBSET = "natural"
SOURCE = "mozilla-common-voice"
DATASET = "fsicoli/common_voice_17_0"
DATASET_REVISION = "8262c16bf297c87a9cd88c51997c4758ed7a8ba2"
DATASET_PAGE = "https://huggingface.co/datasets/fsicoli/common_voice_17_0"
OFFICIAL_PAGE = "https://commonvoice.mozilla.org/datasets"
ARCHIVE_URL = (
    "https://huggingface.co/datasets/fsicoli/common_voice_17_0/resolve/"
    f"{DATASET_REVISION}/audio/es/test/es_test_0.tar"
)
ARCHIVE_SHA256 = "16b33afe9c947ef4f1b0f55bcbc899e9024114484c7012cd1e0095df61788416"
ARCHIVE_BYTES = 749_712_896
LICENSE = "CC0-1.0"
LICENSE_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
LICENSE_STATEMENT_URL = DATASET_PAGE
AUTHOR = "Mozilla Common Voice volunteers (anonymous)"

LANGUAGE = "Spanish"
REFERENCE_STATUS = "pending_human_validation"
SYNTHETIC = False
SAMPLE_RATE_HZ = 16_000
CHANNELS = 1
CODEC = "pcm_s16le"
BITS_PER_SAMPLE = 16
MIN_CLIP_S = 1.0
MAX_CLIP_S = 30.0
DURATION_TOLERANCE_S = 0.5
MIN_UP_VOTES = 2
MIN_COUNT = 30
MAX_COUNT = 60
MIN_GLOSSARY = 50
MAX_GLOSSARY = 100
SHORT_MAX_S = 8.0
MEDIUM_MAX_S = 15.0
DEFAULT_SEED = 20261210

#: Licences this corpus accepts. Keys are the exact strings recorded per clip;
#: values are the canonical licence deeds. CC-BY-NC, CC-BY-ND, CC-BY-SA and
#: "all rights reserved" are intentionally absent: they are not usable here.
ALLOWED_LICENSES: dict[str, str] = {
    "CC0-1.0": "https://creativecommons.org/publicdomain/zero/1.0/",
    "CC-BY-1.0": "https://creativecommons.org/licenses/by/1.0/",
    "CC-BY-2.0": "https://creativecommons.org/licenses/by/2.0/",
    "CC-BY-2.5": "https://creativecommons.org/licenses/by/2.5/",
    "CC-BY-3.0": "https://creativecommons.org/licenses/by/3.0/",
    "CC-BY-4.0": "https://creativecommons.org/licenses/by/4.0/",
    "PUBLIC-DOMAIN-MARK-1.0": "https://creativecommons.org/publicdomain/mark/1.0/",
}

_CLIP_ID = re.compile(r"^tech-nat-\d{4}$")
_FFMPEG_VERSION = re.compile(r"^ffmpeg version (\S+)")
_FFPROBE_VERSION = re.compile(r"^ffprobe version (\S+)")


class NaturalTechError(RuntimeError):
    """Raised when the natural technical set cannot be built as specified."""


@dataclass(frozen=True)
class Clip:
    """One curated Common Voice clip and its human-written reference."""

    clip_id: str
    member: str
    sentence: str
    sentence_id: str
    up_votes: int
    down_votes: int
    accents: str
    gender: str
    duration_ms: int
    terms: tuple[str, ...]
    domains: tuple[str, ...]
    category: str


@dataclass(frozen=True)
class Tools:
    """Absolute paths of the external programs the build needs."""

    ffmpeg: str
    ffprobe: str


@dataclass(frozen=True)
class AudioInfo:
    """The measurements the builder trusts for a written clip."""

    duration_s: float
    sample_rate: int
    channels: int
    codec_name: str
    size_bytes: int


CURATION: tuple[Clip, ...] = (
    Clip(
        clip_id="tech-nat-0001",
        member="es_test_0/common_voice_es_27062044.mp3",
        sentence="somos nosotros quienes hacemos flaco favor a nuestra privacidad",
        sentence_id="5686e483cb9f369b22a0ad24463d6d707c0f8c11c02492d1fb9607e0fe51ebc6",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6048,
        terms=("privacidad",),
        domains=("security",),
        category="security",
    ),
    Clip(
        clip_id="tech-nat-0002",
        member="es_test_0/common_voice_es_20315980.mp3",
        sentence="El aparato posee una antena externa.",
        sentence_id="1d35ba2b4e2df813b3b45a358794cf7b8207ec0b0b531eeb5064795a731531e2",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4560,
        terms=("antena",),
        domains=("electronics",),
        category="electronics",
    ),
    Clip(
        clip_id="tech-nat-0003",
        member="es_test_0/common_voice_es_23818648.mp3",
        sentence="No necesariamente se necesita un núcleo para usar una computadora.",
        sentence_id="46b035f426911e2593bd7520af9e7fdc28698ac45dbc745201ae0236317a0c7f",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="female_feminine",
        duration_ms=5592,
        terms=("computadora",),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0004",
        member="es_test_0/common_voice_es_34529522.mp3",
        sentence="Es útil para comunicarse de forma analógica con sistemas digitales.",
        sentence_id="f7ce3e94b90fe5085c2a2ed662b1b8c624c6f41d11d12d277828e02590828f91",
        up_votes=2,
        down_votes=0,
        accents="Andino-Pacífico: Colombia, Perú, Ecuador, oeste de Bolivia y Venezuela andina",
        gender="",
        duration_ms=6876,
        terms=("digitales",),
        domains=("technology",),
        category="technology",
    ),
    Clip(
        clip_id="tech-nat-0005",
        member="es_test_0/common_voice_es_27033899.mp3",
        sentence="Esta empresa está enfocada al mercado de almacenamiento en línea.",
        sentence_id="5611b6737ce283e11b14882a4e7e1a0ff083b7f362fb35044837abe18ae0cfeb",
        up_votes=2,
        down_votes=0,
        accents="Rioplatense: Argentina, Uruguay, este de Bolivia, Paraguay",
        gender="",
        duration_ms=6768,
        terms=("almacenamiento",),
        domains=("storage",),
        category="storage",
    ),
    Clip(
        clip_id="tech-nat-0006",
        member="es_test_0/common_voice_es_29522396.mp3",
        sentence="La especificación del protocolo se estructura en cinco niveles de funcionalidad.",
        sentence_id="5ee009e147c4e2ccd826aaa1ec3e4e1f94ad504555fbfad161660656db945228",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6948,
        terms=("protocolo",),
        domains=("networking",),
        category="networking",
    ),
    Clip(
        clip_id="tech-nat-0007",
        member="es_test_0/common_voice_es_27343074.mp3",
        sentence=(
            "Ocurre correspondencia casi exacta con los caracteres que aparecen en un teclado de "
            "computadora."
        ),
        sentence_id="58a7e86b8f7d312a0f4fbb030a0ed9992099f20830418a19e1e955f0a1c552bd",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6732,
        terms=("computadora", "teclado"),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0008",
        member="es_test_0/common_voice_es_25079452.mp3",
        sentence='Integra los engines de física "Havok", "euphoria" y "Digital Molecular Matter".',
        sentence_id="4eb4d2fd51bf393d3e0ceb1578221bdbb0d3935fbfe53c6f5097ed5ef3d66710",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7236,
        terms=("digital",),
        domains=("technology",),
        category="technology",
    ),
    Clip(
        clip_id="tech-nat-0009",
        member="es_test_0/common_voice_es_32258176.mp3",
        sentence="Se puede descargar y evaluar de forma gratuita.",
        sentence_id="656c4e7527818dba7e98bf74baa5f585d691d39ad6b46e397243db66471e07bd",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5688,
        terms=("descargar",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0010",
        member="es_test_0/common_voice_es_19634419.mp3",
        sentence="Además crea prototipos científicos y procesamiento de datos.",
        sentence_id="0ac6a33599cd954713ddfc83d98d3696d3de42e50575f01b0fdee126e131b7e9",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4560,
        terms=("datos",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0011",
        member="es_test_0/common_voice_es_19602110.mp3",
        sentence=(
            "Por ejemplo, considera una pantalla que contiene texto en negro sobre un fondo blanco."
        ),
        sentence_id="088805fb7067075d258de70fc4e5880aaa203645e6ec4566bcfefa07e128f934",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7032,
        terms=("pantalla",),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0012",
        member="es_test_0/common_voice_es_19740927.mp3",
        sentence="El tamaño máximo de fichero viene limitado por el tamaño del volumen.",
        sentence_id="1040776eae8ca5690a0adcae7260bd19d8532130edd28920ac8a3669aa5f0917",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5160,
        terms=("fichero",),
        domains=("storage",),
        category="storage",
    ),
    Clip(
        clip_id="tech-nat-0013",
        member="es_test_0/common_voice_es_26957292.mp3",
        sentence="Sus usos se orientan más al desarrollo de software y servidores.",
        sentence_id="54a8a82c1948589516bc8171202a994f89192f12018ef73c4dcd805a121fe770",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5436,
        terms=("desarrollo de software", "servidores"),
        domains=("software-engineering", "networking"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0014",
        member="es_test_0/common_voice_es_19952396.mp3",
        sentence="El aprendizaje siempre implica la modificación de los pesos de conexión.",
        sentence_id="14e816cc3a6a988a940fbdffa8ade2b385d36b5727c067880b157e66176e7f7d",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5808,
        terms=("conexión",),
        domains=("networking",),
        category="networking",
    ),
    Clip(
        clip_id="tech-nat-0015",
        member="es_test_0/common_voice_es_27319488.mp3",
        sentence=(
            "Un conjunto de datos que tiene esta organización es un conjunto de datos secuenciales."
        ),
        sentence_id="58778ea9592bf4754bef44dd8d4091113461799642a2e80f3bddf807f00caf21",
        up_votes=2,
        down_votes=0,
        accents="México",
        gender="",
        duration_ms=7956,
        terms=("datos",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0016",
        member="es_test_0/common_voice_es_20281293.mp3",
        sentence=(
            "Las bases de datos transaccionales no son apropiadas para efectuar análisis, "
            "requieren índices."
        ),
        sentence_id="1bf6641d3a2915c6a579747ed2d0d649e7206ddbe609e3f0bc4b585f39616ba9",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7104,
        terms=("bases de datos",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0017",
        member="es_test_0/common_voice_es_19717014.mp3",
        sentence="Produce películas de animación de ordenador.",
        sentence_id="0f057e818af8951e0e5c61b18dcb2e03896bc656cb1412747b19be389f016304",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4320,
        terms=("ordenador",),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0018",
        member="es_test_0/common_voice_es_20993998.mp3",
        sentence="Un ejemplo de ambas ideas de diseño se puede encontrar en los navegadores web.",
        sentence_id="2f190c698e98febd87d852bf191b86a0cbd7e3a502a620f5fad9560f51caf6c4",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4488,
        terms=("navegadores", "web"),
        domains=("networking", "web"),
        category="networking",
    ),
    Clip(
        clip_id="tech-nat-0019",
        member="es_test_0/common_voice_es_20312285.mp3",
        sentence="Actualmente trabaja como desarrolladora de software en la industria privada.",
        sentence_id="1d044b0247d6a369ae82552ef0a4bc20c77625cf9aebe8327514e5a5acdf2ec4",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5808,
        terms=("software",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0020",
        member="es_test_0/common_voice_es_19667348.mp3",
        sentence="La interfaz es bastante intuitiva y fácil de manejar.",
        sentence_id="0c8396ca479fb7eadf266bfb0b599767ac7fc9ac3f7b8377e757a50b5bf28ea2",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5352,
        terms=("interfaz",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0021",
        member="es_test_0/common_voice_es_19738498.mp3",
        sentence="Dicha información será enviada a todos los servidores",
        sentence_id="10360bd2fdd6e14c55ab594431cc8bfa51e079d62c67cecb66fa612a720bd8cc",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6744,
        terms=("servidores",),
        domains=("networking",),
        category="networking",
    ),
    Clip(
        clip_id="tech-nat-0022",
        member="es_test_0/common_voice_es_19693633.mp3",
        sentence=(
            "Las computadoras antiguas indicaban posiciones abriendo y cerrando interruptores."
        ),
        sentence_id="0e0e9a0135bf9c9054351dc78bbe63641b7d2ef71c213c1bdba326c0522aea98",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6312,
        terms=("computadoras",),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0023",
        member="es_test_0/common_voice_es_20245115.mp3",
        sentence=(
            "Una herramienta de mantenimiento basada en una interfaz web desarrollada por Cisco."
        ),
        sentence_id="1a4e9156420b3ac5b19860ee209e89821e60dc2b0f050a7cdc30f9465c892d37",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6720,
        terms=("cisco", "interfaz", "web"),
        domains=("software-engineering", "networking", "web"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0024",
        member="es_test_0/common_voice_es_28016382.mp3",
        sentence="Este software es utilizado principalmente para museos.",
        sentence_id="5ac383a87d012973276c4df88bf8113f308d58c915e0ef2231b1d10ec711e9ef",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5688,
        terms=("software",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0025",
        member="es_test_0/common_voice_es_19696674.mp3",
        sentence="El hecho se originó con la versión que no utilizaba Java del sistema Hush.",
        sentence_id="0de56a4b7d69ea98bf2a94b22b066d951c104dd16c2e636effc4ed496bccaed3",
        up_votes=2,
        down_votes=0,
        accents="Chileno: Chile, Cuyo",
        gender="male_masculine",
        duration_ms=5496,
        terms=("java", "versión"),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0026",
        member="es_test_0/common_voice_es_19717176.mp3",
        sentence=(
            "No obstante, las aplicaciones de escritorio serán compatibles solo a nivel de fuente."
        ),
        sentence_id="0f2e0cf749a2cf06249cfcd36c4dcf904fbbfbf8028557c19b8b293483f12699",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7656,
        terms=("aplicaciones",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0027",
        member="es_test_0/common_voice_es_19628597.mp3",
        sentence="Físicamente, el robot dispone de dos ruedas.",
        sentence_id="0a41425ad449aee6d3ed5a7436fdbd6c493f29fb9a8e93d2d20669d49a672777",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5616,
        terms=("robot",),
        domains=("robotics",),
        category="robotics",
    ),
    Clip(
        clip_id="tech-nat-0028",
        member="es_test_0/common_voice_es_19693410.mp3",
        sentence="Los tres más tarde fundaron el sitio web Youtube.",
        sentence_id="0e06aee45835b9bfa954508ce319cb8dabef52f4953e0a1e5008b4b3a6f70fc4",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5136,
        terms=("sitio web",),
        domains=("web",),
        category="web",
    ),
    Clip(
        clip_id="tech-nat-0029",
        member="es_test_0/common_voice_es_22134734.mp3",
        sentence="Una nueva interfaz gráfica aún no ha sido adaptada a todas las plataformas.",
        sentence_id="3abfdf03e90c4ca037b3ade973e71b515e910995d1199171b8dc7dd853057f58",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5256,
        terms=("interfaz",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0030",
        member="es_test_0/common_voice_es_19635860.mp3",
        sentence=(
            "La distribución de paquetes en Slackware se hace principalmente con archivos tar "
            "comprimidos."
        ),
        sentence_id="0ad53753319be88aea15927f65ae0e6c838e94d340aea64a19e15aec81575e35",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7896,
        terms=("archivos", "slackware", "tar"),
        domains=("operating-systems", "storage"),
        category="operating-systems",
    ),
    Clip(
        clip_id="tech-nat-0031",
        member="es_test_0/common_voice_es_19532619.mp3",
        sentence=(
            "Estas operaciones son utilizadas actualmente en el campo de la computación cuántica."
        ),
        sentence_id="0685be95902b7d5d43e28ac1a831d277b7558884985632d485f1d70b6d54613b",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5832,
        terms=("computación",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0032",
        member="es_test_0/common_voice_es_20026393.mp3",
        sentence="Cada fabricante tiene un nombre propietario para este sistema de programación.",
        sentence_id="1721607c6020bf3dbd86aec3b912b8b5ca540d9950694d808eb31be22ca92333",
        up_votes=2,
        down_votes=0,
        accents=(
            "Caribe: Cuba, Venezuela, Puerto Rico, República Dominicana, Panamá, Colombia "
            "caribeña, México caribeño, Costa del golfo de México"
        ),
        gender="male_masculine",
        duration_ms=6192,
        terms=("programación",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0033",
        member="es_test_0/common_voice_es_22210030.mp3",
        sentence="La creación de listas es en esencia un tipo de datos árbol.",
        sentence_id="3d07da19cf23caef2582dd59c4c986fe79bbe7449bc73004d8f353b83256ce4b",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5808,
        terms=("datos",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0034",
        member="es_test_0/common_voice_es_19660161.mp3",
        sentence=(
            "En sucesivas versiones de la aplicación se ha conseguido protegerla contra estas "
            "contramedidas."
        ),
        sentence_id="0c32bc04255695cddcbbbbe851142dcc05486ab0498aafdbc5dde11c8b82fd06",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7224,
        terms=("aplicación",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0035",
        member="es_test_0/common_voice_es_19718233.mp3",
        sentence=(
            "Es conocido por poder manejar con facilidad gráficas tortuga, listas, archivos y "
            "recursividad."
        ),
        sentence_id="0f2efb5d1ece28730b8c5ac651c65b195b738b6efb5b955ef80254821da6f1e9",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=8064,
        terms=("archivos", "recursividad"),
        domains=("software-engineering", "storage"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0036",
        member="es_test_0/common_voice_es_19600320.mp3",
        sentence="En la prueba de Turing intervienen dos personas y una computadora.",
        sentence_id="08653b92050310ee6b0d296791788cd494189bd46b3831a346ec5f6a47aaafc5",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4776,
        terms=("computadora",),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0037",
        member="es_test_0/common_voice_es_19717152.mp3",
        sentence="Una realización práctica de este algoritmo necesita bases de datos extensas.",
        sentence_id="0f388ea9c59bc7d3dbe63609c83e3fe048caa74139545e5e733d7edcc06c5aea",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5160,
        terms=("bases de datos", "algoritmo"),
        domains=("software-engineering", "data-ai"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0038",
        member="es_test_0/common_voice_es_20246217.mp3",
        sentence=(
            "Un chip de memoria de semiconductor puede contener millones de minúsculos "
            "transistores o condensadores."
        ),
        sentence_id="1a6f2c3a72e43017b8f01f4103b8e1af9e928bbc0d2ae5817e0b3c7314abb7d1",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7512,
        terms=("chip", "memoria", "semiconductor"),
        domains=("hardware",),
        category="hardware",
    ),
    Clip(
        clip_id="tech-nat-0039",
        member="es_test_0/common_voice_es_19746024.mp3",
        sentence="Más tarde, los servidores fueron cerrados.",
        sentence_id="1097d3d7e59bf1e43a7d53312959ee006f5975fe151128ddf372865aa1b21bcd",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4128,
        terms=("servidores",),
        domains=("networking",),
        category="networking",
    ),
    Clip(
        clip_id="tech-nat-0040",
        member="es_test_0/common_voice_es_19596905.mp3",
        sentence="Posteriormente se crearon la página web, el wiki y el blog.",
        sentence_id="08150876761d5105e63916981d5550aae238e5e1562709dffc285a88acc9a9ae",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5664,
        terms=("página web", "blog", "wiki"),
        domains=("web",),
        category="web",
    ),
    Clip(
        clip_id="tech-nat-0041",
        member="es_test_0/common_voice_es_20065246.mp3",
        sentence="Los productos Blitz han sido diseñados con el objetivo de crear videojuegos.",
        sentence_id="17d962a0a9d5f77fa2d8d4ae8d19c261515c12b2fc233ea4b997c95da0884b59",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6672,
        terms=("videojuegos",),
        domains=("gaming",),
        category="gaming",
    ),
    Clip(
        clip_id="tech-nat-0042",
        member="es_test_0/common_voice_es_19651119.mp3",
        sentence="Se usan complejos modelos de software, como el modelo de clima global.",
        sentence_id="0bd8bab6097287864d967430c89c79afe33d7d15827ca8599e011403134f3c88",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=14256,
        terms=("software",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0043",
        member="es_test_0/common_voice_es_22964713.mp3",
        sentence="De acuerdo a su sitio web, se añadirán más canales en el futuro.",
        sentence_id="42227c6b83acc6b98a6040e7028c28870924ad16d068b19b93afef0d4cc75efe",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6216,
        terms=("sitio web",),
        domains=("web",),
        category="web",
    ),
    Clip(
        clip_id="tech-nat-0044",
        member="es_test_0/common_voice_es_21862477.mp3",
        sentence="Jekyll empezó una tendencia de desarrollo: sitios web estáticos.",
        sentence_id="340adc45f6059d2a96d17f0eb7a8d9b6f058cc98a029538683b6d972f387985a",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5424,
        terms=("jekyll", "web"),
        domains=("web",),
        category="web",
    ),
    Clip(
        clip_id="tech-nat-0045",
        member="es_test_0/common_voice_es_20316232.mp3",
        sentence=(
            "Además provee de bibliotecas propias de cada versión del sistema operativo y sockets."
        ),
        sentence_id="1d42ca09fea743974c85ff657b9b668a3939cf879305709b93bb3f4cd8109a7b",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6240,
        terms=("sistema operativo", "sockets", "versión"),
        domains=("operating-systems", "software-engineering", "networking"),
        category="operating-systems",
    ),
    Clip(
        clip_id="tech-nat-0046",
        member="es_test_0/common_voice_es_19737015.mp3",
        sentence=(
            "En cualquier situación el desarrollo de software es una actividad capaz de añadir "
            "valores."
        ),
        sentence_id="1026cb5f6d6250c476291e8a52becd30cbc55f24f55ca1fe49892af1c327740e",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7968,
        terms=("desarrollo de software",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0047",
        member="es_test_0/common_voice_es_19687634.mp3",
        sentence="Además la web ofrece el código fuente de todas las aplicaciones descargables.",
        sentence_id="0dbf880c23b554137587f76b2343fcd9a15ffa306f79c8593be8b22f2437be32",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5760,
        terms=("código fuente", "aplicaciones", "web"),
        domains=("software-engineering", "web"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0048",
        member="es_test_0/common_voice_es_30782811.mp3",
        sentence=(
            "Las bases de datos pueden establecer y gestionar muchas colecciones al mismo tiempo."
        ),
        sentence_id="63108439781378979bcf67458fe5ef22e0fd652e49d5fa2576976de5ad28ff93",
        up_votes=2,
        down_votes=0,
        accents=(
            "España: Norte peninsular (Asturias, Castilla y León, Cantabria, País Vasco, Navarra, "
            "Aragón, La Rioja, Guadalajara, Cuenca)"
        ),
        gender="female_feminine",
        duration_ms=7488,
        terms=("bases de datos",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0049",
        member="es_test_0/common_voice_es_19605911.mp3",
        sentence="Un programa era especificado como una secuencia de subrutinas y argumentos.",
        sentence_id="08bcaaa6c476cb1179246e6e0adf29392c2f835818997d41c5b838c84de3f85f",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7104,
        terms=("programa", "subrutinas"),
        domains=("software-engineering",),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0050",
        member="es_test_0/common_voice_es_20235014.mp3",
        sentence="Hay dos tipos principales de sensores de lluvia.",
        sentence_id="1a1fcaac09175dc8ce9eb88ada1b61b909f0b61897dca530270a16ef13568b8d",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="male_masculine",
        duration_ms=5760,
        terms=("sensores",),
        domains=("electronics",),
        category="electronics",
    ),
    Clip(
        clip_id="tech-nat-0051",
        member="es_test_0/common_voice_es_19600605.mp3",
        sentence=(
            "Debido a esto, la seguridad se ha convertido en un elemento de mucha importancia."
        ),
        sentence_id="087323bafeb4d559fd28f18c9cf4dfa2fc05e027d7f3b2e94f2c12718618c8fb",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7344,
        terms=("seguridad",),
        domains=("security",),
        category="security",
    ),
    Clip(
        clip_id="tech-nat-0052",
        member="es_test_0/common_voice_es_19655924.mp3",
        sentence=(
            "Cuando se activa, Windows guarda un registro del hardware en el ordenador del usuario."
        ),
        sentence_id="0c13ab0e93e322e993e0c7d2bd4701a900c2d391797f1c9a3e7b4f74c2b8b9b9",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6648,
        terms=("hardware", "ordenador", "windows"),
        domains=("operating-systems", "hardware"),
        category="operating-systems",
    ),
    Clip(
        clip_id="tech-nat-0053",
        member="es_test_0/common_voice_es_23589873.mp3",
        sentence="En informática, se usa para describir cómo un conector es cableado.",
        sentence_id="43f16fc3898d403d36498a54686188caaf2f961bf0a4f7ad97521e2570ae43eb",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6984,
        terms=("informática",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0054",
        member="es_test_0/common_voice_es_19648119.mp3",
        sentence="Las terminales tontas actúan como cliente de un servidor de aplicaciones.",
        sentence_id="0bb86d24b2e24c9001d68de99fd2b1c291a796d17c5acfd6d45cc66ddf65961e",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=5640,
        terms=("aplicaciones", "cliente", "servidor"),
        domains=("software-engineering", "networking"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0055",
        member="es_test_0/common_voice_es_19788111.mp3",
        sentence=(
            "Otros medios, como el correo electrónico y el correo de voz no muestran dificultad."
        ),
        sentence_id="123e7867d6878c96e4339c68e70c018a5b6e9c3c0e388172b4eed75326da9369",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=8136,
        terms=("correo electrónico",),
        domains=("networking",),
        category="networking",
    ),
    Clip(
        clip_id="tech-nat-0056",
        member="es_test_0/common_voice_es_19712596.mp3",
        sentence=(
            "Una función que le permitirá al usuario poder recibir notificaciones privadas y "
            "cifrado alto."
        ),
        sentence_id="0edcff9bcbbb9964c58a0be27bde77d6e394905499de7abce3fa8c86d24640ee",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=7056,
        terms=("cifrado",),
        domains=("security",),
        category="security",
    ),
    Clip(
        clip_id="tech-nat-0057",
        member="es_test_0/common_voice_es_19614067.mp3",
        sentence=(
            "La mensajería de Telegram, una de las aplicaciones más usadas en Irán, está bloqueada."
        ),
        sentence_id="09734112da600da238ae7520c152c2d996d910b01c6a31805d891b4d03e05c5c",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=9792,
        terms=("aplicaciones", "mensajería", "telegram"),
        domains=("software-engineering", "networking"),
        category="software-engineering",
    ),
    Clip(
        clip_id="tech-nat-0058",
        member="es_test_0/common_voice_es_19618278.mp3",
        sentence="En español existen varios sitios web de anuncios clasificados.",
        sentence_id="09acaec27e3fbb2834c6ae765f042f5d94c67fdf2e325b90811be9ecbdc2d5bc",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6648,
        terms=("web",),
        domains=("web",),
        category="web",
    ),
    Clip(
        clip_id="tech-nat-0059",
        member="es_test_0/common_voice_es_19656895.mp3",
        sentence="Se considera una de las formas más primitivas de computación analógica.",
        sentence_id="0c2a32f29a2634d1e1f8cb3f26a714eecbe71e96eec35f99298f8c71827c526e",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=6144,
        terms=("computación",),
        domains=("data-ai",),
        category="data-ai",
    ),
    Clip(
        clip_id="tech-nat-0060",
        member="es_test_0/common_voice_es_19652061.mp3",
        sentence="Nunca hacer el código más complejo de lo necesario.",
        sentence_id="0bd9ee3cde1dad06e3bbbbfb797ec92eb6c8a6e2d3795ef80d398e6ca1cabfcb",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=4392,
        terms=("código",),
        domains=("software-engineering",),
        category="software-engineering",
    ),
)


# --------------------------------------------------------------------------- #
# Validation helpers
# --------------------------------------------------------------------------- #


def normalize_reference(text: str) -> str:
    """Normalize a sentence exactly like the WER scorer does."""
    return normalize(text)


def term_present(term: str, normalized_reference: str) -> bool:
    """True when ``term`` occurs as a contiguous token sequence."""
    wanted = normalize(term).split()
    if not wanted:
        return False
    haystack = normalized_reference.split()
    size = len(wanted)
    return any(
        haystack[index : index + size] == wanted for index in range(len(haystack) - size + 1)
    )


def check_license(license_id: str, license_url: str) -> None:
    """Fail unless the licence is on the allow-list and the deed matches it."""
    canonical = ALLOWED_LICENSES.get(license_id)
    if canonical is None:
        allowed = ", ".join(sorted(ALLOWED_LICENSES))
        raise NaturalTechError(
            f"licence {license_id!r} is not allowed (allowed: {allowed}); "
            "CC-BY-NC, CC-BY-ND, CC-BY-SA and 'all rights reserved' are rejected"
        )
    if license_url.rstrip("/") != canonical.rstrip("/"):
        raise NaturalTechError(
            f"licence {license_id!r} points at {license_url!r}, expected {canonical!r}"
        )


def safe_member(member: str) -> None:
    """Reject absolute paths and parent traversal in archive member names."""
    path = Path(member)
    if path.is_absolute() or ".." in path.parts or not member.strip():
        raise NaturalTechError(f"unsafe archive member path: {member!r}")


def validate_clip(clip: Clip, seen_ids: set[str]) -> None:
    """Validate one curated clip; raise with a precise reason on any mismatch."""
    if not _CLIP_ID.match(clip.clip_id):
        raise NaturalTechError(f"clip_id {clip.clip_id!r} does not match tech-nat-NNNN")
    if clip.clip_id in seen_ids:
        raise NaturalTechError(f"duplicate clip_id: {clip.clip_id}")
    seen_ids.add(clip.clip_id)
    safe_member(clip.member)
    if not clip.sentence.strip():
        raise NaturalTechError(f"{clip.clip_id}: empty sentence")
    if not clip.sentence_id.strip():
        raise NaturalTechError(f"{clip.clip_id}: empty sentence_id")
    check_license(LICENSE, LICENSE_URL)
    if clip.down_votes != 0:
        raise NaturalTechError(f"{clip.clip_id}: {clip.down_votes} down vote(s); not accepted")
    if clip.up_votes < MIN_UP_VOTES:
        raise NaturalTechError(
            f"{clip.clip_id}: {clip.up_votes} up vote(s); at least {MIN_UP_VOTES} required"
        )
    if clip.duration_ms <= 0:
        raise NaturalTechError(f"{clip.clip_id}: non-positive source duration")
    if not clip.terms:
        raise NaturalTechError(f"{clip.clip_id}: no terms declared")
    if len(set(clip.terms)) != len(clip.terms):
        raise NaturalTechError(f"{clip.clip_id}: duplicate terms")
    reference = normalize_reference(clip.sentence)
    for term in clip.terms:
        if not term_present(term, reference):
            raise NaturalTechError(
                f"{clip.clip_id}: declared term {term!r} is not in the reference"
            )
    if not set(clip.domains):
        raise NaturalTechError(f"{clip.clip_id}: no domain tags")
    if clip.category not in clip.domains:
        raise NaturalTechError(
            f"{clip.clip_id}: category {clip.category!r} is not one of its domains"
        )


def corpus_glossary(clips: Sequence[Clip]) -> list[str]:
    """Sorted union of the per-clip terms (the term_recall glossary)."""
    return sorted({term for clip in clips for term in clip.terms})


def validate_curation(clips: Sequence[Clip]) -> None:
    """Validate the whole curation and its size/glossary bounds."""
    if not clips:
        raise NaturalTechError("the curation is empty")
    if not MIN_COUNT <= len(clips) <= MAX_COUNT:
        raise NaturalTechError(f"{len(clips)} clips; expected {MIN_COUNT}-{MAX_COUNT}")
    seen: set[str] = set()
    for clip in clips:
        validate_clip(clip, seen)
    glossary = corpus_glossary(clips)
    if not MIN_GLOSSARY <= len(glossary) <= MAX_GLOSSARY:
        raise NaturalTechError(
            f"glossary has {len(glossary)} terms; expected {MIN_GLOSSARY}-{MAX_GLOSSARY}"
        )
    ids = [clip.clip_id for clip in clips]
    if ids != sorted(ids):
        raise NaturalTechError("clip ids must be in ascending order")


# --------------------------------------------------------------------------- #
# External tools
# --------------------------------------------------------------------------- #


def _run(command: Sequence[str], *, timeout_s: float = 300.0) -> subprocess.CompletedProcess[str]:
    """Run a command, mapping OS errors and timeouts to :class:`NaturalTechError`."""
    try:
        return subprocess.run(
            list(command), capture_output=True, text=True, timeout=timeout_s, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise NaturalTechError(f"{command[0]} timed out after {timeout_s:.0f} s") from exc
    except OSError as exc:
        raise NaturalTechError(f"cannot run {command[0]}: {exc}") from exc


def ensure_tools(*, which: Callable[[str], str | None] = shutil.which) -> Tools:
    """Resolve ``ffmpeg`` and ``ffprobe`` or fail with a clear message."""
    resolved: dict[str, str] = {}
    for name in ("ffmpeg", "ffprobe"):
        path = which(name)
        if not path:
            raise NaturalTechError(f"{name} not found on PATH; install it before building")
        resolved[name] = path
    return Tools(ffmpeg=resolved["ffmpeg"], ffprobe=resolved["ffprobe"])


def tool_versions(
    tools: Tools, *, runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] = _run
) -> dict[str, str]:
    """Read the ffmpeg/ffprobe versions; ``unknown`` when they cannot be parsed."""

    def first_line(binary: str) -> str:
        completed = runner([binary, "-version"])
        lines = completed.stdout.splitlines()
        return lines[0] if lines else ""

    ffmpeg_match = _FFMPEG_VERSION.match(first_line(tools.ffmpeg))
    ffprobe_match = _FFPROBE_VERSION.match(first_line(tools.ffprobe))
    return {
        "ffmpeg_version": ffmpeg_match.group(1) if ffmpeg_match else "unknown",
        "ffprobe_version": ffprobe_match.group(1) if ffprobe_match else "unknown",
    }


def transcode(
    src: Path,
    dest: Path,
    *,
    ffmpeg: str,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] = _run,
) -> None:
    """Transcode ``src`` to 16 kHz mono PCM16 WAV at ``dest``."""
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-ar",
        str(SAMPLE_RATE_HZ),
        "-ac",
        str(CHANNELS),
        "-c:a",
        CODEC,
        str(dest),
    ]
    completed = runner(command)
    if completed.returncode != 0:
        raise NaturalTechError(
            f"ffmpeg failed (exit {completed.returncode}): {completed.stderr.strip()[:400]}"
        )


def probe_audio(path: Path) -> AudioInfo:
    """Measure a written clip with ffprobe via the project's probe wrapper."""
    try:
        measured = probe(path)
    except VoxmancerError as exc:
        message = getattr(exc, "message", str(exc))
        raise NaturalTechError(f"ffprobe rejected {path}: {message}") from exc
    return AudioInfo(
        duration_s=float(measured.duration_s),
        sample_rate=int(measured.sample_rate),
        channels=int(measured.channels),
        codec_name=str(measured.codec_name),
        size_bytes=int(measured.size_bytes),
    )


def verify_audio(path: Path, *, expected_duration_ms: int, info: AudioInfo) -> float:
    """Check rate/channels/codec/duration; return the measured duration."""
    if info.sample_rate != SAMPLE_RATE_HZ:
        raise NaturalTechError(f"{path}: {info.sample_rate} Hz, expected {SAMPLE_RATE_HZ} Hz")
    if info.channels != CHANNELS:
        raise NaturalTechError(f"{path}: {info.channels} channel(s), expected mono")
    if info.codec_name != CODEC:
        raise NaturalTechError(f"{path}: codec {info.codec_name}, expected {CODEC}")
    if not MIN_CLIP_S <= info.duration_s <= MAX_CLIP_S:
        raise NaturalTechError(
            f"{path}: {info.duration_s:.2f} s outside {MIN_CLIP_S:.0f}-{MAX_CLIP_S:.0f} s"
        )
    expected = expected_duration_ms / 1000.0
    tolerance = max(DURATION_TOLERANCE_S, expected * 0.05)
    if abs(info.duration_s - expected) > tolerance:
        raise NaturalTechError(
            f"{path}: measured {info.duration_s:.2f} s differs from the source "
            f"{expected:.2f} s by more than {tolerance:.2f} s"
        )
    return info.duration_s


def sha256_file(path: Path) -> str:
    """Return the SHA-256 of ``path``, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


# --------------------------------------------------------------------------- #
# Archive handling
# --------------------------------------------------------------------------- #


def download_archive(
    url: str,
    dest: Path,
    *,
    opener: Callable[[str], Any] = urllib.request.urlopen,
) -> Path:
    """Download ``url`` to ``dest``; fail with a clear message on I/O errors."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with opener(url) as response, dest.open("wb") as handle:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                handle.write(chunk)
    except OSError as exc:
        raise NaturalTechError(f"cannot download {url}: {exc}") from exc
    return dest


def check_archive(path: Path, *, expected_sha256: str, expected_bytes: int) -> str:
    """Verify the pinned archive size and digest; return the digest."""
    if not path.is_file():
        raise NaturalTechError(f"archive not found: {path}")
    size = path.stat().st_size
    if size != expected_bytes:
        raise NaturalTechError(
            f"{path}: {size} bytes, expected {expected_bytes}; wrong archive or revision"
        )
    digest = sha256_file(path)
    if digest != expected_sha256:
        raise NaturalTechError(
            f"{path}: SHA-256 {digest[:12]}..., expected {expected_sha256[:12]}..."
        )
    return digest


def extract_member(archive: Path, member: str, dest: Path) -> int:
    """Extract one member from the tar archive; return its size in bytes."""
    safe_member(member)
    try:
        with tarfile.open(archive, mode="r:") as tar:
            try:
                info = tar.getmember(member)
            except KeyError as exc:
                raise NaturalTechError(f"archive member not found: {member}") from exc
            if not info.isfile():
                raise NaturalTechError(f"archive member is not a file: {member}")
            handle = tar.extractfile(info)
            if handle is None:
                raise NaturalTechError(f"cannot read archive member: {member}")
            data = handle.read()
    except tarfile.TarError as exc:
        raise NaturalTechError(f"cannot read archive {archive}: {exc}") from exc
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return len(data)


# --------------------------------------------------------------------------- #
# Manifest and summary
# --------------------------------------------------------------------------- #


def duration_bucket(duration_s: float) -> str:
    """Classify a duration like the FLEURS manifest does."""
    if duration_s <= SHORT_MAX_S:
        return "short"
    if duration_s <= MEDIUM_MAX_S:
        return "medium"
    return "long"


def build_record(
    *,
    clip: Clip,
    audio_path: str,
    audio_sha256: str,
    audio_bytes: int,
    duration_s: float,
) -> dict[str, Any]:
    """Build one manifest row; the order of keys is stable."""
    return {
        "clip_id": clip.clip_id,
        "subset": SUBSET,
        "source": SOURCE,
        "dataset": DATASET,
        "dataset_revision": DATASET_REVISION,
        "source_page": DATASET_PAGE,
        "source_url": ARCHIVE_URL,
        "source_member": clip.member,
        "source_clip": Path(clip.member).name,
        "sentence_id": clip.sentence_id,
        "license": LICENSE,
        "license_url": LICENSE_URL,
        "license_statement_url": LICENSE_STATEMENT_URL,
        "author": AUTHOR,
        "speaker_gender": clip.gender or None,
        "speaker_accents": clip.accents or None,
        "source_up_votes": clip.up_votes,
        "source_down_votes": clip.down_votes,
        "source_duration_ms": clip.duration_ms,
        "audio_path": audio_path,
        "audio_sha256": audio_sha256,
        "audio_bytes": audio_bytes,
        "duration_s": round(duration_s, 3),
        "duration_bucket": duration_bucket(duration_s),
        "sample_rate_hz": SAMPLE_RATE_HZ,
        "channels": CHANNELS,
        "codec": CODEC,
        "bits_per_sample": BITS_PER_SAMPLE,
        "language": LANGUAGE,
        "category": clip.category,
        "domain_tags": list(clip.domains),
        "terms": list(clip.terms),
        "reference": normalize_reference(clip.sentence),
        "reference_raw": clip.sentence,
        "reference_status": REFERENCE_STATUS,
        "synthetic": SYNTHETIC,
        "review": {
            "status": REFERENCE_STATUS,
            "reviewer": None,
            "source_validation": {
                "up_votes": clip.up_votes,
                "down_votes": clip.down_votes,
                "validated_by": "Common Voice community listeners",
            },
        },
    }


def render_manifest(records: Sequence[Mapping[str, Any]]) -> str:
    """Serialize manifest rows as JSONL (deterministic field order, UTF-8)."""
    return "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)


def build_summary(
    records: Sequence[Mapping[str, Any]],
    *,
    archive_sha256: str,
    archive_bytes: int,
    tool_meta: Mapping[str, str],
    command: str,
    manifest_name: str,
    manifest_sha256: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Build the summary document; ``now`` is injectable so tests can freeze it."""
    durations = [float(record["duration_s"]) for record in records]
    categories: dict[str, int] = {}
    domains: dict[str, int] = {}
    buckets: dict[str, int] = {}
    terms_per_clip: list[int] = []
    glossary: set[str] = set()
    genders: dict[str, int] = {}
    accents: dict[str, int] = {}
    for record in records:
        category = str(record["category"])
        categories[category] = categories.get(category, 0) + 1
        for domain in record["domain_tags"]:
            domains[str(domain)] = domains.get(str(domain), 0) + 1
        bucket = str(record["duration_bucket"])
        buckets[bucket] = buckets.get(bucket, 0) + 1
        terms_per_clip.append(len(record["terms"]))
        glossary.update(str(term) for term in record["terms"])
        gender = str(record["speaker_gender"] or "unknown")
        genders[gender] = genders.get(gender, 0) + 1
        accent = str(record["speaker_accents"] or "unknown")
        accents[accent] = accents.get(accent, 0) + 1
    return {
        "dataset": "voxmancer-tech-es-natural",
        "status": "partial",
        "status_reason": [
            "Read sentences from Common Voice, not spontaneous IT conversation.",
            "Clips are short (4-14 s), below the 20-60 s target of Q-14.",
            "References are human-written but have not been re-listened to by a Voxmancer "
            "reviewer; every clip is pending_human_validation.",
            "Technical density is low: clips mention one to three IT terms instead of being "
            "sysadmin or developer discourse.",
        ],
        "generated_at": now().isoformat(timespec="seconds"),
        "subset": SUBSET,
        "synthetic": SYNTHETIC,
        "source": {
            "name": SOURCE,
            "dataset": DATASET,
            "revision": DATASET_REVISION,
            "page": DATASET_PAGE,
            "official_page": OFFICIAL_PAGE,
            "split": "es/test",
            "language": "es",
            "speech_style": "read aloud (volunteer speakers)",
            "mirror": True,
            "mirror_note": (
                "Public Hugging Face mirror of Mozilla Common Voice 17.0; the official "
                "download is gated. The mirror card declares license: cc0-1.0."
            ),
            "licence_evidence": [
                "https://huggingface.co/datasets/fsicoli/common_voice_17_0/raw/main/README.md",
                "https://creativecommons.org/publicdomain/zero/1.0/",
            ],
        },
        "license": {
            "id": LICENSE,
            "url": LICENSE_URL,
            "statement_url": LICENSE_STATEMENT_URL,
            "note": "CC0-1.0; attribution is not required but the source is recorded.",
        },
        "archive": {
            "url": ARCHIVE_URL,
            "sha256": archive_sha256,
            "bytes": archive_bytes,
            "members_extracted": len(records),
        },
        "tool": dict(tool_meta),
        "clips": len(records),
        "categories": dict(sorted(categories.items())),
        "domains": dict(sorted(domains.items())),
        "duration_buckets": dict(sorted(buckets.items())),
        "duration_s": {
            "min": round(min(durations), 3),
            "median": round(statistics.median(durations), 3),
            "max": round(max(durations), 3),
            "total": round(sum(durations), 3),
        },
        "audio_bytes_total": sum(int(record["audio_bytes"]) for record in records),
        "terms_per_clip": {
            "min": min(terms_per_clip),
            "median": round(statistics.median(terms_per_clip), 3),
            "max": max(terms_per_clip),
        },
        "glossary": sorted(glossary),
        "glossary_size": len(glossary),
        "speaker_gender": dict(sorted(genders.items())),
        "speaker_accents": dict(sorted(accents.items())),
        "reference_status": {
            "value": REFERENCE_STATUS,
            "clips": len(records),
            "human_validated_by_voxmancer": 0,
            "note": (
                "Sentences are human-written and the recordings passed Common Voice community "
                "review (up_votes >= 2, down_votes == 0), but no second Voxmancer reviewer has "
                "checked them. The owner must validate before this is gold."
            ),
        },
        "selection": {
            "rules": [
                "Common Voice 17.0 es test split, clips with up_votes >= 2 and down_votes == 0",
                "the sentence contains at least one curated technical term",
                "the sentence was read and kept only when the term is used in a computing sense",
            ],
            "method": (
                "curated by hand over the candidate sentences; polysemous keyword hits were "
                "rejected. The frozen list lives in tools/datasets/build_natural_tech.py"
            ),
            "seed": DEFAULT_SEED,
            "note": "seed is recorded for parity; the curation is explicit, not sampled",
        },
        "manifest": {"file": manifest_name, "sha256": manifest_sha256},
        "command": command,
        "limitations": [
            "Read speech, not spontaneous conversation: no disfluencies, overlaps or noise.",
            "Short clips (mostly 4-9 s): not suitable for chunking or long-form RTF.",
            "Weak domain: general prose that mentions computing terms, not IT discourse.",
            "Speaker demographics are mostly missing in the source metadata (gender unknown "
            "for 55/60 clips, accent unknown for 54/60); accent subgroup analysis is not possible.",
            "References are human-written Common Voice sentences, pending owner validation.",
            "No audio in Git: only hashes, references and metadata are versioned.",
            "20-60 s clip coverage is not met; the corpus is a partial answer to Q-14.",
        ],
        "notes": [
            "Natural subset only; keep results separate from FLEURS and from synthetic audio.",
            "Not gold: reference_status is pending_human_validation for every clip.",
            "Audio is not stored in the repository; rebuild it from the pinned archive.",
        ],
    }


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #


def _preview(clips: Sequence[Clip]) -> dict[str, Any]:
    durations = [clip.duration_ms / 1000.0 for clip in clips]
    return {
        "dry_run": True,
        "clips": len(clips),
        "glossary_size": len(corpus_glossary(clips)),
        "duration_s_source": {
            "min": round(min(durations), 3),
            "median": round(statistics.median(durations), 3),
            "max": round(max(durations), 3),
            "total": round(sum(durations), 3),
        },
        "categories": sorted({clip.category for clip in clips}),
        "archive": {"url": ARCHIVE_URL, "sha256": ARCHIVE_SHA256, "bytes": ARCHIVE_BYTES},
    }


def build(
    *,
    out_dir: Path,
    manifest_path: Path,
    summary_path: Path,
    archive: Path | None = None,
    curation: Sequence[Clip] = (),
    expected_archive_sha256: str = ARCHIVE_SHA256,
    expected_archive_bytes: int = ARCHIVE_BYTES,
    force: bool = False,
    dry_run: bool = False,
    command: str = "",
    which: Callable[[str], str | None] = shutil.which,
    opener: Callable[[str], Any] = urllib.request.urlopen,
    runner: Callable[[Sequence[str]], subprocess.CompletedProcess[str]] = _run,
    measure: Callable[[Path], AudioInfo] = probe_audio,
    transcoder: Callable[..., None] = transcode,
    tool_meta: Mapping[str, str] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Build the set from the pinned archive or preview it when ``dry_run`` is set."""
    clips = list(curation)
    validate_curation(clips)
    if dry_run:
        return _preview(clips)

    tools = ensure_tools(which=which)
    versions = dict(tool_meta) if tool_meta is not None else tool_versions(tools, runner=runner)

    work_dir = out_dir / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    if archive is None:
        archive = download_archive(ARCHIVE_URL, work_dir / "es_test_0.tar", opener=opener)
    archive_sha = check_archive(
        archive, expected_sha256=expected_archive_sha256, expected_bytes=expected_archive_bytes
    )

    clips_dir = out_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)

    targets = {clip.clip_id: clips_dir / f"{clip.clip_id}.wav" for clip in clips}
    existing = sorted(str(path) for path in targets.values() if path.exists())
    if existing and not force:
        raise NaturalTechError(
            f"{len(existing)} clip(s) already exist (first: {existing[0]}); pass --force "
            "to overwrite"
        )

    records: list[dict[str, Any]] = []
    staging = work_dir / "staging"
    staging.mkdir(parents=True, exist_ok=True)
    for clip in clips:
        source = staging / Path(clip.member).name
        extract_member(archive, clip.member, source)
        target = targets[clip.clip_id]
        transcoder(source, target, ffmpeg=tools.ffmpeg, runner=runner)
        info = measure(target)
        duration_s = verify_audio(target, expected_duration_ms=clip.duration_ms, info=info)
        records.append(
            build_record(
                clip=clip,
                audio_path=target.relative_to(out_dir).as_posix(),
                audio_sha256=sha256_file(target),
                audio_bytes=info.size_bytes,
                duration_s=duration_s,
            )
        )
        source.unlink(missing_ok=True)

    manifest_text = render_manifest(records)
    manifest_path.write_text(manifest_text, encoding="utf-8")
    summary = build_summary(
        records,
        archive_sha256=archive_sha,
        archive_bytes=archive.stat().st_size,
        tool_meta=versions,
        command=command,
        manifest_name=manifest_path.name,
        manifest_sha256=hashlib.sha256(manifest_text.encode("utf-8")).hexdigest(),
        now=now,
    )
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _render_command(args: argparse.Namespace) -> str:
    parts = [
        "python",
        "tools/datasets/build_natural_tech.py",
        "--out",
        str(args.out),
        "--manifest",
        str(args.manifest),
        "--summary",
        str(args.summary),
    ]
    if args.archive is not None:
        parts.extend(["--archive", str(args.archive)])
    if args.force:
        parts.append("--force")
    return shlex.join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="output directory (clips/...)")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="manifest path (default: <out>/natural_tech_manifest.jsonl)",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="summary path (default: <out>/natural_tech_summary.json)",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="use a local copy of the pinned tar instead of downloading it",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the curation only")
    parser.add_argument("--force", action="store_true", help="overwrite existing clips")
    args = parser.parse_args(argv)

    args.manifest = args.manifest or args.out / "natural_tech_manifest.jsonl"
    args.summary = args.summary or args.out / "natural_tech_summary.json"
    command = _render_command(args)

    try:
        summary = build(
            out_dir=args.out,
            manifest_path=args.manifest,
            summary_path=args.summary,
            archive=args.archive,
            curation=CURATION,
            force=args.force,
            dry_run=args.dry_run,
            command=command,
        )
    except NaturalTechError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    print(f"wrote {summary['clips']} clips to {args.out / 'clips'}")
    print(f"manifest: {args.manifest}")
    print(f"summary:  {args.summary}")
    print(
        f"duration_s: min={summary['duration_s']['min']} "
        f"median={summary['duration_s']['median']} max={summary['duration_s']['max']} "
        f"total={summary['duration_s']['total']}"
    )
    print(f"glossary: {summary['glossary_size']} terms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
