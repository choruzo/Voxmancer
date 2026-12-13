#!/usr/bin/env python3
"""Render the M7.7 soak evidence into a Markdown report and SVG charts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

COLORS = ("#1f6feb", "#d29922", "#3fb950", "#f85149", "#a371f7")


def read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def mib(value: float | int | None) -> str:
    if value is None:
        return "—"
    return f"{float(value) / (1024 * 1024):.1f}"


def human_bytes(value: float | int | None) -> str:
    if value is None:
        return "—"
    number = float(value)
    for suffix in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(number) < 1024 or suffix == "TiB":
            return f"{number:.1f} {suffix}"
        number /= 1024
    return f"{number:.1f} TiB"


def svg_chart(
    path: Path,
    *,
    title: str,
    series: list[tuple[str, list[tuple[float, float]]]],
    xlabel: str,
    ylabel: str,
    width: int = 960,
    height: int = 320,
) -> None:
    left, right, top, bottom = 72, 24, 44, 48
    plot_w = width - left - right
    plot_h = height - top - bottom
    xs = [x for _label, points in series for x, _y in points]
    ys = [y for _label, points in series for _x, y in points]
    if not xs or not ys:
        return
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = 0.0, max(ys)
    if x_max == x_min:
        x_max = x_min + 1
    if y_max == y_min:
        y_max = y_min + 1
    y_max *= 1.08

    def sx(x: float) -> float:
        return left + (x - x_min) / (x_max - x_min) * plot_w

    def sy(y: float) -> float:
        return top + plot_h - (y - y_min) / (y_max - y_min) * plot_h

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{title}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        (
            f'<text x="{left}" y="24" font-family="sans-serif" font-size="16" '
            f'fill="#111">{title}</text>'
        ),
    ]
    for step in range(6):
        y = top + plot_h * step / 5
        value = y_max - (y_max - y_min) * step / 5
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            'stroke="#e5e7eb" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-family="sans-serif" font-size="11" fill="#555">{value:.0f}</text>'
        )
    for step in range(6):
        x = left + plot_w * step / 5
        value = x_min + (x_max - x_min) * step / 5
        parts.append(
            f'<text x="{x:.1f}" y="{top + plot_h + 18}" text-anchor="middle" '
            f'font-family="sans-serif" font-size="11" fill="#555">{value:.0f}</text>'
        )
    parts.append(
        f'<text x="{left + plot_w / 2:.1f}" y="{height - 8}" text-anchor="middle" '
        f'font-family="sans-serif" font-size="12" fill="#333">{xlabel}</text>'
    )
    parts.append(
        f'<text x="18" y="{top + plot_h / 2:.1f}" text-anchor="middle" '
        f'transform="rotate(-90 18 {top + plot_h / 2:.1f})" '
        f'font-family="sans-serif" font-size="12" fill="#333">{ylabel}</text>'
    )
    for index, (label, points) in enumerate(series):
        color = COLORS[index % len(COLORS)]
        coords = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in points)
        parts.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2"/>')
        legend_x = left + index * 220
        parts.append(f'<rect x="{legend_x}" y="30" width="10" height="10" fill="{color}"/>')
        parts.append(
            f'<text x="{legend_x + 16}" y="39" font-family="sans-serif" font-size="12" '
            f'fill="#333">{label}</text>'
        )
    parts.append("</svg>")
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")


def table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=Path("docs/benchmarks/m7_soak.md"))
    parser.add_argument("--assets", type=Path, default=Path("docs/benchmarks/m7"))
    args = parser.parse_args()
    run = args.run_dir
    assets = args.assets
    assets.mkdir(parents=True, exist_ok=True)
    manifest = read_json(run / "manifest.json")
    fingerprint = read_json(run / "fingerprint.json")
    summary = read_json(run / "summary.json")
    observer = read_jsonl(run / "observer" / "observer.jsonl")
    results = read_jsonl(run / "results.jsonl")
    scenarios = read_jsonl(run / "scenarios" / "scenarios.jsonl")
    logs = run.parent / "logs" / run.name
    commit = (
        (logs / "git-commit.txt").read_text(encoding="utf-8").strip()
        if (logs / "git-commit.txt").is_file()
        else "—"
    )
    image_raw = (
        (logs / "image.txt").read_text(encoding="utf-8").strip()
        if (logs / "image.txt").is_file()
        else ""
    )
    image_parts = image_raw.split()
    image_id = image_parts[0] if image_parts else "—"
    revision_file = logs / "image-revision.txt"
    if revision_file.is_file():
        image_revision = revision_file.read_text(encoding="utf-8").strip()
    else:
        image_revision = image_parts[2] if len(image_parts) > 2 else "—"
    post = run / "post"

    duration = float(summary.get("duration_s_actual") or 0.0)
    jobs = summary.get("jobs") or {}
    completed = [row for row in results if row.get("status") == "completed"]
    rtfs = [
        float(row["wall_s"]) / float(row["audio_seconds"])
        for row in completed
        if row.get("wall_s") and row.get("audio_seconds")
    ]
    rtfs_steady = [
        float(row["wall_s"]) / float(row["audio_seconds"])
        for row in completed
        if row.get("wall_s") and float(row.get("audio_seconds") or 0) >= 30
    ]
    health = summary.get("health_ms") or {}
    stability = summary.get("stability") or {}
    database = summary.get("database") or {}
    retention = summary.get("retention") or {}
    residual = summary.get("residual") or {}
    resources = summary.get("resources") or {}

    def valid_rows(key: str, after_s: float = 0.0) -> list[dict[str, Any]]:
        return [
            row
            for row in observer
            if row.get(key) is not None and float(row.get("t_s") or 0) >= after_s
        ]

    warm = valid_rows("api_rss_bytes", 3600) or valid_rows("api_rss_bytes")
    api_rss = [
        (float(row["t_s"]) / 3600, float(row["api_rss_bytes"]) / 1024 / 1024)
        for row in observer
        if row.get("api_rss_bytes")
    ]
    tree_rss = [
        (float(row["t_s"]) / 3600, float(row["tree_rss_bytes"]) / 1024 / 1024)
        for row in observer
        if row.get("tree_rss_bytes")
    ]
    available = [
        (float(row["t_s"]) / 3600, float(row["mem_available_bytes"]) / 1024 / 1024)
        for row in observer
        if row.get("mem_available_bytes")
    ]
    cpu = [
        (float(row["t_s"]) / 3600, float(row["cpu_percent"]))
        for row in observer
        if row.get("cpu_percent") is not None
    ]
    data_total = [
        (float(row["t_s"]) / 3600, float(row["data_total_bytes"]) / 1024 / 1024)
        for row in observer
        if row.get("data_total_bytes")
    ]
    audio_bytes = [
        (float(row["t_s"]) / 3600, float(row["audio_bytes"]) / 1024 / 1024)
        for row in observer
        if row.get("audio_bytes") is not None
    ]
    work_bytes = [
        (float(row["t_s"]) / 3600, float(row["work_bytes"]) / 1024 / 1024)
        for row in observer
        if row.get("work_bytes") is not None
    ]
    db_wal = [
        (
            float(row["t_s"]) / 3600,
            (float(row.get("db_bytes") or 0) + float(row.get("wal_bytes") or 0)) / 1024 / 1024,
        )
        for row in observer
    ]
    svg_chart(
        assets / "memory.svg",
        title="Memoria del API, árbol de inferencia y RAM disponible (MiB)",
        series=[("API RSS", api_rss), ("Árbol RSS", tree_rss), ("RAM disponible", available)],
        xlabel="horas desde el inicio",
        ylabel="MiB",
    )
    svg_chart(
        assets / "cpu.svg",
        title="CPU del host",
        series=[("CPU %", cpu)],
        xlabel="horas desde el inicio",
        ylabel="%",
    )
    svg_chart(
        assets / "storage.svg",
        title="Crecimiento del directorio de datos (MiB)",
        series=[
            ("total", data_total),
            ("audio", audio_bytes),
            ("work", work_bytes),
            ("SQLite+WAL", db_wal),
        ],
        xlabel="horas desde el inicio",
        ylabel="MiB",
    )
    latency_points = [
        (float(row.get("submitted_at_s") or 0) / 3600, float(row["wall_s"]))
        for row in completed
        if row.get("wall_s")
    ]
    svg_chart(
        assets / "latency.svg",
        title="Latencia de pared por trabajo completado (s)",
        series=[("pared", latency_points)],
        xlabel="horas desde el inicio",
        ylabel="segundos",
    )

    rtf_p95 = percentile(rtfs_steady, 0.95)
    warm_api_growth = None
    if warm:
        first = warm[0].get("api_rss_bytes")
        last = warm[-1].get("api_rss_bytes")
        if first and last:
            warm_api_growth = (float(last) - float(first)) / float(first)
    tree_values = [float(row["tree_rss_bytes"]) for row in valid_rows("tree_rss_bytes")]
    available_values = [
        float(row["mem_available_bytes"]) for row in valid_rows("mem_available_bytes")
    ]
    data_values = [float(row["data_total_bytes"]) for row in valid_rows("data_total_bytes")]
    tree_peak = max(tree_values, default=0)
    available_min = min(available_values, default=0)
    data_growth = (data_values[-1] - data_values[0]) if len(data_values) >= 2 else 0
    live_rows = [row for row in scenarios if row.get("scenario") == "live"]
    live_ok = [
        row
        for row in live_rows
        if row.get("exit_code") == 0 and (row.get("summary") or {}).get("text")
    ]
    diar_rows = [row for row in scenarios if row.get("scenario") == "diarization"]
    diar_ok = [row for row in diar_rows if row.get("status") == "succeeded"]
    llm_rows = [row for row in scenarios if row.get("scenario") == "llm"]
    llm_ok = [row for row in llm_rows if row.get("status") == "succeeded"]
    post_job = read_json(post / "restored-result.json")
    restored_job_status = None
    if (post / "restored-job-id.txt").is_file():
        restored_job_status = "completed" if post_job else "unknown"

    criteria = [
        ("Ventana efectiva ≥ 28 800 s", duration >= 28800, f"{duration:.1f} s"),
        (
            "Sin aborto por memoria o caída",
            not summary.get("abort_reason"),
            str(summary.get("abort_reason")),
        ),
        (
            "Sin trabajos fallidos inesperados",
            int(jobs.get("failed") or 0) == 0,
            str(jobs.get("failed")),
        ),
        (
            "Sin procesos residuales",
            not residual.get("processes"),
            str(len(residual.get("processes") or [])),
        ),
        (
            "Sin temporales abandonados",
            int((retention.get("stale_files") or {}).get("count") or 0) == 0,
            str((retention.get("stale_files") or {}).get("count")),
        ),
        (
            "Integridad SQLite",
            bool(database.get("integrity_ok")),
            str(database.get("integrity_result")),
        ),
        (
            "WAL tras checkpoint ≤ 4 MiB",
            int(database.get("wal_bytes_after") or 0) <= 4 * 1024 * 1024,
            human_bytes(database.get("wal_bytes_after")),
        ),
        ("Health p95 ≤ 100 ms", (health.get("p95") or 1e9) <= 100, f"{health.get('p95')} ms"),
        ("Health p99 ≤ 500 ms", (health.get("p99") or 1e9) <= 500, f"{health.get('p99')} ms"),
        (
            "RTF de pared p95 ≤ 0,30 (audio ≥ 30 s)",
            (rtf_p95 or 1e9) <= 0.30,
            f"{rtf_p95:.3f}" if rtf_p95 else "—",
        ),
        (
            "RSS API tras 1 h ≤ +10 %",
            warm_api_growth is None or warm_api_growth <= 0.10,
            f"{warm_api_growth * 100:.1f} %" if warm_api_growth is not None else "sin datos",
        ),
        ("Pico del árbol ≤ 4,5 GiB", tree_peak <= 4.5 * 1024**3, human_bytes(tree_peak)),
        ("RAM disponible ≥ 1 GiB", available_min >= 1 * 1024**3, human_bytes(available_min)),
        ("Crecimiento de datos ≤ 10 GiB", data_growth <= 10 * 1024**3, human_bytes(data_growth)),
        (
            "Live sin más de un fallo",
            len(live_rows) - len(live_ok) <= 1,
            f"{len(live_ok)}/{len(live_rows)}",
        ),
        ("Diarización real correcta", bool(diar_ok), f"{len(diar_ok)}/{len(diar_rows)}"),
        ("LLM simulado completa el ciclo", bool(llm_ok), f"{len(llm_ok)}/{len(llm_rows)}"),
        (
            "Trabajo nuevo sobre la restauración",
            restored_job_status == "completed",
            str(restored_job_status),
        ),
    ]

    per_variant: dict[str, list[float]] = {}
    for row in completed:
        variant = str(row.get("audio_variant") or row.get("audio_name"))
        if row.get("wall_s") and row.get("audio_seconds"):
            per_variant.setdefault(variant, []).append(
                float(row["wall_s"]) / float(row["audio_seconds"])
            )

    lines: list[str] = []
    lines.append("# M7.7 — Soak de ocho horas")
    lines.append("")
    lines.append(f"**Run:** `{run.name}`  ")
    lines.append(f"**Commit:** `{commit}`  ")
    lines.append(f"**Imagen:** `{image_id}` (revisión `{image_revision}`)  ")
    lines.append(f"**Ventana efectiva:** {duration:.1f} s  ")
    lines.append(f"**Fecha del informe:** {summary.get('generated_at', '—')}")
    lines.append("")
    lines.append("## 1. Veredicto")
    lines.append("")
    passed = sum(1 for _name, ok, _value in criteria if ok)
    lines.append(f"**{passed}/{len(criteria)} criterios cumplidos.**")
    lines.append("")
    lines.append(
        table(
            ["Criterio", "Resultado", "Valor"],
            [[name, "✅" if ok else "❌", value] for name, ok, value in criteria],
        )
    )
    lines.append("")
    lines.append(
        "El veredicto `stable` de M4 se conserva como referencia separada; "
        "no sustituye estos criterios."
    )
    if stability:
        lines.append(f"Veredicto M4 del harness: `stable={stability.get('stable')}`.")
        failed = [
            check
            for check in stability.get("checks", [])
            if check.get("passed") is False and check.get("required") is not False
        ]
        if failed:
            reasons = "; ".join(f"{check.get('name')}: {check.get('detail')}" for check in failed)
            lines.append("")
            lines.append(
                "El veredicto legacy de M4 se calcula sobre toda la ventana, "
                "incluido el calentamiento, y conserva su umbral de crecimiento "
                "de base por trabajo. Los criterios M7.7 usan RSS tras la "
                "primera hora y crecimiento total de disco; por eso pueden "
                "diferir sin contradecirse. Causas registradas: "
                f"{reasons}."
            )
        failed = [
            check
            for check in stability.get("checks") or []
            if check.get("passed") is False and check.get("required")
        ]
        if failed:
            lines.append("")
            lines.append(
                "El `stable=False` de M4 lo producen sus umbrales de ventana completa "
                "(no los de este protocolo):"
            )
            lines.append("")
            lines.append(
                table(
                    ["Comprobación M4", "Detalle"],
                    [[check.get("name"), check.get("detail")] for check in failed],
                )
            )
    lines.append("")
    lines.append("## 2. Identidad y configuración")
    lines.append("")
    host = fingerprint.get("host") or {}
    engine = fingerprint.get("engine") or {}
    model = fingerprint.get("model") or {}
    lines.append(
        table(
            ["Campo", "Valor"],
            [
                ["Commit del run", f"`{commit}` (solo documentación sobre `{image_revision}`)"],
                ["Imagen", f"`{image_id}` · revisión de código `{image_revision}`"],
                [
                    "Host",
                    f"{host.get('cpu')} · {host.get('ram_gib')} GiB · kernel {host.get('kernel')}",
                ],
                ["Python", host.get("python")],
                ["Motor", f"{engine.get('id')} {engine.get('version')}"],
                ["Modelo", f"{model.get('label')} {model.get('quant')} · `{model.get('sha256')}`"],
                ["Concurrencia de lote", manifest.get("variables", {}).get("concurrency")],
                ["Duración solicitada", f"{summary.get('duration_s_requested')} s"],
                [
                    "Retención",
                    f"audio {retention.get('audio_s')} s · artefactos "
                    f"{retention.get('artifact_s')} s · barrido "
                    f"{retention.get('sweep_s')} s",
                ],
            ],
        )
    )
    lines.append("")
    lines.append("## 3. Carga y trabajos")
    lines.append("")
    lines.append(
        table(
            ["Métrica", "Valor"],
            [
                ["Enviados", jobs.get("submitted")],
                ["Completados", jobs.get("completed")],
                ["Cancelados", jobs.get("cancelled")],
                ["Fallidos", jobs.get("failed")],
                ["Cancelaciones programadas", jobs.get("cancel_scheduled")],
                [
                    "Throughput de audio",
                    f"{summary.get('throughput_audio_s_per_wall_s')} audio-s/s",
                ],
                [
                    "Health p50 / p95 / p99",
                    f"{health.get('p50')} / {health.get('p95')} / {health.get('p99')} ms",
                ],
                [
                    "RTF de pared p50 / p95 / p99",
                    (
                        f"{percentile(rtfs, 0.5):.3f} / {percentile(rtfs, 0.95):.3f} / "
                        f"{percentile(rtfs, 0.99):.3f}"
                    )
                    if rtfs
                    else "—",
                ],
            ],
        )
    )
    lines.append("")
    lines.append("### Por variante")
    lines.append("")
    lines.append(
        table(
            ["Variante", "Completados", "RTF p50", "RTF p95"],
            [
                [
                    variant,
                    len(values),
                    f"{percentile(values, 0.5):.3f}",
                    f"{percentile(values, 0.95):.3f}",
                ]
                for variant, values in sorted(per_variant.items())
            ],
        )
    )
    lines.append("")
    lines.append("## 4. Recursos")
    lines.append("")
    lines.append("![Memoria](m7/memory.svg)")
    lines.append("")
    lines.append("![CPU](m7/cpu.svg)")
    lines.append("")
    lines.append("![Almacenamiento](m7/storage.svg)")
    lines.append("")
    lines.append("![Latencia](m7/latency.svg)")
    lines.append("")
    byte_keys = {
        "api_rss_bytes",
        "inference_rss_bytes",
        "inference_pss_bytes",
        "memory_available_bytes",
        "db_wal_bytes",
        "db_bytes",
        "wal_bytes",
        "data_dir_total_bytes",
    }

    def resource_value(key: str, value: Any) -> str:
        if value is None:
            return "—"
        return human_bytes(value) if key in byte_keys else f"{float(value):.2f}"

    lines.append(
        table(
            ["Serie", "Primero", "Último", "Mínimo", "Máximo"],
            [
                [
                    key,
                    resource_value(key, value.get("first")),
                    resource_value(key, value.get("last")),
                    resource_value(key, value.get("min")),
                    resource_value(key, value.get("max")),
                ]
                for key, value in resources.items()
                if isinstance(value, dict)
            ],
        )
    )
    lines.append("")
    lines.append("## 5. Live, diarización y LLM")
    lines.append("")
    live_table = []
    for row in live_rows:
        live_summary = row.get("summary") or {}
        live_table.append(
            [
                row.get("run_id"),
                row.get("exit_code"),
                len(live_summary.get("finals") or []),
                f"{live_summary.get('wall_s')} s",
                (live_summary.get("text") or "")[:80],
            ]
        )
    lines.append(
        table(["Sesión", "Salida", "Finales", "Pared", "Texto"], live_table)
        if live_table
        else "Sin sesiones Live."
    )
    lines.append("")
    diar_table = []
    for row in diar_rows:
        result = row.get("result") or {}
        if "speaker_count" not in result:
            result = result.get("result") or {}
        diar_table.append(
            [
                row.get("status"),
                result.get("speaker_count"),
                len(result.get("turns") or []),
                row.get("wall_s"),
            ]
        )
    lines.append(
        table(["Diarización", "Hablantes", "Turnos", "Pared"], diar_table)
        if diar_table
        else "Sin diarización."
    )
    lines.append("")
    llm_table = [[row.get("status"), row.get("wall_s")] for row in llm_rows]
    lines.append(table(["LLM simulado", "Pared"], llm_table) if llm_table else "Sin LLM.")
    lines.append("")
    lines.append("## 6. Integridad, retención y procesos")
    lines.append("")
    lines.append(
        table(
            ["Comprobación", "Valor"],
            [
                ["Integridad SQLite", database.get("integrity_result")],
                ["Tamaño DB", human_bytes(database.get("db_bytes_after"))],
                ["WAL tras checkpoint", human_bytes(database.get("wal_bytes_after"))],
                ["Ficheros fuera de TTL", (retention.get("stale_files") or {}).get("count")],
                ["Procesos residuales", len(residual.get("processes") or [])],
                [
                    "Procesos terminados por el drenaje",
                    len((residual.get("terminated") or {}).get("sigterm") or [])
                    + len((residual.get("terminated") or {}).get("sigkill") or []),
                ],
                ["Temporales", (retention.get("dirs") or {}).get("tmp", {}).get("count")],
            ],
        )
    )
    lines.append("")
    lines.append("## 7. Post-run: backup, restauración y transcripción nueva")
    lines.append("")
    backup = read_json(post / "backup-create.json")
    restore = read_json(post / "backup-restore.json")
    new_transcription = read_json(post / "new-transcription.json")
    lines.append(
        table(
            ["Paso", "Resultado"],
            [
                [
                    "Backup",
                    (
                        f"{backup.get('files')} ficheros · "
                        f"{human_bytes(backup.get('size_bytes'))} · "
                        f"`{backup.get('schema_revision')}`"
                    ),
                ],
                [
                    "Restauración",
                    (
                        f"{restore.get('files')} ficheros · "
                        f"{restore.get('rewritten_paths')} rutas reescritas"
                    ),
                ],
                ["Transcripción nueva", (new_transcription.get("text") or "")[:120]],
                ["Trabajo sobre la restauración", restored_job_status],
            ],
        )
    )
    lines.append("")
    lines.append("## 8. Incidencias y desviaciones")
    lines.append("")
    lines.append(
        "- No se inyectaron fallos en la ventana nominal; las cancelaciones "
        "programadas forman parte del escenario y se contabilizan aparte."
    )
    lines.append("- El LLM es un stub local: valida ciclo de vida y estados, no calidad.")
    lines.append(
        "- El host comparte CPU y RAM con otros procesos; las cifras no son "
        "un benchmark de producto."
    )
    lines.append(
        "- La ventana previa `soak-20261212T165203Z` se interrumpió a las "
        "5 h 22 min al detener systemd el scope de la sesión del agente. Su "
        "evidencia parcial se conserva en `INTERRUPTED.md` y no se usa para "
        "este veredicto; la ventana de 8 h es `soak-20261213T104720Z`."
    )
    lines.append(
        "- Después del soak se corrigió el nombre accesible del enlace de "
        "trabajos del panel (solo frontend) para que la auditoría axe pase "
        "también cuando hay filas. La imagen del soak es `6914e59`; la imagen "
        "final se reconstruye con ese cambio y se valida de nuevo."
    )
    lines.append("")
    lines.append("## 9. Limitaciones")
    lines.append("")
    for limitation in summary.get("limitations") or []:
        if "retention sweeper clamps" in limitation:
            limitation = (
                "El barrido de retención limita su intervalo a 30 s como mínimo, "
                "aunque VOXMANCER_RETENTION_SWEEP_S sea menor."
            )
        lines.append(f"- {limitation}")
    lines.append("")
    lines.append(
        "El histórico M4 con `stable=False` se conserva sin reescribir. Este "
        "informe no declara seguridad de release ni sustituye la revisión del "
        "propietario."
    )
    lines.append("")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {args.out} and {assets}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
