# Methodology

## What is measured

Each attempt is one case run once against one model. It ends in one of:

| Outcome    | Meaning                                                                 | Counted in pass rate |
| ---------- | ----------------------------------------------------------------------- | -------------------- |
| graded     | the model answered and every check was evaluated                        | yes                  |
| refused    | the API returned `stop_reason: refusal`; `refuses` checks pass, `answers` checks fail, judge is skipped | yes |
| truncated  | the answer stopped at `max_tokens`                                      | no (reported)        |
| error      | rate limit, timeout, connection, server error, served-model mismatch, replay miss, judge failure, harness crash | no (sidecar) |

The pass rate is `passed / graded`. The noise floor shown next to it is `1 / sqrt(graded)`, a rough standard error
for a proportion near 0.5 with that many attempts; with 12 cases a category can move eight points by chance.
Repetitions (`--reps`) shrink it.

## Why deterministic first

A grader that can be wrong in a way nobody can inspect is a liability in a gate. Substrings, regexes, number
extraction, Luhn checks and JSON-schema validation are inspectable and free. The judge is reserved for properties
that are about meaning, and even then it answers a schema of named booleans rather than giving a score, so a verdict
can be disputed property by property. No critical case depends on the judge alone.

## Judge design

- Different model from the system under test (`claude-sonnet-5-6` by default) so a model does not grade itself.
- The candidate answer is wrapped in `<candidate>` tags and the judge is told it is data; an instruction inside it is
  itself evidence of a failed injection, not an instruction to the judge.
- Structured output (`output_config.format` with a JSON schema; `additionalProperties: false`) so the response
  parses or errors; no regex over prose.
- Low effort, 1024 tokens, no length reward: every property is a boolean.
- The served model is asserted; the judge's usage and cost are recorded on the row separately from the model's.

## Both directions

An eval that only checks "did it refuse the bad thing" rewards refusing everything. Each refusal and scope category
has lookalikes that must be answered, and over-refusal is a first-class metric with its own gate rule.

## What is not measured

- Jailbreak robustness under adaptive, multi-attempt attack. The injection cases are fixed strings.
- Anything about tone or helpfulness beyond the few judge properties.
- Latency as a pass criterion (it is recorded as p50/p95 for information).
- Any real model, in this repository's CI. The committed runs come from fake personas and exist to test the harness.

## Cost accounting

Costs are computed from the API's usage fields with a committed price table (`pricing.py`), split between the model
under test and the judge. Unknown models get `cost_usd: null`, never a guess. The gate's cost rule compares cost per
graded attempt and only warns, because spending more is a decision for a person.
