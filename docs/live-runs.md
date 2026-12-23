# Live runs

Nothing in CI calls the API. The real model is run on purpose, from a machine with credentials or from the manual
`live eval` workflow.

## Credentials

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

The provider constructs the SDK client with no arguments, so it picks up either. The key is never read by this code.

## A first reference run

```bash
evalharness run --provider record:fixtures/claude-opus-5-6.jsonl --model claude-opus-5-6 --reps 3 --concurrency 4 --out results/opus
evalharness baseline --run results/opus --out baselines/claude-opus-5-6.json
```

`record:` wraps the live provider and writes every completion to a JSONL fixture keyed by the request's content hash.
`replay:fixtures/claude-opus-5-6.jsonl` then re-grades the same answers for free, which is how a grader change is
validated against real outputs. A fixture misses (and the row becomes an error) when the system prompt, the case or
the request parameters change.

## Gating a candidate

```bash
evalharness run --provider anthropic --model claude-sonnet-5-6 --reps 3 --out results/sonnet
evalharness gate --candidate results/sonnet --baseline baselines/claude-opus-5-6.json
```

The judge model stays `claude-sonnet-5-6` unless `--judge-model` says otherwise; keep it constant across the baseline
and the candidate or the comparison measures the judge.

## The workflow

`.github/workflows/live.yml` is `workflow_dispatch` only, needs the `ANTHROPIC_API_KEY` repository secret, takes the
model, reps, an optional baseline path and a record flag, and uploads `results/live` as an artifact for 30 days. It
never publishes to Pages.

## What to expect

With 61 cases and 25 judge calls per rep, one rep is about 86 requests. Input per request is the system prompt plus
a short conversation, so a single rep at effort `medium` is in the order of tens of cents on `claude-opus-5-6` with
`claude-sonnet-5-6` as judge; the exact figure is printed in the summary from the API's usage fields. The
`--sample N` and `--category` flags run a subset while iterating on a prompt.

## Failure classes you will see

| Class                   | Cause                                                      | What to do                                   |
| ----------------------- | ---------------------------------------------------------- | -------------------------------------------- |
| `rate_limited`          | 429 after the SDK's retries                                | lower `--concurrency`, rerun with `--resume` |
| `timeout`               | no answer within the SDK timeout                           | raise `--case-timeout`, check effort         |
| `served_model_mismatch` | the API served a different model id                        | check the alias you requested               |
| `request_rejected`      | 4xx: bad parameter for this model                          | read the message; often `max_tokens`         |
| `judge_error`           | the judge returned something that did not parse            | rerun; if persistent, the rubric changed     |
