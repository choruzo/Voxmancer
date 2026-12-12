#!/bin/sh
# Container entrypoint: verify the external engine, then exec the CLI.
#
# The image never ships model weights or the CrispASR binary. When the engine is
# enabled, fail fast with an actionable message instead of starting a server
# that cannot transcribe. tini stays PID 1 and reaps ffmpeg/crispasr children.
set -eu

if [ "${VOXMANCER_ENGINE:-fake}" = "crispasr-cli" ]; then
    bin=${VOXMANCER_CRISPASR_BIN:-}
    model=${VOXMANCER_CRISPASR_MODEL:-}
    if [ -z "$bin" ] || [ ! -x "$bin" ]; then
        echo "voxmancer: VOXMANCER_CRISPASR_BIN is missing or not executable: ${bin:-<unset>}" >&2
        echo "voxmancer: mount a compatible CrispASR directory at /opt/crispasr (read-only)" >&2
        exit 64
    fi
    if [ -z "$model" ] || [ ! -r "$model" ]; then
        echo "voxmancer: VOXMANCER_CRISPASR_MODEL is missing or unreadable: ${model:-<unset>}" >&2
        echo "voxmancer: mount the model directory at /models (read-only)" >&2
        exit 64
    fi
    version=$("$bin" --version 2>&1 | sed -n 's/.*version *: *\([^ ]*\).*/\1/p' | head -n 1)
    if [ -z "$version" ]; then
        echo "voxmancer: ${bin} failed to run; wrong architecture or missing shared libraries" >&2
        exit 64
    fi
    sum=$(sha256sum "$bin" | cut -d' ' -f1)
    echo "voxmancer: crispasr ${version} sha256 ${sum}" >&2
fi

exec voxmancer "$@"
