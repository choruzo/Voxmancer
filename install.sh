#!/bin/sh
# A checkout and the extracted Linux package already contain the assistant.
# When read from stdin, never import code from the caller's working directory.
set -eu
unset CDPATH

voxmancer_fetch_source() {
    revision=7f69838f2c5a13426e260d6547d1203c1c522f5e
    digest=09d295337d3a2fd8731c17744fc656b50562dd4cb3f2f23f8d1ef89ae8e937d2
    echo "Descargando Voxmancer para Linux..." >&2
    curl -q -fsSL --proto '=https' --max-time 300 -o "$work/source.tar.gz" \
        "https://codeload.github.com/choruzo/Voxmancer/tar.gz/$revision"
    mkdir "$work/source"
    cd "$work/source"
    tar -xzf "$work/source.tar.gz" --strip-components=1 --no-same-owner --exclude='*/install.cmd'
    # GitHub may repack archives. Hash the sorted files, independent of tar
    # timestamps and the Windows launcher's platform-specific line endings.
    if [ -n "$(find . ! -type d ! -type f -print -quit)" ]; then
        echo "El paquete contiene entradas inesperadas." >&2
        exit 1
    fi
    find . -type f -print0 > "$work/paths"
    LC_ALL=C sort -z "$work/paths" > "$work/sorted"
    xargs -0 sha256sum < "$work/sorted" > "$work/files"
    if ! printf '%s  %s\n' "$digest" "$work/files" | sha256sum -c --status -; then
        echo "La verificación SHA-256 de Voxmancer ha fallado." >&2
        exit 1
    fi
}

voxmancer_install() {
    if [ "$(uname -sm)" != "Linux x86_64" ]; then
        echo "Se necesita Linux x86_64." >&2
        exit 1
    fi
    work=$(mktemp -d)
    work=$(cd "$work" && pwd -P)
    trap 'rm -rf -- "$work"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM HUP

    case "$0" in
        */install.sh|install.sh)
            dir=$(dirname "$0")
            if [ -f "$dir/installer/__main__.py" ] && [ -f "$dir/compose.yaml" ]; then
                cd "$dir"
            else
                voxmancer_fetch_source
            fi
            ;;
        *) voxmancer_fetch_source ;;
    esac

    if command -v python3 >/dev/null && python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
        python3 -E -s -B -m installer "$@"
        return
    fi
    echo "Descargando Python 3.12.16 temporal para el asistente..." >&2
    curl -q -fsSL --proto '=https' --max-time 300 -o "$work/python.tar.gz" \
        'https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%2B20261201-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz'
    echo "9c494efad4224aa6f6ed2e0083ff26abd2a743c6698451fd99758974b453a617  $work/python.tar.gz" | sha256sum -c -
    tar -xzf "$work/python.tar.gz" -C "$work"
    "$work/python/bin/python3.12" -E -s -B -m installer "$@"
}

# Keep the call last so a truncated transfer cannot start a partial installer.
voxmancer_install "$@" </dev/null
