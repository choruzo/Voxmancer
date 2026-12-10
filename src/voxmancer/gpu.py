"""GPU observability provider interface (M4.1 / ADR 0012).

The current host has no validated GPU inference path. This module therefore
defines the contract and a deliberately honest null provider: it reports that
metrics are unavailable and why, and never fabricates VRAM, utilization or
power. A real ROCm/XPU collector will implement ``GpuMetricsProvider`` in M4-B.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

_VENDOR_BY_PCI_ID = {
    "0x1002": "amd",
    "0x8086": "intel",
    "0x10de": "nvidia",
}


@dataclass(frozen=True, slots=True)
class GpuSnapshot:
    """Measured values from one GPU. ``None`` means "not readable"."""

    vendor: str
    device: int
    memory_used_bytes: int | None = None
    memory_total_bytes: int | None = None
    utilization_ratio: float | None = None
    temperature_celsius: float | None = None
    power_watts: float | None = None
    source: str = "unknown"


@dataclass(frozen=True, slots=True)
class GpuUnavailable:
    """A GPU backend was not available; ``reason`` is a bounded enum value."""

    vendor: str
    device: int = 0
    reason: str = "no_device"
    detail: str | None = None


class GpuMetricsProvider(Protocol):
    vendor: str

    def snapshot(self) -> GpuSnapshot | GpuUnavailable:
        """Return measured values or an explicit unavailability reason."""
        ...


class UnavailableGpuProvider:
    """A provider that never invents metrics."""

    def __init__(
        self,
        *,
        vendor: str = "none",
        device: int = 0,
        reason: str = "no_device",
        detail: str | None = None,
    ) -> None:
        self.vendor = vendor
        self.device = device
        self.reason = reason
        self.detail = detail

    def snapshot(self) -> GpuUnavailable:
        return GpuUnavailable(
            vendor=self.vendor,
            device=self.device,
            reason=self.reason,
            detail=self.detail,
        )


def detect_gpu_provider(
    *,
    sys_root: Path | str = Path("/sys"),
    dev_root: Path | str = Path("/dev"),
) -> GpuMetricsProvider:
    """Detect a GPU without executing drivers or vendor tools.

    Detection is filesystem-only and intentionally does not start
    ``rocm-smi``/``xpu-smi``. If a GPU exists but no validated collector is
    implemented yet, the reason is ``not_configured`` (not a fake zero).
    """
    sys_path = Path(sys_root)
    dev_path = Path(dev_root)
    vendor: str | None = None
    for vendor_file in sorted(sys_path.glob("class/drm/card*/device/vendor")):
        try:
            raw = vendor_file.read_text(encoding="utf-8", errors="replace").strip().lower()
        except OSError:
            continue
        vendor = _VENDOR_BY_PCI_ID.get(raw)
        if vendor is not None:
            break

    if vendor is None:
        return UnavailableGpuProvider(reason="no_device")

    # ``/dev/kfd`` indicates an AMD compute node, but without a validated ROCm
    # collector it is still not a usable metrics source.
    has_compute_node = (dev_path / "kfd").exists() or (dev_path / "dri").is_dir()
    reason = "not_configured" if has_compute_node else "no_permission"
    return UnavailableGpuProvider(
        vendor=vendor,
        reason=reason,
        detail="GPU metrics collector not implemented for this backend",
    )


__all__ = [
    "GpuMetricsProvider",
    "GpuSnapshot",
    "GpuUnavailable",
    "UnavailableGpuProvider",
    "detect_gpu_provider",
]
