#!/usr/bin/env python3
"""Build a small **synthetic** Spanish technical evaluation set for M4.3 / Q-14.

Why this exists
---------------
M4 needs a technical-Spanish evaluation set (``docs/m4_plan.md`` §6,
``docs/benchmark_protocol.md`` §4.2), but Q-14 asks for *natural* technical speech
with human-reviewed references, and no such public set exists. This tool builds a
**complement**, not a substitute: 30 clips (15-45 s) spoken by the eSpeak NG
Spanish voice from a fixed, curated script. The script text *is* the reference, so
it is exact and reproducible; the audio is not natural speech and the summary says
so.

What it does
------------
1. A curated pool of 36 Spanish technical scripts (2-4 sentences each) covers
   conversational Spanish, IT terminology, acronyms (API, GPU, CPU, RAM, SQL,
   HTTP), technology names, Linux commands (``systemctl status``,
   ``docker compose up``, ``ffmpeg -i``), IP addresses and version numbers, and
   Spanish/English mixing. Every script declares the ``terms`` it contains; the
   builder fails if a term is not literally present in the normalized reference.
2. ``count`` scripts are selected deterministically: one anchor script per
   required term (so the minimum coverage never depends on the seed) plus the
   remaining slots from a ``random.Random(seed)`` shuffle. Selected scripts keep
   curated order, so clip ids are stable for a given seed.
3. Each script is synthesized with ``espeak-ng`` (fixed voice, rate and pitch) and
   converted with ``ffmpeg`` to 16 kHz mono PCM16 WAV in ``<out>/clips``.
4. Every written file is measured with ``ffprobe``: 16 kHz, mono, pcm_s16le, inside
   15-45 s and within tolerance of the duration estimated from the script, and its
   SHA-256 is computed over the stored bytes.
5. A JSONL manifest (FLEURS-compatible where sensible) and a ``summary.json`` with
   counts, durations, tool versions, the exact command and the limitations list are
   written. The manifest has no timestamp, so rebuilding with the same seed is
   byte-identical; only ``summary.json:generated_at`` changes.

Audio is written outside the repository by default; nothing here copies audio into
Git. No network access, no personal data: every script is invented technical prose.

Usage::

    python tools/datasets/build_synthetic_tech.py \\
      --out /tmp/opencode/voxmancer-m4/tech-synthetic \\
      --manifest docs/benchmarks/m4/synthetic_tech_manifest.jsonl \\
      --summary docs/benchmarks/m4/synthetic_tech_summary.json \\
      --count 30 --seed 20261210

Requirements: ``espeak-ng``, ``ffmpeg`` and ``ffprobe`` on ``PATH`` (or given
explicitly). This tool is *not* a stand-in for the Q-14 natural set and must never
be reported as one (see ``docs/benchmarks/m4/synthetic_tech_README.md``).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT / "tools" / "bench") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "bench"))

from scoring import normalize  # noqa: E402

from voxmancer.audio.probe import probe  # noqa: E402
from voxmancer.models import VoxmancerError  # noqa: E402

SOURCE = "synthetic-espeak-ng"
SOURCE_CONFIG = "es"
SOURCE_SPLIT = "synthetic"
LICENSE = "Generated locally with eSpeak NG (GPLv3 tool); audio not redistributed"
LANGUAGE = "Spanish"
DOMAIN = "tech-synthetic"
VOICE = "es"
RATE_WPM = 150
PITCH = 45
EXPECTED_SAMPLE_RATE_HZ = 16_000
EXPECTED_CHANNELS = 1
EXPECTED_CODEC = "pcm_s16le"
MIN_CLIP_S = 15.0
MAX_CLIP_S = 45.0
MIN_COUNT = 30
DEFAULT_COUNT = 30
DEFAULT_SEED = 20261210
MIN_WORDS = 42
MIN_SENTENCES = 2
MAX_SENTENCES = 4
# Duration bucket thresholds shared with docs/benchmarks/m4/dataset_manifest.jsonl.
SHORT_MAX_S = 8.0
MEDIUM_MAX_S = 15.0
REVIEW = {
    "status": "script-reference",
    "reviewer": None,
    "notes": "TTS script is the ground truth; not natural speech",
}
LIMITATIONS = [
    "Synthetic TTS audio (eSpeak NG): prosody, rhythm and intonation are robotic and "
    "do not represent natural speech.",
    "One fixed voice at a fixed rate and pitch: no gender, accent or regional variation.",
    "No ambient noise, no room reverberation, no overlapping speakers, no disfluencies.",
    "The script is the ground truth; there is no human recording and no second reviewer.",
    "This is not the Q-14 natural technical set and does not resolve it; it is a labelled "
    "complement only and must be reported separately from FLEURS and natural audio.",
    "eSpeak NG pronounces acronyms, commands and English terms as a TTS engine does, not "
    "the way a person would say them.",
    "Audio is not stored in the repository; only hashes, references and metadata are.",
    "30 clips support bootstrap intervals by clip, not conclusions about real accents, "
    "noise or spontaneous speech.",
]

_WORD = re.compile(r"\w+", re.UNICODE)
# A sentence ends in . ! or ? only when followed by whitespace and an uppercase
# start (or the end of the text): dots inside 10.0.0.12 or 2.4.1 are not ends.
_SENTENCE_END = re.compile(r"[.!?]+(?=\s+[A-ZÁÉÍÓÚÑ¿¡]|\s*$)")
_TTS_VERSION = re.compile(r"(\d+\.\d+(?:\.\d+)?)")
_FFMPEG_VERSION = re.compile(r"^ffmpeg version (\S+)")
_FFPROBE_VERSION = re.compile(r"^ffprobe version (\S+)")


class SyntheticTechError(RuntimeError):
    """Raised when the synthetic technical set cannot be built as specified."""


@dataclass(frozen=True)
class Script:
    """One curated TTS script and the technical terms it must contain."""

    script_id: str
    category: str
    text: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class Tools:
    """Absolute paths of the external programs the build needs."""

    espeak: str
    ffmpeg: str
    ffprobe: str


# --------------------------------------------------------------------------- #
# Curated scripts (invented, no private data)
# --------------------------------------------------------------------------- #

SCRIPTS: tuple[Script, ...] = (
    Script(
        script_id="tech-conv-01",
        category="conversational",
        text=(
            "Buenas, ¿me escuchas bien? Hoy quiero contarte cómo montamos el entorno "
            "de desarrollo en el portátil nuevo. Primero instalamos el sistema, luego "
            "configuramos el editor y por último dejamos el repositorio listo para "
            "trabajar. La verdad es que tardamos toda la mañana, pero quedó muy estable."
        ),
        terms=("entorno de desarrollo", "repositorio", "editor", "sistema"),
    ),
    Script(
        script_id="tech-api-02",
        category="it-terminology",
        text=(
            "La documentación de la API está en el repositorio, dentro de la carpeta "
            "de referencia. Cada petición HTTP devuelve un código de estado y un cuerpo "
            "en formato JSON. Si el servidor responde con un error quinientos, revisa "
            "primero los registros y después la configuración del proxy."
        ),
        terms=("api", "http", "json", "servidor", "proxy"),
    ),
    Script(
        script_id="tech-hw-03",
        category="it-terminology",
        text=(
            "El portátil lleva una CPU de ocho núcleos y dieciséis hilos, con "
            "dieciséis gigas de RAM ampliables. La GPU integrada comparte memoria con "
            "el sistema, así que no esperes demasiado en cargas de trabajo pesadas. "
            "Para entrenar modelos pequeños va bien, pero para inferencia en producción "
            "conviene una tarjeta dedicada."
        ),
        terms=("ram", "gpu", "cpu", "núcleos", "inferencia"),
    ),
    Script(
        script_id="tech-sql-04",
        category="it-terminology",
        text=(
            "La consulta SQL tardaba casi un minuto porque faltaba un índice en la "
            "tabla de pedidos. Añadimos el índice sobre la columna de fecha y el plan "
            "de ejecución cambió por completo. Ahora la misma consulta tarda menos de "
            "dos segundos, incluso con la base de datos llena."
        ),
        terms=("sql", "consulta", "índice", "base de datos"),
    ),
    Script(
        script_id="tech-svc-05",
        category="linux-commands",
        text=(
            "Cuando el servicio no arranca, lo primero que hago es ejecutar systemctl "
            "status para ver el estado. Si aparece en rojo, reviso el diario con "
            "journalctl y busco el error real. Casi siempre es una ruta mal escrita en "
            "el fichero de configuración."
        ),
        terms=("systemctl status", "journalctl", "servicio", "configuración"),
    ),
    Script(
        script_id="tech-docker-06",
        category="linux-commands",
        text=(
            "Levantamos todo con docker compose up y en menos de un minuto tenemos la "
            "base de datos, el backend y el frontal funcionando. Si cambio algo en el "
            "código, basta con reconstruir el contenedor correspondiente. Para parar "
            "todo sin borrar los datos, uso docker compose stop."
        ),
        terms=("docker compose up", "docker compose stop", "contenedor", "backend"),
    ),
    Script(
        script_id="tech-ffmpeg-07",
        category="linux-commands",
        text=(
            "Para extraer el audio de un vídeo utilizo ffmpeg con la entrada y la "
            "salida bien definidas. Con el parámetro de frecuencia fuerzo dieciséis "
            "kilohercios y un solo canal, que es lo que necesita el motor de "
            "transcripción. Después compruebo el resultado con ffprobe antes de "
            "pasarlo al siguiente paso."
        ),
        terms=("ffmpeg", "ffprobe", "kilohercios", "canal"),
    ),
    Script(
        script_id="tech-net-08",
        category="network-ip-version",
        text=(
            "El servidor de pruebas está en 10.0.0.12 y escucha en el puerto 8080. "
            "Actualizamos a la versión 2.4.1 la semana pasada y desde entonces no "
            "hemos visto caídas. Si necesitas acceso, pide las credenciales al equipo "
            "de infraestructura."
        ),
        terms=("10.0.0.12", "8080", "2.4.1", "servidor", "infraestructura"),
    ),
    Script(
        script_id="tech-mix-09",
        category="code-mixing",
        text=(
            "En la reunión hablamos del deployment y de los últimos cambios en el "
            "pipeline. El equipo de backend prefiere hacer un rollback rápido antes de "
            "tocar la configuración del cluster. Al final decidimos esperar al feedback "
            "de los usuarios y revisar los logs con calma."
        ),
        terms=("deployment", "pipeline", "backend", "rollback", "cluster", "feedback", "logs"),
    ),
    Script(
        script_id="tech-k8s-10",
        category="technology-names",
        text=(
            "Montamos el cluster de Kubernetes con tres nodos y un balanceador delante. "
            "Postgres guarda los datos principales y Redis se encarga de la caché de "
            "sesiones. Cuando un nodo se cae, el scheduler mueve los pods al resto sin "
            "intervención manual. El despliegue se hace sin cortar el servicio."
        ),
        terms=("kubernetes", "postgres", "redis", "cluster", "pods", "scheduler", "caché"),
    ),
    Script(
        script_id="tech-http-11",
        category="acronyms",
        text=(
            "Todavía usamos HTTP en la red interna, aunque el tráfico externo va "
            "siempre por HTTPS. El certificado TLS se renueva automáticamente cada "
            "noventa días. Si falla la renovación, el balanceador empieza a devolver "
            "errores y los usuarios lo notan enseguida. En local lo dejamos desactivado "
            "para no complicar las pruebas."
        ),
        terms=("http", "https", "tls", "certificado", "balanceador"),
    ),
    Script(
        script_id="tech-ram-12",
        category="it-terminology",
        text=(
            "El proceso consumía toda la RAM disponible y el sistema empezó a usar "
            "swap. Con la herramienta de monitorización vimos que la CPU estaba al "
            "noventa por ciento y que había una fuga de memoria. Reiniciamos el "
            "servicio, aplicamos el parche y el consumo volvió a la normalidad."
        ),
        terms=("ram", "swap", "cpu", "memoria", "parche"),
    ),
    Script(
        script_id="tech-git-13",
        category="linux-commands",
        text=(
            "Antes de subir los cambios, hago un git pull para traer la última versión "
            "de la rama. Luego reviso el diff con calma y separo los commits por tema, "
            "porque así es mucho más fácil revisar. Si hay conflictos, los resuelvo en "
            "local y nunca reescribo el historial de main."
        ),
        terms=("git pull", "git", "diff", "commits", "main", "rama"),
    ),
    Script(
        script_id="tech-backup-14",
        category="it-terminology",
        text=(
            "El backup completo se ejecuta cada noche a las tres y tarda alrededor de "
            "veinte minutos. Guardamos una copia en el servidor secundario y otra en "
            "almacenamiento externo cifrado. La restauración se prueba una vez al mes, "
            "porque un backup que nunca se restaura no sirve de nada."
        ),
        terms=("backup", "restauración", "servidor", "cifrado", "almacenamiento"),
    ),
    Script(
        script_id="tech-tcp-15",
        category="network-ip-version",
        text=(
            "El túnel TCP funcionaba, pero la latencia era altísima por la mañana. Con "
            "un traceroute vimos que el tráfico daba un rodeo por otra región. "
            "Cambiamos la ruta y el tiempo de respuesta bajó de doscientos a treinta "
            "milisegundos. Ahora el equipo de red revisa la ruta cada trimestre."
        ),
        terms=("tcp", "latencia", "traceroute", "milisegundos", "tráfico"),
    ),
    Script(
        script_id="tech-python-16",
        category="linux-commands",
        text=(
            "El entorno virtual se crea con las herramientas habituales de Python y se "
            "activa antes de instalar nada. Fijamos las dependencias en el fichero de "
            "requisitos para que todos usemos la misma versión. Si algo falla, borro el "
            "entorno, lo vuelvo a crear y repito la instalación desde cero."
        ),
        terms=("python", "entorno virtual", "dependencias", "requisitos"),
    ),
    Script(
        script_id="tech-rest-17",
        category="it-terminology",
        text=(
            "La API expone tres recursos principales y todos siguen el estilo REST. "
            "Para crear un usuario hacemos una petición POST con el cuerpo en JSON y "
            "recibimos un doscientos uno. Si el token no es válido, la respuesta es "
            "cuatrocientos uno y el mensaje explica el motivo."
        ),
        terms=("api", "rest", "post", "json", "token", "recursos"),
    ),
    Script(
        script_id="tech-perf-18",
        category="it-terminology",
        text=(
            "La latencia de la aplicación se disparó después del despliegue del "
            "viernes. Las métricas mostraban un pico de CPU en el frontal y muchas "
            "peticiones repetidas a la API. Añadimos caché en el servidor y limitamos "
            "las llamadas, y el percentil noventa y cinco volvió a valores razonables."
        ),
        terms=("latencia", "cpu", "api", "caché", "peticiones", "percentil noventa y cinco"),
    ),
    Script(
        script_id="tech-gpu-19",
        category="it-terminology",
        text=(
            "El modelo corre en la GPU con precisión reducida y consume unos seis "
            "gigas de memoria de vídeo. En la CPU tarda cuatro veces más, aunque la "
            "calidad del texto es la misma. Para lotes grandes la GPU merece la pena; "
            "para una transcripción suelta, ya depende del ruido."
        ),
        terms=("gpu", "cpu", "memoria de vídeo", "modelo", "transcripción"),
    ),
    Script(
        script_id="tech-obs-20",
        category="technology-names",
        text=(
            "Exportamos las métricas con Prometheus y las pintamos en Grafana con "
            "paneles separados por servicio. Las alertas saltan cuando el uso de disco "
            "supera el ochenta por ciento o cuando hay errores repetidos. Preferimos "
            "pocas alertas y bien afinadas a un muro de avisos que nadie mira."
        ),
        terms=("prometheus", "grafana", "métricas", "alertas", "disco"),
    ),
    Script(
        script_id="tech-ssh-21",
        category="linux-commands",
        text=(
            "Me conecto por SSH al servidor y compruebo la versión del sistema antes de "
            "tocar nada. La última actualización incluyó cambios en el kernel y en la "
            "librería de red. Anotamos la versión anterior por si hay que volver atrás "
            "rápido, y así nadie se lleva una sorpresa en mitad de la jornada."
        ),
        terms=("ssh", "servidor", "versión", "kernel", "librería"),
    ),
    Script(
        script_id="tech-support-22",
        category="conversational",
        text=(
            "Un usuario escribió porque la aplicación se cerraba al subir un fichero "
            "grande. Revisamos los logs y encontramos un límite de tamaño mal "
            "configurado en el proxy. Subimos el límite, probamos con un archivo de "
            "doscientos megas y quedó resuelto en la misma tarde."
        ),
        terms=("logs", "proxy", "usuario", "aplicación", "límite"),
    ),
    Script(
        script_id="tech-ws-23",
        category="it-terminology",
        text=(
            "El chat usa WebSocket para recibir mensajes en tiempo real. Cuando la "
            "conexión se cae, el cliente reintenta con un pequeño retraso creciente. En "
            "el servidor limpiamos las sesiones cerradas cada pocos minutos para no "
            "acumular memoria. Así evitamos reconexiones en bucle cuando la red va mal."
        ),
        terms=("websocket", "tiempo real", "cliente", "sesiones", "memoria"),
    ),
    Script(
        script_id="tech-tf-24",
        category="technology-names",
        text=(
            "Toda la infraestructura está descrita como código y se aplica con "
            "Terraform. Antes de cambiar nada, revisamos el plan que muestra exactamente "
            "qué recursos se van a crear o destruir. Si el plan no coincide con lo "
            "esperado, paramos y revisamos la configuración."
        ),
        terms=("infraestructura", "terraform", "plan", "recursos", "configuración"),
    ),
    Script(
        script_id="tech-acro-25",
        category="acronyms",
        text=(
            "El servicio se ejecuta en un contenedor con dos núcleos de CPU y cuatro "
            "gigas de RAM. La API recibe unas cien peticiones por minuto y responde en "
            "menos de cien milisegundos. Cuando la carga se duplica, el orquestador "
            "arranca otra réplica automáticamente."
        ),
        terms=("cpu", "ram", "api", "contenedor", "réplica", "milisegundos"),
    ),
    Script(
        script_id="tech-ver-26",
        category="it-terminology",
        text=(
            "Actualizamos la librería de la versión 2.3 a la 2.5 y aparecieron dos "
            "avisos de compatibilidad. El más importante afecta a la forma de abrir "
            "conexiones a la base de datos. Lo arreglamos en un par de líneas y añadimos "
            "una prueba para que no vuelva a pasar."
        ),
        terms=("librería", "2.5", "base de datos", "compatibilidad", "prueba"),
    ),
    Script(
        script_id="tech-log-27",
        category="linux-commands",
        text=(
            "Para investigar un fallo en producción filtro el log con grep y miro las "
            "últimas líneas con tail. Si el fichero es enorme, uso menos o paso el "
            "resultado a un fichero temporal. Nunca abro el log entero en el editor, "
            "porque el portátil se queda sin memoria."
        ),
        terms=("grep", "tail", "log", "memoria", "fichero"),
    ),
    Script(
        script_id="tech-mix-28",
        category="code-mixing",
        text=(
            "Hicimos un sprint corto para arreglar el onboarding y medir la conversión. "
            "El equipo de producto preparó un dashboard con las métricas clave y "
            "compartió el enlace en el canal. La conclusión fue clara: hay que "
            "simplificar el registro y reducir los pasos."
        ),
        terms=("sprint", "onboarding", "dashboard", "métricas", "conversión"),
    ),
    Script(
        script_id="tech-sec-29",
        category="it-terminology",
        text=(
            "Las claves de la API no se guardan en el repositorio, sino en variables de "
            "entorno del servidor. Rotamos las credenciales cada trimestre y revocamos "
            "las antiguas al momento. Si alguien las publica por error, el sistema de "
            "alertas nos avisa en segundos."
        ),
        terms=("api", "variables de entorno", "credenciales", "repositorio", "alertas"),
    ),
    Script(
        script_id="tech-audio-30",
        category="it-terminology",
        text=(
            "El motor de transcripción acepta audio en formato WAV de dieciséis "
            "kilohercios, un solo canal y dieciséis bits. Antes de procesar comprobamos "
            "la cabecera y la duración con ffprobe. Si el fichero no cumple, lo "
            "rechazamos con un error claro en lugar de intentar convertirlo a ciegas."
        ),
        terms=("wav", "ffprobe", "kilohercios", "transcripción", "canal"),
    ),
    Script(
        script_id="tech-fw-31",
        category="network-ip-version",
        text=(
            "El firewall bloquea por defecto todo el tráfico entrante y solo abre los "
            "puertos necesarios. Las reglas se revisan cada mes y se documentan con el "
            "motivo del cambio. Cuando algo deja de funcionar, el primer sospechoso "
            "suele ser una regla olvidada."
        ),
        terms=("firewall", "puertos", "tráfico", "reglas"),
    ),
    Script(
        script_id="tech-pipe-32",
        category="technology-names",
        text=(
            "El pipeline construye la imagen, ejecuta las pruebas y publica el "
            "contenedor en el registro interno. Si alguna prueba falla, el despliegue "
            "se detiene y nadie llega a producción. Ese control nos ha ahorrado más de "
            "un incidente. El registro guarda las últimas veinte versiones por si hay que "
            "volver."
        ),
        terms=("pipeline", "imagen", "contenedor", "pruebas", "despliegue", "registro"),
    ),
    Script(
        script_id="tech-hw-33",
        category="it-terminology",
        text=(
            "El portátil tiene un procesador de la serie setecientos, dieciséis gigas "
            "de memoria y un disco rápido. Compilamos el proyecto en unos cuarenta "
            "segundos y los tests tardan bastante más. Para trabajar con modelos "
            "grandes, la memoria es el primer cuello de botella."
        ),
        terms=("procesador", "memoria", "disco", "modelos", "tests"),
    ),
    Script(
        script_id="tech-sysd-34",
        category="linux-commands",
        text=(
            "Instalamos el paquete con el gestor de la distribución y recargamos el "
            "demonio de systemd. Después habilitamos el servicio para que arranque solo "
            "tras un reinicio. Si algo va mal, revisamos el estado y los permisos antes "
            "de tocar la configuración. Con eso evitamos que el servicio arranque dos "
            "veces por error."
        ),
        terms=("systemd", "servicio", "paquete", "reinicio", "permisos"),
    ),
    Script(
        script_id="tech-verbs-35",
        category="acronyms",
        text=(
            "El cliente hace un GET para leer el recurso y un PUT para reemplazarlo por "
            "completo. Para cambios parciales usamos PATCH, que es más claro cuando solo "
            "se modifica un campo. La regla es simple: cada verbo debe tener un "
            "significado y no cambiar según el día."
        ),
        terms=("get", "put", "patch", "recurso", "cliente", "verbo"),
    ),
    Script(
        script_id="tech-rocm-36",
        category="technology-names",
        text=(
            "Probamos la GPU con el stack de cómputo abierto y la primera "
            "compilación tardó bastante. Las ejecuciones siguientes fueron mucho más "
            "rápidas porque los kernels quedaron en caché. Aun así, conviene medir el "
            "arranque en frío además del rendimiento en caliente. Esa medición se repite "
            "tres veces para descartar el primer arranque."
        ),
        terms=("gpu", "kernels", "caché", "compilación", "frío"),
    ),
)

# Terms the selected set must always cover, whatever the seed. Each one is
# guaranteed by an "anchor" script that is selected before any seeded filler.
REQUIRED_TERMS: tuple[str, ...] = (
    "api",
    "gpu",
    "cpu",
    "ram",
    "sql",
    "http",
    "systemctl status",
    "docker compose up",
    "ffmpeg",
    "10.0.0.12",
    "2.4.1",
    "deployment",
)


# --------------------------------------------------------------------------- #
# Validation and selection
# --------------------------------------------------------------------------- #


def normalize_reference(text: str) -> str:
    """Normalize a script exactly like the WER scorer does."""
    return normalize(text)


def count_words(text: str) -> int:
    """Count word tokens (letters/digits/underscore runs) in ``text``."""
    return len(_WORD.findall(text))


def count_sentences(text: str) -> int:
    """Count sentence ends without counting dots inside IPs or versions."""
    return len(_SENTENCE_END.findall(text))


def estimate_duration_s(text: str, *, rate_wpm: int = RATE_WPM) -> float:
    """Estimate spoken duration from word count at ``rate_wpm`` plus pauses.

    Calibrated against eSpeak NG at 150 wpm: the estimate is intentionally coarse;
    :func:`duration_tolerance_s` bounds the accepted difference.
    """
    if rate_wpm <= 0:
        raise SyntheticTechError("rate_wpm must be positive")
    words = count_words(text)
    pauses = count_sentences(text) * 0.35
    return words * 60.0 / rate_wpm + pauses


def duration_tolerance_s(estimate_s: float) -> float:
    """Allowed difference between measured and estimated duration."""
    return max(2.0, estimate_s * 0.25)


def duration_bucket(duration_s: float) -> str:
    """Classify a duration like the FLEURS manifest does."""
    if duration_s <= SHORT_MAX_S:
        return "short"
    if duration_s <= MEDIUM_MAX_S:
        return "medium"
    return "long"


def term_present(term: str, normalized_reference: str) -> bool:
    """True when ``term`` appears as a contiguous token sequence in the reference."""
    wanted = normalize_reference(term).split()
    if not wanted:
        return False
    haystack = normalized_reference.split()
    size = len(wanted)
    return any(
        haystack[index : index + size] == wanted for index in range(len(haystack) - size + 1)
    )


def validate_scripts(scripts: Sequence[Script] = SCRIPTS) -> None:
    """Fail when a curated script or its declared terms are inconsistent."""
    if not scripts:
        raise SyntheticTechError("the curated script pool is empty")
    ids: set[str] = set()
    for script in scripts:
        if script.script_id in ids:
            raise SyntheticTechError(f"duplicate script_id: {script.script_id}")
        ids.add(script.script_id)
        if not script.text.strip():
            raise SyntheticTechError(f"{script.script_id}: empty script")
        words = count_words(script.text)
        if words < MIN_WORDS:
            raise SyntheticTechError(
                f"{script.script_id}: {words} words; at least {MIN_WORDS} are needed to "
                f"reach {MIN_CLIP_S:.0f} s at {RATE_WPM} wpm"
            )
        sentences = count_sentences(script.text)
        if not MIN_SENTENCES <= sentences <= MAX_SENTENCES:
            raise SyntheticTechError(
                f"{script.script_id}: {sentences} sentence(s); expected "
                f"{MIN_SENTENCES}-{MAX_SENTENCES}"
            )
        if not script.terms:
            raise SyntheticTechError(f"{script.script_id}: no terms declared")
        reference = normalize_reference(script.text)
        for term in script.terms:
            if not term_present(term, reference):
                raise SyntheticTechError(
                    f"{script.script_id}: declared term {term!r} is not in the reference"
                )


def anchor_indices(scripts: Sequence[Script] = SCRIPTS) -> list[int]:
    """Return the first curated script index that covers each required term."""
    anchors: list[int] = []
    for term in REQUIRED_TERMS:
        for index, script in enumerate(scripts):
            if term in script.terms:
                anchors.append(index)
                break
        else:
            raise SyntheticTechError(f"no curated script declares the required term {term!r}")
    return sorted(set(anchors))


def select_scripts(scripts: Sequence[Script] = SCRIPTS, *, count: int, seed: int) -> list[Script]:
    """Select ``count`` scripts: coverage anchors first, then a seeded fill.

    Anchors are chosen before shuffling so the minimum technical coverage never
    depends on the seed. The returned list keeps curated order, which makes clip
    ids stable for a given seed.
    """
    if count < MIN_COUNT:
        raise SyntheticTechError(f"--count must be >= {MIN_COUNT} (got {count})")
    if count > len(scripts):
        raise SyntheticTechError(f"--count {count} exceeds the {len(scripts)} curated scripts")
    anchors = anchor_indices(scripts)
    if count < len(anchors):
        raise SyntheticTechError(f"--count {count} cannot cover the {len(anchors)} required terms")
    rng = random.Random(seed)
    fillers = [index for index in range(len(scripts)) if index not in set(anchors)]
    rng.shuffle(fillers)
    chosen = set(anchors) | set(fillers[: count - len(anchors)])
    return [script for index, script in enumerate(scripts) if index in chosen]


# --------------------------------------------------------------------------- #
# External tools
# --------------------------------------------------------------------------- #


def ensure_tools(*, which: Callable[[str], str | None] = shutil.which) -> Tools:
    """Resolve ``espeak-ng``, ``ffmpeg`` and ``ffprobe`` or fail with a clear message."""
    resolved: dict[str, str] = {}
    for name in ("espeak-ng", "ffmpeg", "ffprobe"):
        path = which(name)
        if not path:
            raise SyntheticTechError(
                f"{name} not found on PATH; install it (system package) before building "
                "the synthetic set"
            )
        resolved[name] = path
    return Tools(
        espeak=resolved["espeak-ng"], ffmpeg=resolved["ffmpeg"], ffprobe=resolved["ffprobe"]
    )


def tool_versions(tools: Tools) -> dict[str, str]:
    """Read the versions of the three tools; ``unknown`` if they cannot be parsed."""

    def first_line(binary: str, *args: str) -> str:
        completed = _run([binary, *args], timeout_s=30.0)
        lines = completed.stdout.splitlines()
        return lines[0] if lines else ""

    espeak_line = first_line(tools.espeak, "--version")
    ffmpeg_line = first_line(tools.ffmpeg, "-version")
    ffprobe_line = first_line(tools.ffprobe, "-version")
    espeak_match = _TTS_VERSION.search(espeak_line)
    ffmpeg_match = _FFMPEG_VERSION.match(ffmpeg_line)
    ffprobe_match = _FFPROBE_VERSION.match(ffprobe_line)
    return {
        "tts_engine": "espeak-ng",
        "tts_version": espeak_match.group(1) if espeak_match else "unknown",
        "ffmpeg_version": ffmpeg_match.group(1) if ffmpeg_match else "unknown",
        "ffprobe_version": ffprobe_match.group(1) if ffprobe_match else "unknown",
    }


def _run(command: Sequence[str], *, timeout_s: float = 180.0) -> subprocess.CompletedProcess[str]:
    """Run a command, mapping OS errors and timeouts to :class:`SyntheticTechError`."""
    try:
        return subprocess.run(
            list(command), capture_output=True, text=True, timeout=timeout_s, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise SyntheticTechError(f"{command[0]} timed out after {timeout_s:.0f} s") from exc
    except OSError as exc:
        raise SyntheticTechError(f"cannot run {command[0]}: {exc}") from exc


def synthesize(
    text: str,
    *,
    tools: Tools,
    dest: Path,
    work_dir: Path,
    timeout_s: float = 180.0,
) -> None:
    """Render ``text`` with espeak-ng and convert it to 16 kHz mono PCM16 WAV."""
    raw = work_dir / f"{dest.stem}.espeak.wav"
    spoken = _run(
        [
            tools.espeak,
            "-v",
            VOICE,
            "-s",
            str(RATE_WPM),
            "-p",
            str(PITCH),
            "-w",
            str(raw),
            text,
        ],
        timeout_s=timeout_s,
    )
    if spoken.returncode != 0:
        raise SyntheticTechError(
            f"espeak-ng failed (exit {spoken.returncode}): {spoken.stderr.strip()[:400]}"
        )
    converted = _run(
        [
            tools.ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(raw),
            "-ar",
            str(EXPECTED_SAMPLE_RATE_HZ),
            "-ac",
            str(EXPECTED_CHANNELS),
            "-c:a",
            EXPECTED_CODEC,
            str(dest),
        ],
        timeout_s=timeout_s,
    )
    if converted.returncode != 0:
        raise SyntheticTechError(
            f"ffmpeg failed (exit {converted.returncode}): {converted.stderr.strip()[:400]}"
        )
    raw.unlink(missing_ok=True)


def sha256_file(path: Path) -> str:
    """Return the SHA-256 of ``path``, read in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_clip(path: Path, *, text: str) -> tuple[float, int]:
    """Check a written clip with ffprobe; return ``(duration_s, size_bytes)``."""
    try:
        measured = probe(path)
    except VoxmancerError as exc:
        message = getattr(exc, "message", str(exc))
        raise SyntheticTechError(f"ffprobe rejected {path}: {message}") from exc

    if measured.sample_rate != EXPECTED_SAMPLE_RATE_HZ:
        raise SyntheticTechError(f"{path}: {measured.sample_rate} Hz, expected 16000 Hz")
    if measured.channels != EXPECTED_CHANNELS:
        raise SyntheticTechError(f"{path}: {measured.channels} channel(s), expected mono")
    if measured.codec_name != EXPECTED_CODEC:
        raise SyntheticTechError(f"{path}: codec {measured.codec_name}, expected {EXPECTED_CODEC}")
    if not MIN_CLIP_S <= measured.duration_s <= MAX_CLIP_S:
        raise SyntheticTechError(
            f"{path}: {measured.duration_s:.2f} s is outside the {MIN_CLIP_S:.0f}-"
            f"{MAX_CLIP_S:.0f} s range; adjust the script"
        )
    estimate = estimate_duration_s(text)
    tolerance = duration_tolerance_s(estimate)
    if abs(measured.duration_s - estimate) > tolerance:
        raise SyntheticTechError(
            f"{path}: measured {measured.duration_s:.2f} s differs from the script "
            f"estimate {estimate:.2f} s by more than {tolerance:.2f} s"
        )
    return measured.duration_s, measured.size_bytes


# --------------------------------------------------------------------------- #
# Manifest and summary
# --------------------------------------------------------------------------- #


def build_record(
    *,
    clip_id: str,
    script: Script,
    audio_path: str,
    audio_sha256: str,
    audio_bytes: int,
    duration_s: float,
    tool_meta: Mapping[str, str],
) -> dict[str, Any]:
    """Build one manifest row; pure apart from the normalization call."""
    return {
        "clip_id": clip_id,
        "source": SOURCE,
        "source_config": SOURCE_CONFIG,
        "source_split": SOURCE_SPLIT,
        "script_id": script.script_id,
        "category": script.category,
        "license": LICENSE,
        "audio_path": audio_path,
        "audio_sha256": audio_sha256,
        "audio_bytes": audio_bytes,
        "duration_s": round(duration_s, 3),
        "duration_bucket": duration_bucket(duration_s),
        "sample_rate_hz": EXPECTED_SAMPLE_RATE_HZ,
        "channels": EXPECTED_CHANNELS,
        "codec": EXPECTED_CODEC,
        "bits_per_sample": 16,
        "reference": normalize_reference(script.text),
        "reference_raw": script.text,
        "gender": "unknown",
        "language": LANGUAGE,
        "domain": DOMAIN,
        "synthetic": True,
        "terms": list(script.terms),
        "review": dict(REVIEW),
        "tts": {
            "engine": tool_meta.get("tts_engine", "espeak-ng"),
            "version": tool_meta.get("tts_version", "unknown"),
            "voice": VOICE,
            "rate_wpm": RATE_WPM,
            "pitch": PITCH,
        },
    }


def render_manifest(records: Sequence[Mapping[str, Any]]) -> str:
    """Serialize manifest rows as JSONL (deterministic field order, UTF-8)."""
    return "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)


def build_summary(
    records: Sequence[Mapping[str, Any]],
    *,
    requested_count: int,
    seed: int,
    command: str,
    tool_meta: Mapping[str, str],
    manifest_name: str,
    manifest_sha256: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Build the summary document; ``now`` is injectable so tests can freeze it."""
    durations = [float(record["duration_s"]) for record in records]
    categories: dict[str, int] = {}
    buckets: dict[str, int] = {}
    glossary: set[str] = set()
    for record in records:
        category = str(record["category"])
        categories[category] = categories.get(category, 0) + 1
        bucket = str(record["duration_bucket"])
        buckets[bucket] = buckets.get(bucket, 0) + 1
        glossary.update(str(term) for term in record["terms"])
    return {
        "dataset": "voxmancer-tech-es-synthetic",
        "generated_at": now().isoformat(timespec="seconds"),
        "synthetic": True,
        "source": {
            "name": SOURCE,
            "config": SOURCE_CONFIG,
            "split": SOURCE_SPLIT,
            "language": "es",
            "license": LICENSE,
            "audio_stored_in_repo": False,
        },
        "tool": dict(tool_meta),
        "selection": {
            "requested_count": requested_count,
            "seed": seed,
            "pool_size": len(SCRIPTS),
            "algorithm": (
                "one anchor script per required term, then random.Random(seed) shuffle "
                "of the remaining scripts; selected scripts keep curated order so clip "
                "ids are stable for a given seed"
            ),
            "clip_id_order": "curated script order",
            "required_terms": list(REQUIRED_TERMS),
        },
        "clips": len(records),
        "categories": categories,
        "duration_buckets": buckets,
        "duration_s": {
            "min": round(min(durations), 3),
            "median": round(statistics.median(durations), 3),
            "max": round(max(durations), 3),
            "total": round(sum(durations), 3),
        },
        "audio_bytes_total": sum(int(record["audio_bytes"]) for record in records),
        "license": LICENSE,
        "manifest": {"file": manifest_name, "sha256": manifest_sha256},
        "glossary": sorted(glossary),
        "glossary_size": len(glossary),
        "command": command,
        "limitations": list(LIMITATIONS),
        "notes": [
            "Synthetic complement for M4.3/Q-14; it does not replace natural technical audio.",
            "References are the TTS scripts themselves (exact ground truth, no human reviewer).",
            "Audio is not stored in the repository; only hashes, references and metadata are.",
        ],
    }


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #


def build(
    *,
    out_dir: Path,
    manifest_path: Path,
    summary_path: Path,
    count: int = DEFAULT_COUNT,
    seed: int = DEFAULT_SEED,
    command: str = "",
    force: bool = False,
    dry_run: bool = False,
    which: Callable[[str], str | None] = shutil.which,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    scripts: Sequence[Script] = SCRIPTS,
) -> dict[str, Any]:
    """Select scripts and build the set, or preview it when ``dry_run`` is set."""
    validate_scripts(scripts)
    selected = select_scripts(scripts, count=count, seed=seed)

    if dry_run:
        return _preview(selected, count=count, seed=seed)

    tools = ensure_tools(which=which)
    tool_meta = tool_versions(tools)

    clips_dir = out_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)

    targets = {
        script.script_id: clips_dir / f"tech-syn-{position:04d}.wav"
        for position, script in enumerate(selected, start=1)
    }
    existing = sorted(str(path) for path in targets.values() if path.exists())
    if existing and not force:
        raise SyntheticTechError(
            f"{len(existing)} clip(s) already exist (first: {existing[0]}); pass --force "
            "to overwrite"
        )

    records: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="voxmancer-tts-", dir=out_dir) as scratch:
        work_dir = Path(scratch)
        for position, script in enumerate(selected, start=1):
            clip_id = f"tech-syn-{position:04d}"
            target = targets[script.script_id]
            synthesize(script.text, tools=tools, dest=target, work_dir=work_dir)
            duration_s, size_bytes = verify_clip(target, text=script.text)
            try:
                audio_path = target.relative_to(manifest_path.parent).as_posix()
            except ValueError:
                audio_path = target.relative_to(out_dir).as_posix()
            records.append(
                build_record(
                    clip_id=clip_id,
                    script=script,
                    audio_path=audio_path,
                    audio_sha256=sha256_file(target),
                    audio_bytes=size_bytes,
                    duration_s=duration_s,
                    tool_meta=tool_meta,
                )
            )

    manifest_text = render_manifest(records)
    manifest_path.write_text(manifest_text, encoding="utf-8")
    summary = build_summary(
        records,
        requested_count=count,
        seed=seed,
        command=command,
        tool_meta=tool_meta,
        manifest_name=manifest_path.name,
        manifest_sha256=hashlib.sha256(manifest_text.encode("utf-8")).hexdigest(),
        now=now,
    )
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def _preview(selected: Sequence[Script], *, count: int, seed: int) -> dict[str, Any]:
    estimates = [estimate_duration_s(script.text) for script in selected]
    return {
        "dry_run": True,
        "count": len(selected),
        "requested_count": count,
        "seed": seed,
        "pool_size": len(SCRIPTS),
        "duration_s_estimate": {
            "min": round(min(estimates), 2),
            "median": round(statistics.median(estimates), 2),
            "max": round(max(estimates), 2),
            "total": round(sum(estimates), 2),
        },
        "scripts": [
            {
                "position": position,
                "clip_id": f"tech-syn-{position:04d}",
                "script_id": script.script_id,
                "category": script.category,
                "words": count_words(script.text),
                "estimated_duration_s": round(estimate_duration_s(script.text), 2),
                "terms": list(script.terms),
            }
            for position, script in enumerate(selected, start=1)
        ],
    }


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _count_arg(value: str) -> int:
    try:
        count = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid count: {value!r}") from exc
    if count < MIN_COUNT:
        raise argparse.ArgumentTypeError(f"count must be >= {MIN_COUNT} (got {count})")
    return count


def _render_command(args: argparse.Namespace) -> str:
    parts = [
        "python",
        "tools/datasets/build_synthetic_tech.py",
        "--out",
        str(args.out),
        "--manifest",
        str(args.manifest),
        "--summary",
        str(args.summary),
        "--count",
        str(args.count),
        "--seed",
        str(args.seed),
    ]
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
        help="manifest path (default: <out>/tech_synthetic_manifest.jsonl)",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="summary path (default: <out>/tech_synthetic_summary.json)",
    )
    parser.add_argument("--count", type=_count_arg, default=DEFAULT_COUNT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--dry-run", action="store_true", help="print the selection only")
    parser.add_argument("--force", action="store_true", help="overwrite existing clips")
    args = parser.parse_args(argv)

    args.manifest = args.manifest or args.out / "tech_synthetic_manifest.jsonl"
    args.summary = args.summary or args.out / "tech_synthetic_summary.json"
    command = _render_command(args)

    try:
        summary = build(
            out_dir=args.out,
            manifest_path=args.manifest,
            summary_path=args.summary,
            count=args.count,
            seed=args.seed,
            command=command,
            force=args.force,
            dry_run=args.dry_run,
        )
    except SyntheticTechError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.dry_run:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0

    print(f"wrote {summary['clips']} clips to {args.out / 'clips'}")
    print(f"manifest: {args.manifest}")
    print(f"summary:  {args.summary}")
    print(
        f"duration_s: min={summary['duration_s']['min']} median={summary['duration_s']['median']} "
        f"max={summary['duration_s']['max']} total={summary['duration_s']['total']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
