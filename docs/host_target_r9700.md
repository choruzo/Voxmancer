# Target host: Ryzen 9 9900X / 32 GiB / Radeon AI PRO R9700

- **Estado:** procedimiento preparado; **ningún resultado medido en ese host**.
- **Fecha:** 2026-12-11.
- **Relacionado:** `docs/adr/0006-gpu-future.md`, `docs/benchmarks/hosts.md`,
  `tools/bench/host_probe.py`, `tools/bench/target_host_baseline.sh`,
  `tools/bench/m4.py`, `docs/benchmark_protocol.md` v0.2.

## Regla principal

Los números de este host **no se mezclan** con los del host actual
(Ryzen 7 7730U, 11 GiB, CPU-only). Cada ejecución lleva `host_id` en su manifiesto
y su fingerprint. Una GPU detectada no es una aceleración validada: hasta que
M4-B ejecute las pruebas en este host, `gpu_acceleration_validated` es `false`.

## Hardware objetivo

| Componente | Valor |
|---|---|
| CPU | AMD Ryzen 9 9900X (12C/24T, Zen 5) |
| RAM | 32 GiB DDR5 |
| GPU | Radeon AI PRO R9700, 32 GB |
| Sistema | Linux x86-64; versión de kernel y distro a registrar |
| Almacenamiento | suficiente para modelos + corpus temporal (≥ 100 GiB libres recomendados) |

No se asumen cifras de rendimiento. La ventaja de AVX-512, ROCm o Vulkan solo
existe si se mide en este host con este build y este modelo.

## 1. Preparación reproducible

```bash
git clone <repo> Voxmancer
cd Voxmancer
uv venv --python 3.12
uv sync --frozen
sudo apt install ffmpeg        # solo si el propietario lo autoriza
.venv/bin/alembic upgrade head # con VOXMANCER_DATA_DIR apuntando al directorio de datos
```

Comprobar versiones:

```bash
.venv/bin/python -V
ffmpeg -version | head -1
ffprobe -version | head -1
```

## 2. Modelos y hashes

Descargar los GGUF en un directorio fuera del repo y verificar SHA-256 contra
`docs/benchmarks/m4/models_manifest.json`:

```bash
export VOXMANCER_MODELS_DIR="$HOME/models/voxmancer"
sha256sum \
  "$VOXMANCER_MODELS_DIR/cohere-nano/cohere-transcribe-2-nano-q8_0.gguf" \
  "$VOXMANCER_MODELS_DIR/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf" \
  "$VOXMANCER_MODELS_DIR/cohere-2b/cohere-transcribe-2-q4_k.gguf" \
  "$VOXMANCER_MODELS_DIR/cohere-2b/cohere-transcribe-2-q8_0.gguf"
```

Si un hash no coincide, no se ejecuta el benchmark.

## 3. Fingerprint del host

```bash
.venv/bin/python tools/bench/host_probe.py \
  --host-id target-9900x-r9700 --cpu-only \
  --out benchmarks/m4/target-9900x-r9700/host.json
```

Registra CPU, flags AVX-512, RAM, kernel, ffmpeg, commit y presencia de
ROCm/Vulkan (`rocminfo`, `vulkaninfo`, `clinfo`, `nvidia-smi`) sin instalar nada.
Si una herramienta no está, queda `not_installed`, no un cero.

## 4. Baseline CPU-only (obligatorio antes de GPU)

Usar un manifiesto pequeño y reproducible (por ejemplo 10 clips FLEURS y 10
técnicos sintéticos) para comparar con el host actual:

```bash
export VOXMANCER_HOST_ID=target-9900x-r9700
export VOXMANCER_CRISPASR_BIN=/ruta/crispasr
export VOXMANCER_MODELS_DIR="$HOME/models/voxmancer"
export VOXMANCER_MANIFEST=docs/benchmarks/m4/dataset_manifest.jsonl
export VOXMANCER_AUDIO_ROOT=/tmp/opencode/voxmancer-m4/dataset
tools/bench/target_host_baseline.sh
```

El script ejecuta Nano Q8_0 y Q4_K con `--threads 4`, 1 warm-up y 3 repeticiones,
y escribe en `benchmarks/m4/<host_id>/`. No sube ni publica nada.

Criterios para continuar a GPU:

- [ ] El fingerprint existe y el hash de los modelos coincide.
- [ ] La baseline CPU termina sin fallos y con RSS dentro de lo esperado.
- [ ] El binario es el mismo build (o se registra el nuevo SHA-256).
- [ ] Se documenta la diferencia CPU vs host actual sin atribuirla a la GPU.

## 5. AVX-512 y builds optimizados

En el target, comprobar `lscpu`/`/proc/cpuinfo` y registrar:

- `avx512f`, `avx512_bf16`, `avx512_vnni`, `amx_tile` (si existe);
- si el binario de CrispASR fue compilado con esos flags (su `--diagnostics`
  informa compilador y backends);
- misma matriz de clips con el binario actual y, si el propietario autoriza,
  con un build AVX-512. Un build nuevo es un sistema distinto: se etiqueta y no
  se compara como si fuera el mismo.

No se cambia el gobernador, la afinidad, la BIOS ni límites de energía.

## 6. ROCm / Vulkan (solo después de CPU)

1. Registrar `rocminfo`, `vulkaninfo --summary` y `clinfo` en el fingerprint.
2. Comprobar que el backend de CrispASR enumera el dispositivo
   (`--diagnostics`); si no, el resultado es "no disponible", no "lento".
3. Ejecutar la misma matriz de clips y semillas en CPU y GPU.
4. Reportar por separado: calidad (WER/CER/term recall), RTF, wall, RSS/VRAM,
   precisión y versión de driver/runtime.
5. Solo entonces se puede poner `gpu_acceleration_validated: true` para ese
   `host_id`, build, modelo y dispositivo.

Hasta ese momento, M4-B sigue bloqueado y no se escribe ninguna cifra de
aceleración.

## 7. Separación de resultados

- `host_id` obligatorio en cada `manifest.json`/`fingerprint.json`.
- Los ficheros versionados van a `docs/benchmarks/hosts/<host_id>/`; los crudos
  se quedan en `benchmarks/m4/<host_id>/` fuera de Git.
- Prohibido promediar CPU de un host con GPU de otro, o el 7730U con el 9900X.
- Cualquier comparación entre hosts indica CPU, RAM, kernel, build y fecha.

## 8. Pendiente

- El host objetivo no está disponible; no hay mediciones.
- ROCm/Vulkan no se han probado.
- La validación GPU requiere autorización explícita y hardware real.
