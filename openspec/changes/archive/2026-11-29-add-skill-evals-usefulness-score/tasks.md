# Tasks

## 1. Store and sync eval-workspace filtering

- [x] 1.1 Add `EVAL_WORKSPACE_PREFIX = "skill-eval-"`, `is_eval_event`, and default `exclude_eval=True` filtering in `tracker/store.py` (`read_events`).
- [x] 1.2 Pass `exclude_eval=False` in `tracker/sync.py` when loading existing events for timestamp deduplication.

## 2. Core eval validation, scaffolding, trigger accuracy, staleness, and usefulness scoring

- [x] 2.1 Extend `tracker/evals.py` with scoring constants, `EvalCase.should_trigger`, `eval_file_digest` (SHA-256), `validate_eval_suite` (anti-gaming checks), `scaffold_eval_suite`, `init_eval_file`, and `LintResult.eval_issues`.
- [x] 2.2 Implement hook/sync-verified trigger-accuracy cases in `run_skill_eval` (`skill-eval-*` temp workspaces without `<skill_instructions>`, single `sync_fn` pass, fail-closed `"no session observed"`), record `evals_digest` and trigger stats on `EvalRunResult`, and harden `build_cli_runner` with process-group timeout cleanup.
- [x] 2.3 Implement `UsefulnessScore`, `tier_for_score`, `compute_usefulness_score`, `score_skills`, `render_usefulness_report`, and `write_usefulness_csv` with the 20-point un-evaluated cap (rigor and efficacy withheld until a fresh eval run completes), staleness zeroing, A/B benefit lift, trigger scaling, and low follow-through halving.
- [x] 2.4 Add comprehensive unit tests in `tests/test_evals.py` covering scoring math, staleness detection, anti-gaming validation, `init_eval_file`, trigger verification, `skill-eval-*` exclusion, and Markdown/CSV rendering.

## 3. CLI, report, and dashboard integration

- [x] 3.1 Add `eval-init` and `usefulness` subcommands to `skill_usage.py`, add missing/invalid provider eval nudges to `eval --lint-only`, wire `data_dir` and `sync_fn` into `eval`, and pass usefulness/evals options into `report` and `dashboard`.
- [x] 3.2 Update `tracker/report.py` to attach `usefulness_score`, append the `## Usefulness & eval readiness` Markdown section (preserving existing tables/headers), and append trailing CSV columns `usefulness_score`, `usefulness_tier`, `eval_nudge`.
- [x] 3.3 Update `tracker/dashboard.py` to include per-skill `usefulnessScore`, extended `evalSummary` (`missingEvalsSkills`, `staleEvalsSkills`, `avgUsefulnessScore`, `tierCounts`), the **Eval readiness & usefulness** strip, the **Usefulness** column with text-only `.note` nudges, and the `Missing evals` filter while preserving `summary`/`qualitySummary` shapes and zero path/`SKILL.md` leakage.
- [x] 3.4 Add CLI, report, and dashboard unit tests in `tests/test_cli.py`, `tests/test_report.py`, and `tests/test_dashboard.py`.

## 4. Documentation and OpenSpec alignment

- [x] 4.1 Update `README.md` (How It Works, Architecture, Use, and dashboard filter docs) to document `eval-init`, `usefulness`, composite usefulness scoring/tiers, `should_trigger` trigger cases, staleness digest, and the `Missing evals` filter cleanly alongside PR #6 and PR #7 docs.
- [x] 4.2 Update `GLOSSARY.md` with concise definitions for **Eval**, **Usefulness score**, **Tier**, and **Stale eval**.
- [x] 4.3 Update `docs/design.md` with the usefulness scoring model, trigger evals, staleness digest, and eval-workspace exclusion reconciled with PR #6 and PR #7.
- [x] 4.4 Author the unified OpenSpec change artifacts in `openspec/changes/add-skill-evals-usefulness-score/` (`proposal.md`, `design.md`, `specs/skill-evals/spec.md`, `specs/skill-usage-dashboard/spec.md`, `tasks.md`, `.openspec.yaml`).
