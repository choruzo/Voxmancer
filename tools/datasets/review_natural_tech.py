#!/usr/bin/env python3
"""Human-review workflow for the natural technical corpus (Q-14).

The 60 Common Voice clips in ``natural_tech_manifest.jsonl`` are real Spanish
speech, but the references have not been re-listened to by the owner. This tool
prepares a simple local review page and applies the decisions back to a new
manifest. It does not mark anything validated automatically.

Workflow:

1. Build the page (audio stays where it is, outside Git):

   .venv/bin/python tools/datasets/review_natural_tech.py html \\
     --manifest docs/benchmarks/m4/natural_tech_manifest.jsonl \
     --audio-root /tmp/opencode/voxmancer-m4/natural-tech \
     --out /tmp/opencode/voxmancer-review

2. Open ``/tmp/opencode/voxmancer-review/review.html`` in a browser, play each
   clip, approve/edit/reject the reference and press "Descargar decisiones".
   The browser downloads ``decisions.json``.

3. Apply them to a **new** manifest (never overwrite the original in place
   unless explicitly asked):

   .venv/bin/python tools/datasets/review_natural_tech.py apply \
     --manifest docs/benchmarks/m4/natural_tech_manifest.jsonl \
     --decisions ~/Downloads/decisions.json \
     --out docs/benchmarks/m4/natural_tech_manifest.validated.jsonl

Exit codes: 0 on success, 2 on a setup error, 3 when decisions are incomplete.
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

STATUSES = {"approved", "edited", "rejected"}


def load_manifest(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _audio_uri(audio_root: Path, row: dict[str, Any]) -> str:
    relative = Path(str(row["audio_path"]))
    path = relative if relative.is_absolute() else audio_root / relative
    return path.resolve().as_uri()


def build_html(rows: list[dict[str, Any]], audio_root: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    items: list[str] = []
    for row in rows:
        clip_id = html.escape(str(row["clip_id"]))
        reference = html.escape(str(row.get("reference") or ""))
        terms = ", ".join(html.escape(str(term)) for term in row.get("terms") or [])
        category = html.escape(str(row.get("category") or ""))
        duration = row.get("duration_s")
        duration_text = "" if duration is None else f"{float(duration):.2f} s"
        uri = _audio_uri(audio_root, row)
        items.append(
            f"""
<article class="clip" data-clip-id="{clip_id}">
  <header>
    <strong>{clip_id}</strong>
    <span class="meta">{category} · {duration_text} · términos: {terms}</span>
  </header>
  <audio controls preload="none" src="{html.escape(uri)}"></audio>
  <p class="current"><b>Referencia actual:</b> <span class="reference">{reference}</span></p>
  <label>Referencia corregida (déjala igual si es correcta)
    <textarea rows="2">{reference}</textarea>
  </label>
  <div class="decision">
    <label><input type="radio" name="decision-{clip_id}" value="approved" checked> Aprobada</label>
    <label><input type="radio" name="decision-{clip_id}" value="edited"> Corregida</label>
    <label><input type="radio" name="decision-{clip_id}" value="rejected"> Rechazada</label>
    <label>Notas <input type="text" class="notes" placeholder="opcional"></label>
  </div>
</article>"""
        )
    document = f"""<!doctype html>
<html lang="es">
<meta charset="utf-8">
<title>Revisión del corpus técnico natural (Q-14)</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 1.5rem; max-width: 60rem; }}
  .clip {{ border: 1px solid #ccc; border-radius: 8px; padding: 1rem; margin: 1rem 0; }}
  .meta {{ color: #555; margin-left: .5rem; }}
  audio {{ width: 100%; margin: .5rem 0; }}
  textarea {{ width: 100%; font: inherit; }}
  .decision {{ display: flex; gap: 1rem; flex-wrap: wrap; align-items: center; }}
  .notes {{ width: 18rem; }}
  #bar {{ position: sticky; top: 0; background: #fff;
          padding: .5rem 0; border-bottom: 1px solid #ddd; }}
  #count {{ font-weight: 600; }}
</style>
<div id="bar">
  <span id="count">0 / {len(rows)} decididos</span>
  <button id="download">Descargar decisiones</button>
</div>
<p>Escucha cada clip. Aprueba si la referencia coincide, corrígela si no, o
rechaza el clip si el audio no es inteligible o no es técnico. Las referencias
aprobadas pasan a <code>human_validated</code>; nada se valida automáticamente.</p>
{"".join(items)}
<script>
const total = {len(rows)};
function current() {{
  return [...document.querySelectorAll('.clip')].map(card => {{
    const id = card.dataset.clipId;
    const checked = card.querySelector('input[type=radio]:checked');
    return {{
      clip_id: id,
      decision: checked ? checked.value : 'approved',
      reference: card.querySelector('textarea').value.trim(),
      notes: card.querySelector('.notes').value.trim()
    }};
  }});
}}
function refresh() {{
  const done = current().filter(item => item.decision).length;
  document.getElementById('count').textContent = done + ' / ' + total + ' decididos';
}}
document.addEventListener('change', refresh);
document.getElementById('download').addEventListener('click', () => {{
  const payload = {{reviewed_at: new Date().toISOString(), items: current()}};
  const blob = new Blob([JSON.stringify(payload, null, 2)],
                        {{type: 'application/json'}});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = 'decisions.json';
  a.click();
  URL.revokeObjectURL(a.href);
}});
refresh();
</script>
</html>"""
    path = out_dir / "review.html"
    path.write_text(document, encoding="utf-8")
    return path


def apply_decisions(
    rows: list[dict[str, Any]],
    decisions: dict[str, Any],
    *,
    reviewed_by: str,
    allow_partial: bool,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    items = {str(item["clip_id"]): item for item in decisions.get("items", [])}
    counts = {"approved": 0, "edited": 0, "rejected": 0, "missing": 0}
    reviewed_at = str(decisions.get("reviewed_at") or datetime.now(UTC).isoformat())
    output: list[dict[str, Any]] = []
    for row in rows:
        updated = dict(row)
        item = items.get(str(row["clip_id"]))
        if item is None or item.get("decision") not in STATUSES:
            counts["missing"] += 1
            output.append(updated)
            continue
        decision = str(item["decision"])
        counts[decision] += 1
        reference = str(item.get("reference") or "").strip()
        if decision == "rejected":
            updated["reference_status"] = "rejected"
        elif not reference:
            raise ValueError(f"{row['clip_id']}: edited/approved reference is empty")
        else:
            updated["reference"] = reference
            updated["reference_status"] = "human_validated"
            if decision == "edited":
                updated["reference_previous"] = row.get("reference")
        updated["reviewed_by"] = reviewed_by
        updated["reviewed_at"] = reviewed_at
        if item.get("notes"):
            updated["review_notes"] = str(item["notes"])
        output.append(updated)
    if not allow_partial and (counts["missing"] or counts["rejected"]):
        raise ValueError(
            f"incomplete review: {counts['missing']} missing, {counts['rejected']} rejected; "
            "use --allow-partial to write a manifest containing them"
        )
    return output, counts


def write_manifest(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Review the natural technical corpus (Q-14)")
    sub = parser.add_subparsers(dest="command", required=True)

    html_parser = sub.add_parser("html", help="build a local review page")
    html_parser.add_argument("--manifest", type=Path, required=True)
    html_parser.add_argument("--audio-root", type=Path, required=True)
    html_parser.add_argument("--out", type=Path, required=True)

    apply_parser = sub.add_parser("apply", help="apply decisions to a new manifest")
    apply_parser.add_argument("--manifest", type=Path, required=True)
    apply_parser.add_argument("--decisions", type=Path, required=True)
    apply_parser.add_argument("--out", type=Path, required=True)
    apply_parser.add_argument("--reviewed-by", default="project-owner")
    apply_parser.add_argument("--allow-partial", action="store_true")

    status_parser = sub.add_parser("status", help="count reference statuses")
    status_parser.add_argument("--manifest", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "html":
        rows = load_manifest(args.manifest)
        path = build_html(rows, args.audio_root, args.out)
        print(f"wrote {path} ({len(rows)} clips)")
        return 0
    if args.command == "status":
        rows = load_manifest(args.manifest)
        counts: dict[str, int] = {}
        for row in rows:
            key = str(row.get("reference_status") or "unknown")
            counts[key] = counts.get(key, 0) + 1
        print(json.dumps(counts, indent=2, sort_keys=True))
        return 0

    rows = load_manifest(args.manifest)
    decisions = json.loads(args.decisions.read_text(encoding="utf-8"))
    try:
        updated, counts = apply_decisions(
            rows,
            decisions,
            reviewed_by=args.reviewed_by,
            allow_partial=args.allow_partial,
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 3
    write_manifest(args.out, updated)
    print(json.dumps({"out": str(args.out), "counts": counts}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
