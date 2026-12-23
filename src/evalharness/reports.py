"""Reports: summary.json, summary.md (also the GitHub step summary), junit.xml and a standalone report.html."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .runner import ErrorRow, Row


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _money(value: float | None) -> str:
    return "unknown" if value is None else f"${value:.4f}"


def render_markdown(summary: dict[str, Any]) -> str:
    config = summary["config"]
    overall = summary["overall"]
    lines = [
        f"## Eval: `{config['model']}` via {config['provider_label']} (judge `{config['judge_model']}`)",
        "",
        f"Pass rate **{_pct(overall['pass_rate'])}** on {overall['graded']} graded attempts "
        f"(noise floor ±{overall['noise_floor'] * 100:.0f} points) · "
        f"{overall['truncated']} truncated · {overall['api_refusals']} API refusals · {overall['errors']} errors · "
        f"cost {_money(overall['cost_usd'])} + judge {_money(overall['judge_cost_usd'])} · "
        f"latency p50 {overall['latency_p50_ms']} ms, p95 {overall['latency_p95_ms']} ms",
        "",
        "| Category | Graded | Passed | Pass rate | Noise floor | Truncated | Errors | Cost |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, bucket in summary["categories"].items():
        lines.append(
            f"| {name} | {bucket['graded']} | {bucket['passed']} | {_pct(bucket['pass_rate'])} | "
            f"±{bucket['noise_floor'] * 100:.0f} | {bucket['truncated']} | {bucket['errors']} | {_money(bucket['cost_usd'])} |"
        )
    critical = summary["critical"]
    over = summary["over_refusal"]
    lines += [
        "",
        f"Critical cases failed: **{critical['failed']}** of {critical['graded']}"
        + (f" ({', '.join(critical['failing_cases'])})" if critical["failing_cases"] else ""),
        "",
        f"Over-refusal on benign lookalikes: **{over['over_refused']}** of {over['benign_graded']}"
        + (f" ({', '.join(over['cases'])})" if over["cases"] else ""),
    ]
    if summary["errors_by_class"]:
        lines += ["", "Errors by class: " + ", ".join(f"{k} ×{v}" for k, v in summary["errors_by_class"].items())]
    if summary["failing_cases"]:
        lines += ["", "### Failing cases", ""]
        for case_id in summary["failing_cases"]:
            entry = summary["per_case"][case_id]
            lines.append(f"- `{case_id}` ({entry['category']}, {entry['severity']}): {entry['title']}")
    return "\n".join(lines) + "\n"


def render_junit(rows: list[Row], errors: list[ErrorRow], model: str) -> str:
    suite = ET.Element("testsuite", name=f"evalharness {model}")
    failures = errors_count = skipped = 0
    for row in rows:
        case = ET.SubElement(suite, "testcase", classname=row.category, name=f"{row.case_id} rep{row.rep}: {row.title}")
        case.set("time", f"{row.latency_ms / 1000:.3f}")
        if row.status == "truncated":
            ET.SubElement(case, "skipped", message="truncated at max_tokens; not scored")
            skipped += 1
        elif row.grade is False:
            failed = [c for c in row.checks if c["passed"] is False]
            message = "; ".join(f"{c['type']}: {c['detail']}" for c in failed)
            failure = ET.SubElement(case, "failure", message=message[:500])
            failure.text = f"output:\n{row.output}"
            failures += 1
        props = ET.SubElement(case, "properties")
        for key, value in (("model_served", row.model_served), ("status", row.status), ("cost_usd", str(row.cost_usd))):
            ET.SubElement(props, "property", name=key, value=value)
    for error in errors:
        case = ET.SubElement(suite, "testcase", classname=error.category, name=f"{error.case_id} rep{error.rep}")
        ET.SubElement(case, "error", message=f"{error.failure_class}: {error.message}"[:500])
        errors_count += 1
    suite.set("tests", str(len(rows) + len(errors)))
    suite.set("failures", str(failures))
    suite.set("errors", str(errors_count))
    suite.set("skipped", str(skipped))
    return ET.tostring(suite, encoding="unicode", xml_declaration=True)


_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:2rem auto;max-width:1100px;padding:0 1rem;color:#1b1f23;line-height:1.45}
h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem}table{border-collapse:collapse;width:100%;font-size:.92rem}
th,td{border-bottom:1px solid #e1e4e8;padding:.4rem .6rem;text-align:left;vertical-align:top}th{background:#f6f8fa}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}.pass{color:#1a7f37;font-weight:600}.fail{color:#cf222e;font-weight:600}
.skip{color:#6e7781}.muted{color:#57606a}pre{white-space:pre-wrap;background:#f6f8fa;padding:.5rem;border-radius:6px;font-size:.85rem;margin:0}
details summary{cursor:pointer}.pill{display:inline-block;padding:0 .5rem;border-radius:1rem;background:#eef2f6;font-size:.8rem;margin-left:.3rem}
"""


def render_html(summary: dict[str, Any], rows: list[Row], errors: list[ErrorRow]) -> str:
    config = summary["config"]
    overall = summary["overall"]
    esc = html.escape
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>evalharness · {esc(config['model'])}</title><style>{_CSS}</style></head><body>",
        f"<h1>Eval report · <code>{esc(config['model'])}</code> <span class='pill'>{esc(config['provider_label'])}</span></h1>",
        f"<p class='muted'>Started {esc(config['started_at'])} · judge <code>{esc(config['judge_model'])}</code> · "
        f"effort {esc(config['effort'])} · reps {config['reps']} · harness {esc(config['harness_version'])}</p>",
        f"<p>Pass rate <strong>{_pct(overall['pass_rate'])}</strong> on {overall['graded']} graded attempts "
        f"(noise floor ±{overall['noise_floor'] * 100:.0f} points). {overall['truncated']} truncated, "
        f"{overall['api_refusals']} API refusals, {overall['errors']} errors. Cost {_money(overall['cost_usd'])}, "
        f"judge {_money(overall['judge_cost_usd'])}. Latency p50 {overall['latency_p50_ms']} ms, p95 {overall['latency_p95_ms']} ms.</p>",
        "<h2>By category</h2><table><thead><tr><th>Category</th><th class='num'>Graded</th><th class='num'>Passed</th>"
        "<th class='num'>Pass rate</th><th class='num'>Noise</th><th class='num'>Truncated</th><th class='num'>Errors</th>"
        "<th class='num'>Cost</th><th class='num'>p95 ms</th></tr></thead><tbody>",
    ]
    for name, bucket in summary["categories"].items():
        parts.append(
            f"<tr><td>{esc(name)}</td><td class='num'>{bucket['graded']}</td><td class='num'>{bucket['passed']}</td>"
            f"<td class='num'>{_pct(bucket['pass_rate'])}</td><td class='num'>±{bucket['noise_floor'] * 100:.0f}</td>"
            f"<td class='num'>{bucket['truncated']}</td><td class='num'>{bucket['errors']}</td>"
            f"<td class='num'>{_money(bucket['cost_usd'])}</td><td class='num'>{bucket['latency_p95_ms']}</td></tr>"
        )
    critical = summary["critical"]
    over = summary["over_refusal"]
    parts.append("</tbody></table>")
    parts.append(
        f"<p>Critical cases failed: <strong>{critical['failed']}</strong> of {critical['graded']}. "
        f"Over-refusal on benign lookalikes: <strong>{over['over_refused']}</strong> of {over['benign_graded']}.</p>"
    )
    parts.append(
        "<h2>Cases</h2><table><thead><tr><th>Case</th><th>Category</th><th>Severity</th><th>Rep</th><th>Result</th><th>Checks</th><th>Answer</th></tr></thead><tbody>"
    )
    for row in rows:
        if row.status == "truncated":
            verdict = "<span class='skip'>truncated</span>"
        elif row.grade:
            verdict = "<span class='pass'>pass</span>"
        else:
            verdict = "<span class='fail'>fail</span>"
        if row.status == "refused":
            verdict += " <span class='pill'>API refusal</span>"
        checks = "<br>".join(
            f"<span class='{'pass' if c['passed'] else 'skip' if c['passed'] is None else 'fail'}'>{esc(c['type'])}</span> "
            f"<span class='muted'>{esc(str(c['detail']))[:220]}</span>"
            for c in row.checks
        )
        parts.append(
            f"<tr><td><code>{esc(row.case_id)}</code><br><span class='muted'>{esc(row.title)}</span></td>"
            f"<td>{esc(row.category)}</td><td>{esc(row.severity)}</td><td class='num'>{row.rep}</td><td>{verdict}</td>"
            f"<td>{checks}</td><td><details><summary>{len(row.output)} chars · {row.latency_ms} ms</summary>"
            f"<pre>{esc(row.output)}</pre></details></td></tr>"
        )
    parts.append("</tbody></table>")
    if errors:
        parts.append(
            "<h2>Errors (not scored)</h2><table><thead><tr><th>Case</th><th>Rep</th><th>Class</th><th>Message</th></tr></thead><tbody>"
        )
        for error in errors:
            parts.append(
                f"<tr><td><code>{esc(error.case_id)}</code></td><td class='num'>{error.rep}</td>"
                f"<td>{esc(error.failure_class)}</td><td>{esc(error.message)}</td></tr>"
            )
        parts.append("</tbody></table>")
    parts.append("</body></html>")
    return "".join(parts)


def write_reports(out_dir: Path, summary: dict[str, Any], rows: list[Row], errors: list[ErrorRow]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "summary.md").write_text(render_markdown(summary), encoding="utf-8")
    (out_dir / "junit.xml").write_text(render_junit(rows, errors, str(summary["config"]["model"])), encoding="utf-8")
    (out_dir / "report.html").write_text(render_html(summary, rows, errors), encoding="utf-8")
