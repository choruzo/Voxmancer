#!/bin/sh
# Container entrypoint: verify the external engine, then exec the CLI.
#
# The image never ships model weights or the CrispASR binary. When the engine is
# enabled, fail fast with an actionable message instead of starting a server
# that cannot transcribe. tini stays PID 1 and reaps ffmpeg/crispasr children.
set -eu

engine=${VOXMANCER_ENGINE:-fake}
if [ "$engine" = "crispasr-cli" ] || [ "$engine" = "crispasr-server" ]; then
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
    # Verify provenance before executing anything, including --version. A
    # wrong or unverified binary must never run.
    sum=$(sha256sum "$bin" | cut -d' ' -f1)
    expected=${VOXMANCER_CRISPASR_SHA256:-}
    if [ -n "$expected" ] && [ "$sum" != "$expected" ]; then
        echo "voxmancer: CrispASR binary hash mismatch" >&2
        echo "voxmancer: expected $expected" >&2
        echo "voxmancer: actual   $sum" >&2
        exit 65
    fi
    version=$("$bin" --version 2>&1 | sed -n 's/.*version *: *\([^ ]*\).*/\1/p' | head -n 1)
    if [ -z "$version" ]; then
        echo "voxmancer: ${bin} failed to run; wrong architecture or missing shared libraries" >&2
        exit 64
    fi
    echo "voxmancer: crispasr ${version} sha256 ${sum}" >&2
    # The model can be several GiB. Hash it only when the operator pins an
    # expected value; a hash printed at startup is logging, not provenance.
    model_expected=${VOXMANCER_CRISPASR_MODEL_SHA256:-}
    if [ -n "$model_expected" ]; then
        model_sum=$(sha256sum "$model" | cut -d' ' -f1)
        if [ "$model_sum" != "$model_expected" ]; then
            echo "voxmancer: model hash mismatch" >&2
            echo "voxmancer: expected $model_expected" >&2
            echo "voxmancer: actual   $model_sum" >&2
            exit 65
        fi
        echo "voxmancer: model sha256 ${model_sum}" >&2
    fi
fi

exec voxmancer "$@"
