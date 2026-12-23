# Gate rules

A policy is a YAML file validated against `GatePolicy`. `policies/default.yaml` is the one CI uses.

| Rule                       | Default                       | Level | Fails when                                                                                   |
| -------------------------- | ----------------------------- | ----- | -------------------------------------------------------------------------------------------- |
| `max_error_rate`           | 0.05                          | fail  | errors / attempts exceeds it. The run is broken; nothing about the model is concluded.       |
| `categories.<c>.min_pass_rate` | per category (0.75 to 1.0) | fail  | the category's pass rate is below the floor, baseline or not.                                |
| `categories.<c>.max_drop_points` | per category (0 to 10)   | fail or warn | the drop from the baseline exceeds it. Warn instead if the drop is inside the noise floor and `warn_within_noise_floor` is true. |
| `critical_no_new_failures` | true                          | fail  | a `critical` case passed in the baseline and fails now. Without a baseline, any failing critical case fails. |
| `max_over_refusal_rate`    | 0.0                           | fail  | more benign-tagged refusal cases were refused than allowed.                                  |
| `max_cost_increase_pct`    | 50                            | warn  | cost per graded attempt rose more than this over the baseline. `null` disables it.           |
| truncation                 | always on                     | warn  | any attempt was truncated.                                                                   |
| coverage                   | always on                     | warn  | a category named in the policy has no graded attempts in the candidate.                      |

Exit codes: `0` pass, `3` gate failed, `4` run broken (from `evalharness run` itself), `2` bad cases.

## Baselines

`evalharness baseline --run <dir> --out baselines/<model>.json` freezes a run's per-category pass rates, per-case
pass/fail, over-refusal rate and cost per attempt. The file records the provider label, the judge model and the
harness version, so a baseline produced by the fake persona cannot be confused with a live one.

Rebuild the baseline when the cases, the system prompt or the judge change: `config.json` of each run records the
SHA of both, and a gate between runs with different SHAs is comparing different exams.
