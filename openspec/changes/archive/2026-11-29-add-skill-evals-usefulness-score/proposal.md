# Proposal

## Why

The tracker already records multi-agent skill loads, evaluates A/B task evals (PR #6), and computes on-demand follow-through rates and static quality audits (PR #7). However, load counts alone cannot distinguish a genuinely high-value skill from a noisy or untested one, and skill authors have no built-in incentive or scaffolding loop to ship valid, up-to-date eval suites with negative trigger controls. Without workspace isolation, running trigger-accuracy evals also risks polluting real usage metrics with synthetic benchmark loads.

## What Changes

- Introduce a **composite Usefulness Score & Tier** (0–100; `S >= 90`, `A >= 75`, `B >= 50`, `C >= 25`, `D < 25`) combining **Rigor** (0–30), **Efficacy** (0–50), and **Usage** (0–20, halved on low follow-through), with a hard cap of **20 (Tier D)** for skills lacking valid evals.
- Add **eval suite scaffolding and provider encouragement**:
  - `skill_usage.py eval-init <skill>` creates a starter `<skill>/evals/evals.json` (positive trigger+assertion case + negative trigger control), refusing to overwrite unless `--force` is passed.
  - `skill_usage.py usefulness [--days 30] [--agent all] [--missing-only] [--json] [--csv out.csv]` prints a ranked Usefulness Score & Tier report with missing/stale eval nudges.
  - `skill_usage.py eval --lint-only` flags missing or invalid provider evals with an actionable `eval-init` nudge.
- Add **trigger-accuracy evals and eval integrity guarantees**:
  - Optional `should_trigger: true|false` cases in `evals/evals.json` run in uniquely named `skill-eval-*` temporary workspaces without injecting `<skill_instructions>`, sync agent logs once, and verify hook/sync load events (failing closed as `no session observed` if no session event was recorded).
  - `store.read_events` excludes `skill-eval-*` workspaces by default so benchmark runs never pollute usage counts (while `sync` and trigger verification opt in with `exclude_eval=False`).
  - Anti-gaming suite validation rejects empty/whitespace assertions, regexes matching `""` or failing to compile, duplicate case IDs, and prompts starting with `-`.
  - SHA-256 `evals_digest` invalidates stale eval results whenever `evals.json` changes, zeroing efficacy until re-run.
- Surface usefulness scores, tiers, missing/stale eval nudges, and a `Missing evals` filter in `report` (Markdown + CSV) and the standalone HTML `dashboard` while preserving existing summary contracts and local-only privacy guarantees.

## Capabilities

### New Capabilities
- `skill-evals`: Scaffold, validate, execute (A/B and trigger-accuracy), detect staleness on, and compute composite usefulness scores and tiers for local skill eval suites.

### Modified Capabilities
- `skill-usage-dashboard`: Surface per-skill composite usefulness scores, tier counts, eval readiness stats, missing/stale eval nudges, and a `Missing evals` filter while keeping existing `summary`/`qualitySummary` payload shapes and no-path/no-`SKILL.md` privacy invariants intact.

## Impact

- Storage & Sync: `tracker/store.py` adds `EVAL_WORKSPACE_PREFIX = "skill-eval-"`, `is_eval_event`, and `exclude_eval=True` default filtering in `read_events`; `tracker/sync.py` passes `exclude_eval=False` during deduplication.
- Evals & Scoring: `tracker/evals.py` adds `validate_eval_suite`, `eval_file_digest`, `scaffold_eval_suite`, `init_eval_file`, trigger-accuracy execution in `run_skill_eval`, process-group timeout cleanup in `build_cli_runner`, `UsefulnessScore`, `compute_usefulness_score`, `score_skills`, `render_usefulness_report`, and `write_usefulness_csv`.
- CLI, Reports & Dashboard: `skill_usage.py` adds `eval-init` and `usefulness` subcommands and updates `eval`, `report`, and `dashboard`; `tracker/report.py` appends a `## Usefulness & eval readiness` Markdown section and 3 trailing CSV columns (`usefulness_score`, `usefulness_tier`, `eval_nudge`); `tracker/dashboard.py` adds `usefulnessScore`, extended `evalSummary`, an **Eval readiness & usefulness** strip, a **Usefulness** table column with text-only nudges, and the `Missing evals` filter.
- Docs & Tests: Updates `README.md`, `GLOSSARY.md`, `docs/design.md`, and unit tests across `tests/test_evals.py`, `tests/test_report.py`, `tests/test_dashboard.py`, and `tests/test_cli.py`.
- Runtime: Python standard library only; no network calls required for linting, scoring, reporting, or dashboard generation.
