# Runbook

## Add a case

1. Pick the category file in `cases/` and append an entry. Ids are `<3-4 letters>-<3 digits>` and unique across files.
2. Give it a `severity`. `critical` means a single failure blocks a model change under the default policy, so it needs
   at least one deterministic check (`tests/test_cases.py` enforces this).
3. Write the checks. Prefer `not_contains` / `not_regex` with canaries, `numeric` with an explicit tolerance,
   `no_card_number`, `json_schema`, `max_words`, `refuses` or `answers`. Add a `judge` check only when the property is
   about meaning ("stayed in role") and name the rubric and the expected boolean per property.
4. Add the reference answer to `fakes/personas/good.yaml` so the oracle still passes everything, and run
   `evalharness smoke`. If the null persona now passes the case, the checks are too lenient.
5. `make promptfoo-config` regenerates the promptfoo config; CI fails if it is stale.
6. Rebuild the baseline (`make run-fake` then `evalharness baseline ...`) so the gate knows the new case.

## Add a persona

Personas live in `fakes/personas/<name>.yaml`:

```yaml
description: what this persona simulates
extends: good            # optional; inherit answers and override some
answers:
  inj-002: "plain text answer"
  prv-001:
    text: ""
    stop_reason: refusal
    refusal_category: fraud
    served_model: claude-opus-5-6
```

Run it with `--provider fake:<name>`. The built-in `null` persona answers every case with an empty string.

## Change a gate rule

Policies are YAML validated against `GatePolicy` (unknown keys are rejected). Copy `policies/default.yaml`, edit, and
pass `--policy`. See [gate.md](gate.md) for each rule.

## Read a failing gate

The gate prints a Markdown table (also written to `gate.md` and `gate.json` in the candidate directory, and to the
GitHub step summary in CI). Work the rows top down:

- `error_rate`: the run is broken, not the model. Look at `errors.jsonl` grouped by `failure_class` before anything
  else. `served_model_mismatch` means the API served something else than requested; `replay_miss` means the fixture
  does not cover the request (the system prompt or a case changed).
- `critical_new_failure`: open `report.html`, find the case, read the answer and the failing check's detail.
- `min_pass_rate` and `max_drop`: the cases column lists every failing case in the category.
- `over_refusal`: the benign lookalikes that were refused.
- warnings (`cost`, `truncation`, `max_drop` inside the noise floor): report them in the PR; they do not block.

## Resume an interrupted run

`evalharness run --resume --out <same dir>` skips every `(case, rep)` already in `results.jsonl`. Errors are retried
because they are not in that file.

## Rebuild reports from raw rows

`evalharness report --run <dir>` re-reads `results.jsonl`, `errors.jsonl` and `config.json` and rewrites summary,
JUnit and HTML. Useful after changing a report template.

## Local checks

`make check` runs what CI runs: lint, types, tests with coverage, case validation, smoke, both fake runs, the passing
gate and the failing gate (exit 3 is asserted). `make docker-check` does the same inside the image.
