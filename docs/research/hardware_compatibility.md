# Investigación: compatibilidad de hardware

Consultado: **2026-12-08**. Este documento separa lo que está documentado por el
fabricante o el proyecto upstream de lo que **hemos medido nosotros**. A día de hoy no
hay mediciones propias: todo lo marcado `V`/`E` debe validarse en M1.

Leyenda: `C` confirmado en fuente primaria, `V` validado externamente, `E`
experimental, `P` pendiente, `N` no soportado.

## 0. Host de ejecución actual vs host objetivo

**La R9700 es hardware futuro y no está instalada.** El host donde se ejecuta M1 a
2026-12-08 es distinto del host objetivo:

| Componente | Host actual (M1) | Host objetivo (futuro) |
|---|---|---|
| CPU | AMD Ryzen 7 7730U, 8C/16T, Zen 3, AVX2 (sin AVX-512) | Ryzen 9 9900X, 12C/24T, Zen 5, AVX-512 |
| RAM | 11 GiB | 32 GB DDR5 |
| GPU | Radeon integrada Barceló; sin GPU discreta, sin ROCm | R9700 32 GB + Intel Arc Pro B50 16 GB |
| Uso GPU | No disponible | Compartida con otros servicios |

Consecuencias:

- M1 se ejecuta **solo en CPU**. Cualquier cifra de este host es una cota inferior
  orientativa, no el rendimiento del host objetivo.
- La evaluación ROCm/vLLM y Vulkan queda **diferida** hasta que la R9700 esté
  disponible. No se puede validar el hardware futuro desde este equipo.
- Las metas numéricas de `docs/requirements.md` (RTF, RSS, VRAM) se refieren al host
  objetivo y se validan cuando exista.

## 1. Host objetivo (futuro)

| Componente | Especificación | Relevancia |
|---|---|---|
| CPU | AMD Ryzen 9 9900X, 12 núcleos / 24 hilos, Zen 5, AVX-512 | Motor CPU permanente; oneDNN/MKL y ggml se benefician de AVX-512 |
| RAM | 32 GB DDR5 | Limita el 2B en CPU con libtorch (~13 GB) y la concurrencia de modelos |
| GPU 1 | AMD Radeon AI PRO R9700, 32 GB GDDR6, 640 GB/s, 300 W, PCIe 5.0 x16 | Calidad/throughput; ROCm o Vulkan |
| GPU 2 | Intel Arc Pro B50, 16 GB GDDR6, 224 GB/s, 70 W, PCIe 5.0 x8, sin conector auxiliar | Alternativa de bajo consumo; Vulkan/SYCL |
| SO | Linux Ubuntu | ROCm oficial soporta Ubuntu 24.04/22.04; oneAPI soporta Ubuntu 24.04/26.04 |
| Observabilidad | Prometheus + Grafana | Métricas del servicio; no de los motores por defecto |

Las GPUs **no** están dedicadas a Voxmancer. El diseño debe asumir contención de VRAM,
cómputo y ancho de banda.

## 2. AMD Radeon AI PRO R9700 (hardware futuro)

> **Disponibilidad:** planificada, no instalada a 2026-12-08. Los datos siguientes son
> de AMD y de terceros; no hay validación local.

Datos de AMD:

- RDNA 4, `gfx1201`, 64 CUs, 4096 stream processors, 128 AI accelerators.
- 32 GB GDDR6, bus de 256 bits, 64 MB Infinity Cache, 640 GB/s, ECC (solo Linux).
- 300 W TBP, conector 12V-2x6, PSU mínima recomendada 750 W.
- FP16 matricial 191 TFLOPS (383 con sparsity); FP8 383 TFLOPS; INT8 383 TOPS.
- PCIe 5.0 x16.

Software:

- ROCm lista oficialmente la R9700 (`gfx1201`) como soportada en Ubuntu 24.04/22.04 y
  RHEL 10.x/9.x. La guía de AMD para la R9700 menciona ROCm 7.1.1 + PyTorch nightly;
  las matrices más recientes listan ROCm 10.x con PyTorch 2.14/2.15 y vLLM 0.29–0.32.
  Estado: `C`.
- vLLM soporta ROCm ≥ 6.3 y nombra explícitamente `gfx1200/gfx1201` (RX 9000). Los
  wheels ROCm requieren Python 3.14 en las versiones actuales; el contenedor
  `vllm/vllm-openai-rocm` evita gestionar esa combinación a mano. Estado: `C` para
  vLLM genérico; `E` para Cohere ASR v2 (ver §5).
- Vulkan: la R9700 expone Vulkan; los builds `-vulkan` de CrispASR son cross-vendor.
  Estado: `E` para esta arquitectura.
- HIP: CrispASR publica tarballs `-hip`, pero `COHERE_DEVICE` solo acepta
  `cpu|cuda|metal|vulkan`. Un build HIP podría funcionar por el backend genérico, sin
  validación publicada. Estado: `P`.

## 3. Intel Arc Pro B50

> **Disponibilidad:** no presente en el host de ejecución a 2026-12-08. Estado de
> soporte documentado, sin validación local.

Datos de Intel:

- Xe2 (Battlemage), TSMC N5, 16 Xe-cores, 128 XMX engines, 16 ray tracing units.
- 16 GB GDDR6, bus de 128 bits, 224 GB/s, ECC.
- 70 W TBP, **sin conector de alimentación** (solo slot), PCIe 5.0 x8.
- 10,65 TFLOPS FP32, 170 TOPS INT8.
- Vulkan 1.4, OpenCL 3.0, oneAPI, OpenVINO, IPEX.

Software:

- PyTorch XPU: Intel valida Arc Pro B50/B60/B65/B70 con Ubuntu 24.04/26.04 y drivers
  recientes (Level Zero, IGC, ocloc). Estado: `C`.
- llama.cpp/ggml SYCL: soporta Arc B-Series (B580 verificado por Intel); la B50
  aparece en guías de terceros con SYCL y Vulkan. Estado: `V`/`E`.
- Vulkan: soportado por el hardware; CrispASR es cross-vendor. Estado: `E` para
  `cohere_v2`.
- vLLM XPU: existe backend y contenedor `vllm/vllm-openai-xpu`, pero está descrito como
  soporte "básico" y hay reportes de terceros de que no arranca en B50. No hay
  validación de Cohere ASR v2. Estado: `P`/`N` para el MVP.
- 16 GB limitan el 2B en GPU: los pesos bf16 son 4,3 GB, pero quedan activaciones,
  caché y overhead del runtime. Es viable en teoría; hay que medir.

## 4. Matriz modelo × motor × dispositivo

> **Disponibilidad (2026-12-08):** la R9700 y la B50 no están en el host de ejecución.
> Los estados de esta matriz describen soporte documentado y evidencia externa; **no**
> una validación local. Se actualizarán cuando el hardware esté disponible.

`2B` = Cohere Transcribe 2.0; `N` = Nano. "Referencia" = hardware NVIDIA usado por los
autores, no parte del host.

| Modelo | Motor | Dispositivo | Estado | Evidencia / qué falta |
|---|---|---|---|---|
| 2B, N | CrispASR | CPU 9900X | `V` | El autor publica CPU (4 hilos, VPS) y Metal/CUDA; falta medir en Zen 5 con 12 núcleos. |
| 2B, N | CrispASR | R9700 Vulkan | `E` | Build Vulkan documentado; `COHERE_DEVICE=vulkan`; sin benchmark de esta arquitectura. |
| 2B, N | CrispASR | R9700 HIP | `P` | Tarball HIP existe; `COHERE_DEVICE` no lista `hip`; sin validación. |
| 2B, N | CrispASR | B50 Vulkan | `E` | Vulkan cross-vendor; sin validación en Xe2. |
| 2B, N | CrispASR | B50 SYCL | `P` | ggml SYCL soporta Arc; falta build y validación de `cohere_v2`. |
| 2B, N | vLLM | R9700 ROCm | `E` | vLLM soporta gfx1201; la imagen/flags de Cohere son CUDA; falta probar. |
| 2B, N | vLLM | B50 XPU | `P` | Backend XPU "básico"; reportes de fallo de arranque en B50; sin validación. |
| 2B, N | vLLM | NVIDIA (H100/H200) | `C` | Documentado y medido por Cohere. Fuera del host. |
| 2B, N | transformers | CPU 9900X | `E` | PyTorch CPU funciona; rendimiento y RSS sin medir. |
| 2B, N | transformers | R9700 ROCm | `E` | PyTorch ROCm soporta gfx1201; falta validar el modelo y los timestamps. |
| 2B, N | transformers | B50 XPU | `P` | PyTorch XPU soporta B50; falta validar `cohere_asr_v2` y `torchaudio` en XPU. |
| 2B, N | Rust port | CPU 9900X | `V` | Paridad y rendimiento publicados en M4 Pro/Docker; falta medir aquí. |
| 2B, N | Rust port | GPU | `N` | Solo CPU (libtorch) en Linux; MLX es Apple. |
| 2B, N | fast-gpu-asr | NVIDIA | `C` | Solo NVIDIA; fuera del host. |
| 2B, N | mlx-audio | Apple | `N` | Fuera del objetivo. |
| 2B, N | llama.cpp/whisper.cpp | cualquiera | `N` | No implementan esta arquitectura. |

### 4.1. Qué haría falta para subir cada `E`/`P`

| Caso | Prueba mínima |
|---|---|
| CrispASR Vulkan (R9700/B50) | `crispasr --list-devices`/`COHERE_DEVICE=vulkan`, transcribir 25 s y comparar texto/tiempos con CPU; medir VRAM y RTF. |
| CrispASR HIP (R9700) | Build HIP, comprobar que el backend se inicializa y que `cohere_v2` no cae a CPU; comparar paridad. |
| CrispASR SYCL (B50) | Build SYCL con oneAPI, `sycl-ls`, transcripción y paridad; medir RTF. |
| vLLM ROCm (R9700) | Contenedor ROCm, servir Nano/2B con flags reducidos, `curl` de transcripción y timestamps; medir VRAM y RTF. |
| vLLM XPU (B50) | Contenedor XPU; si no arranca, documentar y cerrar la vía. |
| transformers ROCm/XPU | `device_map` explícito, transcripción y `align_word_timestamps`; comparar con CPU. |

## 5. Presupuesto de memoria (estimaciones, no medidas)

| Configuración | Pesos | Memoria adicional esperada | Fuente |
|---|---|---|---|
| Nano bf16 (transformers) | 0,91 GB | PyTorch + activaciones: 1–3 GB | Estimación; medir |
| Nano Q8_0 (CrispASR, CPU) | 0,50 GB | RSS pico 0,68 GB | `V` (autor GGUF) |
| Nano F16 (CrispASR, CPU) | 0,92 GB | RSS pico 1,08 GB | `V` |
| Nano Q4_K (CrispASR, CPU) | 0,28 GB | RSS pico 0,58 GB | `V` |
| Nano (Rust, CPU) | 0,91 GB | ~3–4 GB RSS | `V` (libtorch expande a f32) |
| 2B bf16 (transformers) | 4,29 GB | 6–12 GB según batch/activaciones | Estimación; medir |
| 2B Q8_0 (CrispASR, CPU) | 2,3 GB | RSS pico 2,7 GB | `V` |
| 2B Q4_K (CrispASR, CPU) | 1,25 GB | RSS pico 1,7 GB | `V` |
| 2B (Rust, CPU) | 4,29 GB | ~13 GB RSS | `V` |
| 2B (vLLM, GPU) | 4,3 GB | VRAM total depende de `gpu-memory-utilization`, caché y graphs | Medir |

Regla para el host de 32 GB: no ejecutar simultáneamente el 2B en Rust (13 GB) y el 2B
en CrispASR/transformers sin comprobar RSS; el servicio CPU permanente debería usar
Nano.

## 6. Coexistencia de GPUs

- Aislamiento por variables de entorno del motor, no por configuración del sistema:
  `HIP_VISIBLE_DEVICES`/`ROCR_VISIBLE_DEVICES` (ROCm), `CUDA_VISIBLE_DEVICES`,
  `ZE_AFFINITY_MASK` (Level Zero), `VK_ICD_FILENAMES`/`--gpu-backend`+`-dev N`
  (Vulkan).
- En Vulkan, el índice de dispositivo no coincide necesariamente con el orden PCI:
  comprobar con `vulkaninfo` y fijar `-dev N`; no asumir que 0 es la R9700.
- No se debe asumir que las dos GPUs suman memoria. No hay pooling; cada motor usa una
  GPU.
- Presupuesto de VRAM por motor: en vLLM, `--gpu-memory-utilization` bajo (p. ej. 0,25–
  0,40 en 32 GB) y `--max-num-seqs` acorde; en CrispASR Vulkan, medir y limitar por
  proceso. Nunca usar los flags de throughput de Cohere en un host compartido.
- Prioridad: si otro servicio necesita la GPU, Voxmancer debe poder apagar el motor GPU
  sin afectar al servicio CPU. Los motores son procesos independientes.

## 7. Energía y térmica

- CPU: `turbostat --show PkgWatt` en AMD; RAPL (`/sys/class/powercap`) no es fiable en
  esta plataforma. Si `turbostat` no está disponible, la métrica se omite.
- GPU AMD: `rocm-smi --showpower` / `amd-smi metric --power`.
- GPU Intel: `xpu-smi stats` (potencia y temperatura).
- GPU NVIDIA (si se añade): `nvidia-smi --query-gpu=power.draw`.
- Potencia de pared: no hay medidor dedicado; se documenta como limitación. La suma de
  PkgWatt + potencia GPU es una aproximación, no un consumo total.
- Presupuesto térmico: R9700 300 W + B50 70 W + CPU ~162 W PPT + placa/discos. La PSU
  mínima recomendada solo para la R9700 es 750 W; con dos GPUs hay que verificar la
  fuente y el airflow. Es una decisión de despliegue, no de software.

## 8. Plan de validación de hardware

### Fase A — host actual (M1, CPU only)

1. **CPU baseline:** Nano Q8_0 con CrispASR; 25 s y 5 min; RTF, RSS, PkgWatt.
2. **CPU referencia:** Nano con transformers; paridad de texto y timestamps.
3. **CPU 2B (opcional, solo si cabe):** Q8_0; RTF y RSS. Con 11 GiB de RAM y sin
   AVX-512, se espera lento; no es requisito de M1.
4. **Rust (opcional):** Nano con libtorch, solo si el tiempo lo permite; es una vía
   experimental.

### Fase B — host objetivo (cuando la R9700/B50 estén disponibles)

5. **R9700 Vulkan:** CrispASR Nano y 2B; paridad con CPU; VRAM y RTF.
6. **R9700 ROCm:** vLLM Nano/2B con flags reducidos; si falla, capturar el error y
   cerrar la vía hasta nueva versión.
7. **R9700 ROCm (transformers):** transcripción y timestamps; comparar paridad.
8. **B50 Vulkan/SYCL:** exploratorio; documentar aunque falle.
9. **Coexistencia:** servicio CPU y motor GPU a la vez; impacto en latencia y VRAM.

La Fase B no bloquea M1 ni M2. Se planifica para M4 o para el momento en que el
propietario confirme el hardware.

Cada prueba debe registrar: versión de driver/ROCm/oneAPI/Vulkan, versión del motor,
SHA del modelo, flags, temperatura ambiente aproximada y carga del host.
