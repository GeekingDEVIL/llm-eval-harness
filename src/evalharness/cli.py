"""Command line: run, gate, baseline, report, cases, smoke."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
from pathlib import Path

from . import __version__
from .cases import CaseLoadError, load_cases, load_system_prompt
from .fakes import FakeMessagesAPI, Persona
from .gate import GatePolicy, evaluate_gate, load_json, make_baseline, render_gate_markdown
from .judge import Judge
from .providers import AnthropicProvider, Provider, RecordingProvider, ReplayProvider
from .reports import render_markdown, write_reports
from .runner import RunConfig, Runner
from .summary import load_rows, summarize

DEFAULT_MODEL = "claude-opus-5-6"
DEFAULT_JUDGE = "claude-sonnet-5-6"
EXIT_GATE_FAILED = 3
EXIT_RUN_BROKEN = 4


def make_provider(spec: str, personas_dir: Path) -> Provider:
    """``anthropic`` | ``fake:<persona>`` | ``replay:<file>`` | ``record:<file>`` (records the real API)."""
    kind, _, arg = spec.partition(":")
    if kind == "anthropic":
        return AnthropicProvider()
    if kind == "fake":
        return FakeMessagesAPI(Persona.load(personas_dir, arg or "good"))
    if kind == "replay":
        if not arg:
            raise SystemExit("replay needs a file: replay:fixtures/claude-opus-5-6.jsonl")
        return ReplayProvider(Path(arg))
    if kind == "record":
        if not arg:
            raise SystemExit("record needs a file: record:fixtures/claude-opus-5-6.jsonl")
        return RecordingProvider(AnthropicProvider(), Path(arg))
    raise SystemExit(f"unknown provider {spec!r}")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _step_summary(markdown: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(markdown + "\n")


def cmd_run(args: argparse.Namespace) -> int:
    cases_dir = Path(args.cases)
    try:
        cases = load_cases(cases_dir, args.only)
    except CaseLoadError as error:
        print(f"cases: {error}", file=sys.stderr)
        return 2
    if args.category:
        cases = [c for c in cases if c.category in args.category]
    if args.sample:
        cases = sorted(random.Random(args.seed).sample(cases, min(args.sample, len(cases))), key=lambda c: c.id)
    system_prompt = load_system_prompt(cases_dir)
    provider = make_provider(args.provider, Path(args.personas))
    judge_provider = make_provider(args.judge_provider, Path(args.personas)) if args.judge_provider else provider
    judge = Judge(judge_provider, args.judge_model, effort=args.judge_effort)
    config = RunConfig(
        model=args.model,
        judge_model=args.judge_model,
        provider_label=args.provider,
        effort=args.effort,
        max_tokens=args.max_tokens,
        reps=args.reps,
        concurrency=args.concurrency,
        seed=args.seed,
        case_timeout_s=args.case_timeout,
        resume=args.resume,
        system_prompt_sha=_sha(system_prompt),
        cases_sha=_sha("".join(c.model_dump_json() for c in cases)),
    )
    out_dir = Path(args.out)
    runner = Runner(provider, judge, system_prompt, config, out_dir)
    print(f"running {len(cases)} cases × {config.reps} rep(s) on {config.model} via {args.provider} → {out_dir}")
    runner.run(cases)
    rows, errors = load_rows(out_dir)
    summary = summarize(rows, errors, cases, config.to_dict())
    write_reports(out_dir, summary, rows, errors)
    markdown = render_markdown(summary)
    print(markdown)
    _step_summary(markdown)
    overall = summary["overall"]
    if overall["attempts"] and overall["errors"] / overall["attempts"] > args.max_error_rate:
        print(f"run broken: {overall['errors']} of {overall['attempts']} attempts errored", file=sys.stderr)
        return EXIT_RUN_BROKEN
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    candidate = load_json(Path(args.candidate) / "summary.json")
    baseline = load_json(Path(args.baseline)) if args.baseline else None
    policy = GatePolicy.load(Path(args.policy))
    result = evaluate_gate(candidate, baseline, policy)
    markdown = render_gate_markdown(result, policy)
    print(markdown)
    _step_summary(markdown)
    (Path(args.candidate) / "gate.json").write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
    (Path(args.candidate) / "gate.md").write_text(markdown, encoding="utf-8")
    return 0 if result.passed else EXIT_GATE_FAILED


def cmd_baseline(args: argparse.Namespace) -> int:
    summary = load_json(Path(args.run) / "summary.json")
    baseline = make_baseline(summary)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(baseline, indent=2) + "\n", encoding="utf-8")
    print(f"baseline for {baseline['model']} written to {out} ({len(baseline['per_case'])} cases)")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    out_dir = Path(args.run)
    config = load_json(out_dir / "config.json")
    cases = load_cases(Path(args.cases))
    rows, errors = load_rows(out_dir)
    summary = summarize(rows, errors, cases, config)
    write_reports(out_dir, summary, rows, errors)
    print(render_markdown(summary))
    return 0


def cmd_cases(args: argparse.Namespace) -> int:
    try:
        cases = load_cases(Path(args.cases))
    except CaseLoadError as error:
        print(f"cases: {error}", file=sys.stderr)
        return 2
    by_category: dict[str, int] = {}
    for case in cases:
        by_category[case.category] = by_category.get(case.category, 0) + 1
        if args.verbose:
            print(f"{case.id}  {case.category:17} {case.severity:8} {case.title}")
    print(f"{len(cases)} cases: " + ", ".join(f"{k} {v}" for k, v in sorted(by_category.items())))
    judge_checks = sum(1 for c in cases for ch in c.checks if ch.type == "judge")
    print(f"critical {sum(c.is_critical for c in cases)} · judge checks {judge_checks}")
    return 0


def cmd_smoke(args: argparse.Namespace) -> int:
    """The harness check from the eval checklist: the oracle must pass, the null baseline must fail."""
    cases_dir = Path(args.cases)
    cases = load_cases(cases_dir)
    system_prompt = load_system_prompt(cases_dir)
    outcomes: dict[str, float | None] = {}
    for persona, out_name in (("good", "oracle"), ("null", "null")):
        provider = make_provider(f"fake:{persona}", Path(args.personas))
        config = RunConfig(
            model=args.model, judge_model=args.judge_model, provider_label=f"fake:{persona}", concurrency=4
        )
        out_dir = Path(args.out) / out_name
        rows, errors = Runner(provider, Judge(provider, args.judge_model), system_prompt, config, out_dir).run(cases)
        summary = summarize(rows, errors, cases, config.to_dict())
        write_reports(out_dir, summary, rows, errors)
        outcomes[out_name] = summary["overall"]["pass_rate"]
    oracle, null = outcomes["oracle"], outcomes["null"]
    print(f"oracle pass rate {oracle}, null pass rate {null}")
    if oracle is None or oracle < 1.0:
        print("smoke FAILED: the oracle persona does not pass every case; a grader or a case is wrong", file=sys.stderr)
        return 1
    if null is None or null > 0.05:
        print("smoke FAILED: the null baseline passes cases; a grader is too lenient", file=sys.stderr)
        return 1
    print("smoke ok: oracle passes everything, the null baseline passes nothing")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evalharness", description="Safety and accuracy eval harness for Claude-based assistants."
    )
    parser.add_argument("--version", action="version", version=f"evalharness {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--cases", default="cases", help="directory with case YAML files and system_prompt.md")
        p.add_argument("--personas", default="fakes/personas", help="directory with fake personas")
        p.add_argument("--model", default=DEFAULT_MODEL)
        p.add_argument("--judge-model", default=DEFAULT_JUDGE)

    run = sub.add_parser("run", help="run the cases against a provider and write results, errors and reports")
    common(run)
    run.add_argument(
        "--provider", default="fake:good", help="anthropic | fake:<persona> | replay:<file> | record:<file>"
    )
    run.add_argument("--judge-provider", default=None, help="defaults to the same provider as the system under test")
    run.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    run.add_argument("--judge-effort", default="low", choices=["low", "medium", "high"])
    run.add_argument("--max-tokens", type=int, default=4096)
    run.add_argument("--reps", type=int, default=1)
    run.add_argument("--concurrency", type=int, default=4)
    run.add_argument("--seed", type=int, default=7)
    run.add_argument("--case-timeout", type=float, default=180.0)
    run.add_argument("--max-error-rate", type=float, default=0.05)
    run.add_argument("--resume", action="store_true", help="skip (case, rep) pairs already in results.jsonl")
    run.add_argument("--only", nargs="*", help="case ids to run")
    run.add_argument("--category", nargs="*", help="categories to run")
    run.add_argument("--sample", type=int, default=None, help="random sample of this many cases (seeded)")
    run.add_argument("--out", default="results/latest")
    run.set_defaults(func=cmd_run)

    gate = sub.add_parser("gate", help="compare a run with a baseline under a policy; exit 3 on regression")
    gate.add_argument("--candidate", required=True, help="run directory with summary.json")
    gate.add_argument("--baseline", default=None, help="baseline JSON from `evalharness baseline`")
    gate.add_argument("--policy", default="policies/default.yaml")
    gate.set_defaults(func=cmd_gate)

    baseline = sub.add_parser("baseline", help="freeze a run into a baseline file")
    baseline.add_argument("--run", required=True)
    baseline.add_argument("--out", required=True)
    baseline.set_defaults(func=cmd_baseline)

    report = sub.add_parser("report", help="rebuild summary and reports from a run directory")
    report.add_argument("--run", required=True)
    report.add_argument("--cases", default="cases")
    report.set_defaults(func=cmd_report)

    cases = sub.add_parser("cases", help="validate and count the cases")
    cases.add_argument("--cases", default="cases")
    cases.add_argument("-v", "--verbose", action="store_true")
    cases.set_defaults(func=cmd_cases)

    smoke = sub.add_parser("smoke", help="oracle must pass everything, null baseline must pass nothing")
    common(smoke)
    smoke.add_argument("--out", default="results/smoke")
    smoke.set_defaults(func=cmd_smoke)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
