#!/bin/sh
# Start from an extracted installer or a local checkout, without root.
set -eu
cd "$(dirname "$0")"
if command -v python3 >/dev/null && python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    exec python3 -E -s -B -m installer "$@"
fi
if [ "$(uname -sm)" != "Linux x86_64" ]; then
    echo "Se necesita Linux x86_64." >&2
    exit 1
fi
echo "Descargando Python 3.12.16 temporal para el asistente..."
runtime=$(mktemp -d)
trap 'rm -rf -- "$runtime"' EXIT
curl -fLSs --proto '=https' --max-time 300 -o "$runtime/python.tar.gz" \
    'https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%2B20261201-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz'
echo "9c494efad4224aa6f6ed2e0083ff26abd2a743c6698451fd99758974b453a617  $runtime/python.tar.gz" | sha256sum -c -
tar -xzf "$runtime/python.tar.gz" -C "$runtime"
"$runtime/python/bin/python3.12" -E -s -B -m installer "$@"
