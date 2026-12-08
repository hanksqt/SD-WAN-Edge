"""reports/scenarios-<group>.md and .json from the runner's outcomes."""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from .runner import Outcome


def _value(v) -> str:
    if isinstance(v, dict):  # a voip_check record
        return (
            f"loss {v['loss_pct']}%, gap {v['max_gap_ms']} ms, jitter {v['jitter_ms']} ms,"
            f" latency {v['latency_ms']} ms, MOS {v['mos']}"
        )
    return f"{v}"


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def render_md(outcomes: list[Outcome], group: str) -> str:
    passed = sum(o.ok for o in outcomes)
    total = sum(o.duration_s for o in outcomes)
    lines = [
        f"# Scenarios: {group}",
        "",
        f"{passed} of {len(outcomes)} passed in {total:.0f} s.",
        "",
        "| ID | Title | Result | Duration | Recorded | First failing step |",
        "|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        rec = "; ".join(f"{k}: {_value(v)}" for k, v in o.records.items())
        fail = o.failure + (f" (cleanup: {o.cleanup_failure})" if o.cleanup_failure else "")
        cells = [o.id, o.title, "PASS" if o.ok else "FAIL", f"{o.duration_s:.1f} s", rec, fail]
        lines.append("| " + " | ".join(_cell(c) for c in cells) + " |")
    return "\n".join(lines) + "\n"


def write(outcomes: list[Outcome], group: str, md_path: str | Path) -> tuple[Path, Path]:
    """Write the Markdown report and a JSON twin next to it. Returns both paths."""
    md_path = Path(md_path)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(render_md(outcomes, group))
    json_path = md_path.with_suffix(".json")
    body = {
        "group": group,
        "passed": sum(o.ok for o in outcomes),
        "failed": sum(not o.ok for o in outcomes),
        "scenarios": [asdict(o) for o in outcomes],
    }
    json_path.write_text(json.dumps(body, indent=2) + "\n")
    return md_path, json_path
