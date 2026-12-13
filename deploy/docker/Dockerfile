# syntax=docker/dockerfile:1.7

# Bases pinned by digest (M7.2; runtime moved to Debian 13 in M7.4 after a
# vulnerability audit found the bookworm ffmpeg 5.1 stack had many unfixed
# criticals). Update deliberately and record why.
ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ARG NODE_IMAGE=node:22-bookworm-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8

# 1. Build the SPA once; Node never reaches the runtime image.
FROM ${NODE_IMAGE} AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/public ./public
COPY web/src ./src
RUN npm run build

# 2. Install the locked runtime and build the wheel with the SPA and migrations.
FROM ${UV_IMAGE} AS uv

FROM ${PYTHON_IMAGE} AS builder
ARG SOURCE_DATE_EPOCH=0
# base (default), silero, diarization or all. Extras add only Python wheels;
# no model weights are ever copied into the image.
ARG VOXMANCER_EXTRAS=base
COPY --from=uv /uv /uvx /bin/
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH}
WORKDIR /build
COPY deploy/requirements/release.lock \
     deploy/requirements/release-silero.lock \
     deploy/requirements/release-diarization.lock \
     deploy/requirements/
RUN uv venv /opt/venv \
 && uv pip install --python /opt/venv/bin/python --require-hashes \
      -r deploy/requirements/release.lock
COPY pyproject.toml README.md LICENSE THIRD_PARTY_NOTICES.md ./
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY --from=web /build/web/dist ./web/dist
RUN uv build --wheel --out-dir /dist \
 && uv pip install --python /opt/venv/bin/python --no-deps /dist/voxmancer-*.whl \
 && case "$VOXMANCER_EXTRAS" in \
      base) ;; \
      silero) uv pip install --python /opt/venv/bin/python --require-hashes \
                -r deploy/requirements/release-silero.lock ;; \
      diarization) uv pip install --python /opt/venv/bin/python --require-hashes \
                -r deploy/requirements/release-diarization.lock ;; \
      all) uv pip install --python /opt/venv/bin/python --require-hashes \
                -r deploy/requirements/release-silero.lock \
                -r deploy/requirements/release-diarization.lock ;; \
      *) echo "voxmancer: VOXMANCER_EXTRAS must be base, silero, diarization or all" >&2; exit 2 ;; \
    esac

# Test-only encoder. BuildKit skips this stage for the runtime image.
FROM ${PYTHON_IMAGE} AS encoder
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg
RUN mkdir /fixtures && cd /fixtures \
 && ffmpeg -v error -f lavfi -i sine=sample_rate=44100:duration=2 -ac 2 tone.wav \
 && for ext in mp3 flac ogg m4a; do ffmpeg -v error -i tone.wav tone.$ext || exit 1; done \
 && ffmpeg -v error -f lavfi -i color=size=32x32:duration=2 -i tone.wav -c:v libx264 -c:a aac tone.mp4 \
 && ffmpeg -v error -f lavfi -i color=size=32x32:duration=2 -i tone.wav -c:v libvpx -c:a libopus tone.webm

FROM scratch AS fixtures
COPY --from=encoder /fixtures/ /

# Build only local audio processing tools. Keep LGPL libraries replaceable.
FROM ${PYTHON_IMAGE} AS media
RUN apt-get update && apt-get install -y --no-install-recommends build-essential nasm xz-utils
ADD --checksum=sha256:d1406dea139dba8b99409d78222272fe25fe30cc5dad7e11c70874f45e4ed17f https://ffmpeg.org/releases/ffmpeg-7.1.6.tar.xz /tmp/ffmpeg.tar.xz
WORKDIR /build/media
RUN tar -xJf /tmp/ffmpeg.tar.xz --strip-components=1 \
 && ./configure --prefix=/usr/local --disable-autodetect --disable-network \
      --disable-static --enable-shared --disable-doc --disable-debug \
      --disable-ffplay --disable-swscale --disable-avdevice --disable-postproc --disable-everything \
      --enable-protocol=file,pipe --enable-muxer=wav --enable-encoder=pcm_s16le \
      --enable-demuxer=wav,mp3,flac,ogg,mov,matroska,aac,aiff,ac3,eac3 \
      --enable-parser=aac,aac_latm,ac3,flac,mpegaudio,opus,vorbis \
      --enable-decoder='pcm_*,adpcm_*,aac,aac_latm,ac3,eac3,alac,flac,mp1,mp2,mp3,mp3float,opus,vorbis' \
      --enable-filter=aresample,aformat,anull \
 && make -j"$(nproc)" \
 && make DESTDIR=/out install \
 && rm -rf /out/usr/local/include /out/usr/local/share /out/usr/local/lib/pkgconfig \
 && install -Dm644 COPYING.LGPLv2.1 /out/usr/local/share/doc/ffmpeg/COPYING.LGPLv2.1 \
 && cp ffbuild/config.sh /out/usr/local/share/doc/ffmpeg/

# 3. Runtime: Python + ffmpeg, no compilers, no Node, non-root, tini as PID 1.
FROM ${PYTHON_IMAGE} AS runtime
ARG SOURCE_REVISION=unknown
LABEL org.opencontainers.image.title="Voxmancer" \
      org.opencontainers.image.description="Self-hosted, privacy-first speech-to-text engine" \
      org.opencontainers.image.version="0.1.0a1" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.revision="${SOURCE_REVISION}"

COPY --from=media /out/usr/local/ /usr/local/
RUN ldconfig \
 && apt-get update \
 && apt-get install -y --no-install-recommends tini \
 && apt-get -y upgrade \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 voxmancer \
 && useradd --uid 10001 --gid 10001 --no-create-home \
      --home-dir /nonexistent --shell /usr/sbin/nologin voxmancer \
 && mkdir -p /data /models /opt/crispasr \
 && chown 10001:10001 /data

COPY --from=builder /opt/venv /opt/venv
COPY deploy/docker/entrypoint.sh /usr/local/bin/voxmancer-entrypoint
RUN chmod 0755 /usr/local/bin/voxmancer-entrypoint

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VOXMANCER_DATA_DIR=/data \
    VOXMANCER_HOST=0.0.0.0 \
    VOXMANCER_PORT=8080

WORKDIR /app
USER 10001:10001
EXPOSE 8080
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('VOXMANCER_PORT','8080') + '/health', timeout=3)"

ENTRYPOINT ["/usr/bin/tini", "-g", "-e", "143", "--", "/usr/local/bin/voxmancer-entrypoint"]
CMD ["serve"]
