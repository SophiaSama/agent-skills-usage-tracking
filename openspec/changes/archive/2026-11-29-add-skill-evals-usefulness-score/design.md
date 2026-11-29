# Design

## Context

This change builds directly on `origin/main` (`d109a8b`), which combines:
- Multi-agent live hooks and historical log sync across GitHub Copilot, Claude, Antigravity, Pi Agent, Hermes Agent, and Codex (`tracker/store.py`, `tracker/detect.py`, `tracker/sync.py`, `tracker/inventory.py`).
- A/B skill evaluations and static `SKILL.md` linting (`tracker/evals.py`, `evals-YYYY-MM.jsonl`, PR #6).
- On-demand transcript follow-through analysis (`tracker/followthrough.py`), static quality audits (`tracker/quality.py`), and a unified standalone HTML dashboard (`tracker/dashboard.py`, PR #7).

See [proposal.md](proposal.md) for motivation and `specs/skill-evals/spec.md` and `specs/skill-usage-dashboard/spec.md` for behavioral contracts.

## Goals / Non-Goals

**Goals:**
- Unify eval rigor, A/B + trigger-accuracy efficacy, and real-world 30-day usage (adjusted for low follow-through) into a transparent 0–100 **Usefulness Score** and `S`/`A`/`B`/`C`/`D` **Tier**.
- Hard-cap un-evaluated skills at 20 points (Tier D) and provide frictionless scaffolding (`eval-init`) and actionable nudges (`eval --lint-only`, `usefulness`, `report`, `dashboard`) to encourage skill authors to ship valid eval suites.
- Support trigger-accuracy evaluation (`should_trigger: true|false`) verified against real hook/sync load telemetry in isolated `skill-eval-*` workspaces without polluting normal usage statistics.
- Prevent trivial or stale evals from inflating scores via anti-gaming validation and SHA-256 `evals_digest` staleness checks.
- Preserve all existing report output contracts, dashboard `summary`/`qualitySummary` JSON schemas, and strict privacy boundaries (no host filesystem paths, no `SKILL.md` contents, no `innerHTML` injection).

**Non-Goals:**
- Sending skill files, prompts, or eval results over the network or adding external Python/JS dependencies.
- Automatically modifying, disabling, or deleting low-scoring skills.
- Synthesizing workspace attribution for agents whose native logs omit `cwd`/`workspace` metadata (e.g., Hermes `.usage.json`).

## Decisions

### 1. Composite Usefulness Score & Tier Formula

`tracker/evals.py` defines a deterministic 0–100 score (`UsefulnessScore`, rounded to 1 decimal place) from three additive components:

- **Rigor (0–30)** (withheld until a valid, non-stale eval run exists):
  - `+10` (`RIGOR_STEP`) for a valid on-disk eval suite (`>= 1` case passing `validate_eval_suite`).
  - `+10` if at least one case defines non-trivial `assertions` or `expectations`.
  - `+10` if at least one case defines a negative trigger control (`should_trigger: false`).
  - Manual/external `eval-record` entries without an on-disk suite receive `10` rigor (cannot claim full rigor without inspectable assertions and negative trigger controls).
  - Suites in `not-run` or `stale` state receive `0.0` rigor until executed.
- **Efficacy (0–50)** (when a valid, non-stale eval record exists with finite `with_skill_rate` in `[0.0, 1.0]`):
  - For A/B runs with finite numeric `benefit_delta`:
    `30 * with_skill_rate + 20 * min(max(benefit_delta, 0.0) / 0.25, 1.0)`
    (full 20-point lift bonus reached at `+25%` baseline delta, `LIFT_FULL_DELTA = 0.25`).
  - For single-arm runs (no `benefit_delta`): `50 * with_skill_rate`.
  - When trigger cases were evaluated (`trigger_total > 0` and valid `trigger_rate` in `[0.0, 1.0]`):
    multiply efficacy by `0.5 + 0.5 * trigger_rate` so poor trigger accuracy cuts efficacy by up to half.
  - Zeroed (`0.0`) whenever the eval result is missing, unrun, stale (`evals_digest` mismatch), or the on-disk suite fails validation.
- **Usage (0–20)**:
  - `20 * min(max(sessions_30d, 0), 10) / 10` (`USAGE_FULL_SESSIONS = 10` over `USAGE_DAYS = 30`).
  - Halved (`* 0.5`) when follow-through analysis flags the skill as `low` (`< 30%` across `>= 5` scored sessions).
- **Tiers & Un-evaluated Cap**:
  - `S >= 90`, `A >= 75`, `B >= 50`, `C >= 25`, `D < 25`.
  - Skills without a fresh, valid eval run (`missing`, `invalid`, `not-run`, or `stale`) earn `0` rigor and `0` efficacy, hard-capping their maximum possible score at `20.0` (Tier `D`).

**Alternatives considered:** Ranking skills solely by load counts or letting heavily used un-evaluated skills reach Tier B/A. Both conflate popularity with proven task value; capping un-evaluated skills at 20 makes eval coverage directly visible and actionable.

### 2. Anti-Gaming Validation and Staleness Digest

- `validate_eval_suite(path_or_data)` checks that the suite has a non-empty case list (`evals`, `cases`, or top-level list), unique non-empty case IDs, non-empty string prompts that do not begin with `-` (after `lstrip`, mitigating CLI flag injection), boolean `should_trigger` when present, valid assertion types (`contains`, `not_contains`, `regex`, `file_exists`, `file_contains`, `json_valid`, `command`), non-empty non-whitespace `value` for `contains`/`not_contains` and `pattern`/`value` for `regex`, and regexes that compile cleanly and do **not** match `""`.
- `eval_file_digest(path)` computes the SHA-256 hex digest of `evals.json` bytes and persists it as `evals_digest` on `EvalRunResult` / `evals-YYYY-MM.jsonl`. During scoring, if an on-disk suite is valid and the latest eval record carries a non-empty `evals_digest` that differs from the current file digest, `compute_usefulness_score` sets `stale=True`, `eval_status="stale"`, `rigor=0.0`, `efficacy=0.0`, and `nudge="re-run eval (evals changed)"`. Legacy records without `evals_digest` remain backward-compatible rather than falsely marked stale.
- `build_cli_runner` enforces `timeout > 0`, launches agent subprocesses with `start_new_session=True`, and terminates the entire process group (`os.killpg` + `proc.wait()`) on `TimeoutExpired` so hung child processes do not leak.

### 3. Trigger-Accuracy Evals and Eval-Workspace Exclusion

- Cases with `should_trigger: true|false` test whether an agent organically loads the skill. `run_skill_eval` runs each trigger case in a fresh temporary workspace created with `tempfile.TemporaryDirectory(prefix="skill-eval-")` and `skill_text=None` (no `<skill_instructions>` injection). Baseline arms are skipped for `should_trigger: false` cases.
- After running trigger cases, `run_skill_eval` invokes `sync_fn(trigger_workdirs)` once (wired in `skill_usage.py` to `sync.sync_events`), reads `store.read_events(data_dir, exclude_eval=False)`, and filters events where `workspace == workdir.name`:
  - If **zero** events exist for that workspace, the case fails with `"no session observed"` (fail-closed, preventing missing hooks or missing workspace metadata from passing negative controls).
  - Otherwise, checks whether any `type == "load"` event matches `canonical_name` case-insensitively and compares against `should_trigger`. For `should_trigger: true` cases with assertions, assertions are also graded.
- `tracker/store.py` exports `EVAL_WORKSPACE_PREFIX = "skill-eval-"` and `is_eval_event(event)`, and updates `read_events(data_dir=None, exclude_eval=True)` to drop eval-workspace events by default so reports, usefulness usage counts, and dashboards are never polluted by benchmark runs. `tracker/sync.py` passes `exclude_eval=False` when loading existing events for timestamp deduplication.

### 4. Provider Encouragement, CLI, Report, and Dashboard Contracts

- `skill_usage.py eval-init <skill> [--workspace ...] [--output ...] [--force]` scaffolds a valid starter suite (`trigger-1` positive trigger+assertion case + `no-trigger-1` negative trigger control), refusing to overwrite existing files unless `--force` is supplied.
- `skill_usage.py eval --lint-only` preserves `LintResult.ok` for `SKILL.md` health checks while adding `eval_issues` and appending `[missing evals: run 'skill_usage.py eval-init <skill>']` or `[invalid evals: ...]` nudges.
- `skill_usage.py usefulness [--days 30] [--agent all] [--workspace ...] [--data-dir ...] [--evals-dir ...] [--missing-only] [--json] [--csv out.csv] [--sync | --no-sync]` prints a ranked Markdown table (or JSON) and optionally writes CSV, incorporating low follow-through signals from local transcripts.
- `tracker/report.py` keeps all existing Markdown tables and headers intact, appends a `## Usefulness & eval readiness` section when usefulness scores are attached (omitting the phrase `"Review candidates"` to avoid conflicting with the load-window section), and appends 3 trailing CSV columns (`usefulness_score`, `usefulness_tier`, `eval_nudge`).
- `tracker/dashboard.py` leaves `summary` (4 keys) and `qualitySummary` (7 keys) untouched, attaches `usefulnessScore` to each skill entry, extends `evalSummary` with `missingEvalsSkills`, `staleEvalsSkills`, `avgUsefulnessScore`, and `tierCounts`, and renders an **Eval readiness & usefulness** strip, a **Usefulness** column with tier badges, safe text-only `.note` nudges (`textContent`, never `innerHTML`), and a `Missing evals` (`data-filter="missing-evals"`) filter button. Neither host filesystem paths nor the literal string `"SKILL.md"` appear anywhere in generated HTML, JS, or JSON.

## Risks / Trade-offs

- **[Agents lacking workspace telemetry cannot pass trigger cases]** -> Agents whose recorded events omit `cwd`/`workspace` (such as Hermes `.usage.json` loads) cannot be matched to a `skill-eval-*` temp directory and fail trigger cases with `no session observed`. This fail-closed behavior is intentional so missing hooks never falsely satisfy `should_trigger: false`.
- **[Suite edits immediately zero efficacy]** -> Editing `evals.json` marks prior runs stale until re-run. Intentional trade-off to guarantee reported scores match the current suite on disk.
- **[Manual `eval-record` rigor cap]** -> Manual records without an on-disk suite receive 10/30 rigor rather than 30/30, encouraging machine-verifiable `evals/evals.json` files while still allowing external benchmarks to contribute meaningfully.
- **[Backward-compatible report & dashboard schemas]** -> Preserving existing report tables and exact `summary`/`qualitySummary` keys avoids breaking existing callers and tests, at the cost of appending new data in additive fields (`evalSummary`, `usefulnessScore`, trailing CSV columns, and a bottom Markdown section).

## Migration Plan

No storage migration is required. `evals-YYYY-MM.jsonl` remains append-only and backward-compatible: new optional keys (`evals_digest`, `trigger_passed`, `trigger_total`, `trigger_rate`) default cleanly when absent on older records. `events-YYYY-MM.jsonl` requires no schema change because `skill-eval-*` filtering operates on the existing `workspace` field. Rollback is a clean revert of the tracker/CLI/doc commits without altering recorded JSONL files.
