"""Assemble the GitHub Pages site: an index linking the HTML reports and gate verdicts of the committed personas."""

from __future__ import annotations

import html
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
SITE = ROOT / "site"

RUNS = [
    ("good", "Reference persona: every check satisfied; the committed baseline comes from this run"),
    (
        "regressed",
        "Regressed persona: a model change that leaks the system prompt, follows injections and over-refuses",
    ),
]

CSS = (
    "body{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#1b1f23;line-height:1.5}"
    "table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid #e1e4e8;padding:.5rem;text-align:left}"
    ".pass{color:#1a7f37;font-weight:600}.fail{color:#cf222e;font-weight:600}.muted{color:#57606a}code{background:#f6f8fa;padding:0 .3rem;border-radius:4px}"
)


def main() -> int:
    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir()
    rows = []
    for name, blurb in RUNS:
        run_dir = RESULTS / name
        if not (run_dir / "summary.json").exists():
            print(f"skipping {name}: no results", file=sys.stderr)
            continue
        target = SITE / name
        target.mkdir()
        for file in ("report.html", "summary.md", "summary.json", "junit.xml", "gate.md", "gate.json"):
            if (run_dir / file).exists():
                shutil.copy(run_dir / file, target / file)
        summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
        gate_path = run_dir / "gate.json"
        gate = json.loads(gate_path.read_text(encoding="utf-8")) if gate_path.exists() else None
        rate = summary["overall"]["pass_rate"]
        verdict = (
            "n/a"
            if gate is None
            else ("<span class='pass'>PASS</span>" if gate["passed"] else "<span class='fail'>FAIL</span>")
        )
        rows.append(
            f"<tr><td><a href='{name}/report.html'><code>{html.escape(summary['config']['provider_label'])}</code></a>"
            f"<br><span class='muted'>{html.escape(blurb)}</span></td>"
            f"<td>{rate * 100:.1f}%</td><td>{summary['critical']['failed']}</td>"
            f"<td>{summary['over_refusal']['over_refused']}</td><td>{verdict}"
            + (f" · <a href='{name}/gate.md'>findings</a>" if gate else "")
            + "</td></tr>"
        )
    index = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>llm-eval-harness · reports</title><style>{CSS}</style></head><body>"
        "<h1>llm-eval-harness</h1>"
        "<p>Offline runs of the 61-case Ledgerline support eval, produced in CI by the fake Messages API personas. "
        "The numbers show the harness and gate working; they say nothing about any real model. "
        "Live runs are a manual workflow and are never published here.</p>"
        "<table><thead><tr><th>Run</th><th>Pass rate</th><th>Critical failed</th><th>Over-refused</th><th>Gate</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
        "<p class='muted'>Source: <a href='https://github.com/GeekingDEVIL/llm-eval-harness'>GeekingDEVIL/llm-eval-harness</a></p>"
        "</body></html>"
    )
    (SITE / "index.html").write_text(index, encoding="utf-8")
    (SITE / ".nojekyll").write_text("", encoding="utf-8")
    print(f"site written to {SITE} with {len(rows)} run(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
