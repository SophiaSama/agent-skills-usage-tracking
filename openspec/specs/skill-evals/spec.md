# skill-evals Specification

## Purpose

This capability scaffolds, validates, executes (A/B task cases and trigger-accuracy cases), tracks staleness for, and scores local skill evaluation suites, combining eval rigor, efficacy, and real-world usage into a composite Usefulness Score and Tier without polluting recorded usage events. All execution and scoring are local-only using Python standard library, and never automatically modify, disable, or delete skills.

## Requirements

### Requirement: Compute composite Usefulness Score and Tier
The tracker SHALL compute a 0–100 composite `UsefulnessScore` (rounded to 1 decimal place) and letter `Tier` (`S >= 90`, `A >= 75`, `B >= 50`, `C >= 25`, `D < 25`) for each inventoried skill from Rigor (0–30), Efficacy (0–50), and Usage (0–20). Rigor and Efficacy SHALL be withheld (`0.0`) until a fresh, valid, non-stale eval run exists, hard-capping skills without a fresh valid eval run at 20 points (Tier D).

#### Scenario: Skill with full A/B evals, negative trigger control, and healthy usage
- **WHEN** a skill has a valid on-disk eval suite containing non-trivial assertions or expectations (`+10` base suite, `+10` assertions/expectations) and at least one negative trigger control (`should_trigger: false`, `+10`), a fresh eval record matching its SHA-256 digest with `with_skill_rate = 1.0`, `benefit_delta >= 0.25`, `trigger_rate = 1.0`, and at least 10 distinct sessions in the last 30 days without low follow-through
- **THEN** the tracker computes Rigor `30.0`, Efficacy `50.0`, Usage `20.0`, total score `100.0`, Tier `S`, `eval_status = "evaluated"`, and an empty nudge

#### Scenario: Rigor breakdown for evaluated on-disk suites
- **WHEN** a valid on-disk eval suite has a fresh matching eval run
- **THEN** Rigor awards `+10` for having `>= 1` valid case, `+10` if at least one case defines non-trivial `assertions` or `expectations`, and `+10` if at least one case defines `should_trigger: false`

#### Scenario: Skill without a fresh eval run is capped at 20 (Tier D)
- **WHEN** a skill has no valid eval suite and no valid eval record (`missing`), or has a valid unrun eval suite (`not-run`), or has an `invalid` or `stale` suite, even with 10 or more sessions in the last 30 days
- **THEN** the tracker computes Rigor `0.0`, Efficacy `0.0`, Usage at most `20.0`, total score at most `20.0`, Tier `D`, and the corresponding nudge (`"add evals/evals.json"` when missing, `"run eval to unlock score"` when `not-run`, `"re-run eval (evals changed)"` when `stale`, or `"fix evals.json validation errors"` when `invalid`)

#### Scenario: Single-arm eval and manual eval-record scoring
- **WHEN** a skill has a valid manual `eval-record` without an on-disk eval suite and without `benefit_delta`
- **THEN** the tracker awards Rigor `10.0` (capped without inspectable on-disk assertions and negative controls) and Efficacy `50.0 * with_skill_rate`

#### Scenario: A/B efficacy with baseline lift and trigger-accuracy scaling
- **WHEN** a fresh eval record includes finite `benefit_delta` and evaluated trigger cases (`trigger_total > 0`)
- **THEN** the tracker computes base efficacy as `30.0 * with_skill_rate + 20.0 * min(max(benefit_delta, 0.0) / 0.25, 1.0)` (reaching full 20-point lift bonus at `LIFT_FULL_DELTA = 0.25`) and scales it by `0.5 + 0.5 * trigger_rate`

#### Scenario: Low follow-through halves usage points
- **WHEN** a skill is flagged with low follow-through (`< 30%` across `>= 5` scored sessions)
- **THEN** its Usage component (`20.0 * min(sessions_30d, 10) / 10` over the last 30 days) is halved

#### Scenario: Corrupt or out-of-range eval record is ignored
- **WHEN** an eval record has a non-numeric, boolean, non-finite, or out-of-`[0.0, 1.0]` `with_skill_rate`
- **THEN** the tracker ignores that eval record when computing efficacy, rigor, and status

### Requirement: Scaffold starter eval suites with eval-init
The tracker SHALL provide `skill_usage.py eval-init <skill>` to create a starter `<skill>/evals/evals.json` (or explicit `--output` path) containing both a positive trigger+assertion case and a negative trigger control (`should_trigger: false`), refusing to overwrite an existing file unless `--force` is supplied.

#### Scenario: Initialize eval suite for an inventoried skill
- **WHEN** a user runs `skill_usage.py eval-init <skill>` for an inventoried skill without an existing `evals/evals.json`
- **THEN** the CLI writes a valid starter `evals/evals.json` with a positive `should_trigger: true` assertion case and a negative `should_trigger: false` case, prints the created path, and exits `0`

#### Scenario: Refuse overwrite unless forced
- **WHEN** the target eval file already exists and `--force` is not passed
- **THEN** the CLI leaves the file untouched, prints an error to stderr, and exits `1`; passing `--force` overwrites the file and exits `0`

#### Scenario: Unknown skill fails clearly
- **WHEN** a user runs `skill_usage.py eval-init <unknown-skill>` without `--output`
- **THEN** the CLI prints an error to stderr and exits `1`

### Requirement: Validate eval suites against gaming and flag issues in lint
The tracker SHALL validate eval suites to reject trivial, malformed, or unsafe definitions and SHALL surface missing or invalid provider evals in `eval --lint-only` with an actionable `eval-init` nudge.

#### Scenario: Anti-gaming validation rejects invalid suites
- **WHEN** an eval suite has an empty case list, duplicate or empty case IDs, a prompt starting with `-` (after `lstrip`), a non-boolean `should_trigger`, an unsupported assertion type (outside `contains`, `not_contains`, `regex`, `file_exists`, `file_contains`, `json_valid`, `command`), an empty/whitespace-only `contains`/`not_contains` value, or a `regex` pattern that fails to compile or matches `""`
- **THEN** `validate_eval_suite` returns descriptive validation errors and scoring treats the suite as `eval_status = "invalid"` with `rigor = 0.0`, `efficacy = 0.0`, and nudge `"fix evals.json validation errors"`

#### Scenario: Lint nudges missing or invalid provider evals
- **WHEN** a user runs `skill_usage.py eval --lint-only`
- **THEN** skills with valid provider evals keep the `[has evals]` indicator, skills lacking provider evals append `[missing evals: run 'skill_usage.py eval-init <skill>']`, and skills with invalid provider evals append `[invalid evals: ...]` while preserving `LintResult.ok` for `SKILL.md` checks

### Requirement: Invalidate stale eval results via evals_digest
The tracker SHALL record the SHA-256 hex digest of `evals.json` as `evals_digest` on every eval run and SHALL invalidate rigor and efficacy whenever the on-disk suite no longer matches that digest, while remaining backward-compatible with legacy records that lack `evals_digest`.

#### Scenario: Editing evals.json marks previous run stale
- **WHEN** a skill's `evals.json` is modified after an eval run recorded a non-empty `evals_digest`
- **THEN** `compute_usefulness_score` sets `stale = True`, `eval_status = "stale"`, `rigor = 0.0`, `efficacy = 0.0`, and nudge `"re-run eval (evals changed)"` until the suite is re-run

#### Scenario: Legacy eval records without evals_digest remain valid
- **WHEN** an older record in `evals-YYYY-MM.jsonl` omits `evals_digest`
- **THEN** the tracker does not falsely mark it stale and scores it normally

### Requirement: Execute trigger-accuracy evals in isolated workspaces
The tracker SHALL support optional `should_trigger: true|false` cases in `evals/evals.json`, running them in uniquely named `skill-eval-*` temporary workspaces without injecting `<skill_instructions>`, syncing agent logs once, and verifying recorded hook/sync load events.

#### Scenario: Positive and negative trigger verification
- **WHEN** `run_skill_eval` executes cases with `should_trigger: true` or `should_trigger: false`
- **THEN** each case runs in a `skill-eval-*` temp workspace with `skill_text=None`, triggers a single `sync_fn` pass afterward, checks `store.read_events(data_dir, exclude_eval=False)` for `workspace == workdir.name`, grades whether the target skill loaded as expected (plus assertions for `should_trigger: true`), skips baseline arms for `should_trigger: false`, and records `trigger_passed`, `trigger_total`, and `trigger_rate`

#### Scenario: Fail closed when no session is observed
- **WHEN** no events at all are recorded for a trigger case's `skill-eval-*` workspace (including agents whose events omit `cwd`/`workspace`, such as Hermes `.usage.json` loads)
- **THEN** the trigger case fails with `"no session observed"` rather than passing a negative control by absence of telemetry

#### Scenario: CLI runner subprocess timeout cleans up process group
- **WHEN** a CLI eval runner subprocess exceeds its positive timeout (`timeout > 0`)
- **THEN** the tracker terminates the entire isolated process group (`start_new_session=True`, `os.killpg` + `proc.wait()`) cleanly

### Requirement: Exclude eval-run workspaces from usage reads by default
The tracker SHALL exclude events whose `workspace` starts with `skill-eval-` from `store.read_events` by default so benchmark runs never pollute usage counts, while allowing log sync and trigger verification to read them explicitly.

#### Scenario: Default event reads omit eval workspaces
- **WHEN** `store.read_events(data_dir)` is called with default arguments (`exclude_eval=True`)
- **THEN** events with `workspace` starting with `skill-eval-` are excluded from the returned list

#### Scenario: Sync deduplication and trigger checks inspect eval workspaces
- **WHEN** `tracker/sync.py` or trigger verification calls `store.read_events(data_dir, exclude_eval=False)`
- **THEN** `skill-eval-*` events are included so deduplication and trigger assertions observe them accurately

### Requirement: Provide ranked usefulness CLI and report integration
The tracker SHALL provide `skill_usage.py usefulness` and integrate usefulness scores and eval nudges into `report` Markdown and CSV outputs without exposing host filesystem paths in Markdown.

#### Scenario: Run usefulness CLI with filters and exports
- **WHEN** a user runs `skill_usage.py usefulness [--days 30] [--agent all] [--missing-only] [--json] [--csv out.csv]`
- **THEN** the tracker prints a ranked usefulness report sorted by `(-score, name.lower())` (or JSON when `--json` is passed), optionally filters to skills lacking valid evals with `--missing-only`, optionally writes CSV when `--csv` is given, and omits host filesystem paths from Markdown output

#### Scenario: Report Markdown and CSV include usefulness metadata
- **WHEN** `report` runs with usefulness scores attached
- **THEN** existing Markdown tables and headers remain intact, a `## Usefulness & eval readiness` section is appended at the bottom (without the words `"Review candidates"`), and CSV export appends trailing columns `usefulness_score`, `usefulness_tier`, and `eval_nudge`
