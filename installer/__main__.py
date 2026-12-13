"""Run the local setup wizard, or install explicitly from the terminal."""

import argparse
import sys

from .engine import STEPS, Deployment, InstallError, Options, destination
from .server import serve

LABELS = {
    "check": "Comprobando Docker, Compose y el puerto",
    "engine": "Descargando y verificando CrispASR",
    "model": "Descargando y verificando Cohere Transcribe 2 Nano",
    "build": "Construyendo la imagen Docker",
    "database": "Preparando la base de datos",
    "start": "Arrancando Voxmancer y comprobando /ready",
    "key": "Creando la clave de acceso",
}


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="install.cmd" if sys.platform == "win32" else "./install.sh",
        description="Voxmancer · Instalación local con Docker",
    )
    parser.add_argument("--cli", action="store_true", help="instalar directamente sin navegador")
    parser.add_argument("--no-browser", action="store_true", help="mostrar el enlace sin abrirlo")
    parser.add_argument(
        "--port", type=int, default=8080, help="puerto local entre 1024 y 65535 (8080)"
    )
    parser.add_argument("--threads", type=int, default=4, help="hilos del motor entre 1 y 8 (4)")
    parser.add_argument("--model", choices=["q4_k", "q8_0"], default="q4_k")
    args = parser.parse_args()
    deployment = Deployment(destination())
    last = ""

    def report(step: str, progress: int) -> None:
        nonlocal last
        message = f"[{STEPS.index(step) + 1}/{len(STEPS)}] {LABELS[step]}"
        if progress >= 10 and step in ("engine", "model"):
            message += f" · {progress // 10 * 10}%"
        if message != last:
            print(message, flush=True)
            last = message

    try:
        options = Options(port=args.port, threads=args.threads, model=args.model)
        if not args.cli:
            serve(deployment, options, not args.no_browser)
            return 0
        key = deployment.install(options, report)
    except InstallError as exc:
        hints = {
            "docker_unavailable": "Arranca Docker y comprueba el acceso al motor local.",
            "compose_unavailable": "Se necesita Docker Compose 2.24 o posterior.",
            "unsupported_platform": "Se necesita CPU x64 con AVX2 y contenedores Linux.",
            "port_busy": "Elige un puerto libre con --port.",
            "invalid_settings": "Revisa las opciones con --help.",
            "already_installed": "La carpeta de instalación ya existe. Se ha conservado.",
            "download_failed": "Comprueba la conexión e inténtalo de nuevo.",
            "checksum_mismatch": "Se ha descartado una descarga que no superó la verificación.",
        }
        hint = hints.get(str(exc), "Consulta la sección de errores de docs/installers.md.")
        print(f"Voxmancer · {exc} · {hint}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except OSError:
        print("Voxmancer · io_error", file=sys.stderr)
        return 1
    print(f"http://127.0.0.1:{options.port}/")
    print("Guarda esta clave de administración. Solo se muestra una vez.")
    print(key)
    return 0


if __name__ == "__main__":
    sys.exit(main())
