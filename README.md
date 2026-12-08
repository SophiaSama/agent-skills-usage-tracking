# Agent Skill Usage Tracker

Local-only tracker and review toolkit for coding agent skills across **GitHub Copilot**, **Claude**, **Antigravity**, **Pi Agent**, **Hermes Agent**, and **Codex**. Tracks which skills agents load across sessions and complements load counts with on-demand **follow-through** transcript analysis, **static quality audits** (`SKILL.md` frontmatter, trigger descriptions, progressive disclosure, broken links, and unreferenced support files), **A/B and trigger-accuracy skill evaluations**, and a **composite usefulness score & tier** (0–100, S/A/B/C/D). Load counts, follow-through rates, and static checks are review signals for maintaining your skill library—not ground-truth evaluations of task outcomes unless paired with explicit, valid eval suites. See [docs/design.md](docs/design.md) and [GLOSSARY.md](GLOSSARY.md).

## Supported Agents

- **GitHub Copilot** (`copilot`): Scans `~/.copilot/skills`, `~/.claude/skills`, `~/.agents/skills`, project `.github/skills`, `.claude/skills`, `.agents/skills`, and Copilot/VS Code plugin stores; records live loads via `hook.py` and supports static `audit` checks and `eval` suites.
- **Claude** (`claude`): Scans `~/.claude/skills`, `~/.agents/skills`, `~/.claude/plugins` (`plugin:claude/<pkg>`), and project `.claude/skills` & `.agents/skills`; syncs historical session transcripts from `~/.claude/projects/**/*.jsonl`, analyzes post-load follow-through, and supports live hooks in `~/.claude/settings.json`.
- **Antigravity** (`antigravity`): Scans `~/.gemini/config/skills`, `~/.gemini/config/plugins/*/skills`, `~/.gemini/antigravity*/builtin/skills` (`builtin:antigravity`), and project `.agent/skills`; syncs historical transcripts from `~/.gemini/antigravity*/brain/*/.system_generated/logs/transcript.jsonl`, analyzes post-load follow-through, and supports live hooks in `~/.gemini/config/hooks.json`.
- **Pi Agent** (`pi`): Scans `~/.pi/agent/skills`, `~/.pi/agent/git` & `~/.pi/agent/npm` (`plugin:pi/<pkg>`), and project `.pi/skills`; syncs session logs from `~/.pi/agent/sessions/**/*.jsonl`, analyzes post-load follow-through, and supports a live extension in `~/.pi/agent/extensions/skill-usage.ts`.
- **Hermes Agent** (`hermes`): Scans `~/.hermes/skills` (`builtin:hermes` for bundled skills in `.bundled_manifest`, `personal` for custom skills), `~/.hermes/plugins/*/skills`, and project `.hermes/skills`; syncs from `~/.hermes/state.db` and `~/.hermes/skills/.usage.json`, analyzes post-load follow-through, and supports a live plugin in `~/.hermes/plugins/skill-usage/`.
- **Codex** (`codex`): Scans `~/.codex/skills`, project `.codex/skills`, and shared `.agents/skills`; syncs historical sessions from `~/.codex/`, analyzes post-load follow-through, and supports live hooks in `~/.codex/hooks.json`.

## Architecture

```mermaid
flowchart TD
    subgraph Agents ["Coding Agents"]
        direction TB
        Copilot["GitHub Copilot"]
        Claude["Claude Code"]
        Antigravity["Antigravity"]
        Pi["Pi Agent"]
        Hermes["Hermes Agent"]
        Codex["Codex"]
    end

    subgraph Ingestion ["Ingestion Channels"]
        direction TB
        subgraph LiveHooks ["Live Event Hooks and Extensions"]
            H_Copilot["Copilot hook.py"]
            H_Claude["Claude hook.py"]
            H_Agy["Antigravity hook.py"]
            H_Pi["Pi extension"]
            H_Hermes["Hermes plugin"]
            H_Codex["Codex hook.py"]
        end
        subgraph HistSync ["Historical Log Sync and Transcripts (sync.py)"]
            S_Claude["Claude transcripts (*.jsonl)"]
            S_Agy["Antigravity transcripts (*.jsonl)"]
            S_Pi["Pi session logs (*.jsonl)"]
            S_Hermes["Hermes state.db and .usage.json"]
            S_Codex["Codex session logs (*.jsonl)"]
        end
    end

    subgraph DetectionEngine ["Detection and Normalization (detect.py)"]
        direction TB
        Filter["Payload Pre-filter (skip non-skill or paginated reads)"]
        Classifier{"Event Classifier"}
        SrcRead["agent-read (PostToolUse on SKILL.md)"]
        SrcSlash["user-slash (/skill-name in prompt)"]
        SrcTool["skill-tool (Skill tool call)"]
        SrcSession["session (Session start marker)"]
    end

    subgraph Storage ["Local Storage (store.py)"]
        direction TB
        EventsDB[("events-YYYY-MM.jsonl (Append-only local metadata)")]
        EvalsDB[("evals-YYYY-MM.jsonl (Aggregate eval scores)")]
        ErrLog[("hook-errors.log")]
    end

    subgraph InventoryScan ["Inventory Scanner (inventory.py)"]
        direction TB
        Personal["Personal Roots (~/.copilot, ~/.claude, ~/.codex, ~/.agents, ~/.gemini, ~/.pi, ~/.hermes)"]
        Project["Project Roots (.github, .claude, .codex, .agents, .agent, .pi, .hermes)"]
        Builtins["Built-ins and Plugins (Antigravity, Hermes, VS Code/Copilot, Claude, Pi)"]
        Registry["Skill Inventory Registry (personal, project, builtin, plugin)"]
    end

    subgraph QualitySignals ["Quality Signals and Evaluations"]
        direction TB
        FollowThrough["Follow-Through Analysis (followthrough.py)"]
        StaticAudit["Static Quality Audit (quality.py)"]
        EvalRunner["A/B & Trigger Evals, Lint, Usefulness Score (evals.py)"]
    end

    subgraph Presentation ["Reporting and Dashboard (report.py, dashboard.py)"]
        direction TB
        Dedupe["Pair Deduplication (absorb agent-read within 120s of slash)"]
        Thresholds["Review Signals (load window, usefulness score/tier, low follow-through, static issues)"]
        CLI["CLI Reports (report, usefulness, followthrough, audit, eval, eval-init)"]
        CSV["CSV Exports"]
        HTML["Standalone Dashboard (HTML)"]
    end

    Copilot --> H_Copilot
    Claude --> H_Claude
    Antigravity --> H_Agy
    Pi --> H_Pi
    Hermes --> H_Hermes
    Codex --> H_Codex

    Claude -.-> S_Claude
    Antigravity -.-> S_Agy
    Pi -.-> S_Pi
    Hermes -.-> S_Hermes
    Codex -.-> S_Codex

    LiveHooks --> Filter
    HistSync --> Filter
    Filter --> Classifier

    Classifier --> SrcRead --> EventsDB
    Classifier --> SrcSlash --> EventsDB
    Classifier --> SrcTool --> EventsDB
    Classifier --> SrcSession --> EventsDB
    DetectionEngine -.->|"Fail-open errors"| ErrLog

    Personal --> Registry
    Project --> Registry
    Builtins --> Registry
    Registry -.->|"Validate slash commands"| Classifier
    Registry --> FollowThrough
    Registry --> StaticAudit
    Registry --> EvalRunner
    Registry --> Presentation
    HistSync -.->|"Session transcripts"| FollowThrough
    EvalRunner --> EvalsDB

    EventsDB --> Dedupe --> Thresholds
    EvalsDB --> Thresholds
    FollowThrough --> Thresholds
    StaticAudit --> Thresholds
    Thresholds --> CLI
    Thresholds --> CSV
    Thresholds --> HTML
```

### How It Works

1. **Dual-Path Ingestion**:
   - **Live Hooks (`hook.py`)**: Intercepts events (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`) in real time across agents. Completely non-blocking and fail-open.
   - **Historical Sync (`tracker/sync.py`)**: Parses transcripts and state databases across Claude, Antigravity, Pi Agent, Hermes Agent, and Codex. Sync recovers pre-hook history, unhooked agent sessions, missed events, and events not exposed to live hooks (such as Antigravity slash commands and Hermes `.usage.json`). An automated 30-second timestamp deduplication window prevents duplicate events when both hooks and sync are active.
2. **Detection & Classification (`tracker/detect.py`)**:
   - `agent-read`: Tool read calls accessing a `SKILL.md` inside a skill directory (including Antigravity `Path` arguments, while skipping paginated continuation reads such as `StartLine > 1` or `ByteOffset > 0`).
   - `user-slash`: User prompts starting with `/<skill>` or `/<plugin> <skill>` matching known skill names.
   - `skill-tool`: Direct calls through dedicated skill-invocation tools (`Skill`, `skill_view` without a support `file_path`, etc.).
   - `session`: Session starts to calculate baseline session counts and identify sessions where no skills were loaded.
3. **Local Storage (`tracker/store.py`)**:
   - Appends compact JSON lines into monthly files (`~/.copilot/skill-usage/data/events-YYYY-MM.jsonl` and `evals-YYYY-MM.jsonl`).
   - Stores metadata only (`ts`, `session_id`, `workspace` folder name, `agent`, `skill`, `path`, `source`, and aggregate eval scores). Never stores prompt contents, model reasoning, or file contents.
   - `read_events` excludes `skill-eval-*` temporary workspaces by default so benchmark runs never pollute usage counts (while log sync and trigger-eval verification inspect them with `exclude_eval=False`).
4. **Inventory Discovery (`tracker/inventory.py`)**:
   - Scans personal dirs, workspace project roots, plugin directories, and built-ins.
   - Tracks each copy with its scope tag (`personal`, `project`, `builtin:<agent>`, `plugin:<pkg>`) and aggregates duplicate skill copies without double-counting.
5. **Follow-Through Analysis (`tracker/followthrough.py`)**:
   - Inspects session transcripts on demand across **Antigravity**, **Claude**, **Pi Agent**, **Hermes Agent**, and **Codex** without writing persistent state (unless `--csv` is requested).
   - Measures whether, after a skill loads in a session (`agent-read`, `user-slash`, or `skill-tool`), the agent reads or executes any non-metadata support file inside that skill's folder or any existing local file linked from its `SKILL.md` (including `skill_view` reference/script reads). Packaging and metadata files (`README*`, `LICENSE*`, `CHANGELOG*`, `agents/*`, `package.json`, `pyproject.toml`, `plugin.json`, `manifest.json`) are excluded.
   - Scores only loads of skill copies that actually have support or linked files, and flags low follow-through (`< 30%` across `>= 5` scored sessions by default) as a review signal—not proof of low quality, since a task may only need `SKILL.md`. Markdown output never contains filesystem paths.
6. **Static Quality Audit (`tracker/quality.py`)**:
   - Evaluates all inventoried skill copies directly on disk using Python stdlib only, working even with zero recorded sessions and for `SKILL.md`-only skills.
   - Checks YAML frontmatter (`missing-frontmatter`, `missing-name`, `missing-description`), trigger description quality (`weak-description`, `overlong-description` > 1024 chars), progressive disclosure (`oversized-skill-md` > 500 lines), local markdown references (`broken-link`), and support file discoverability (`unreferenced-file` info findings). Markdown output and dashboard payloads never contain host filesystem paths.
7. **Skill Evaluations, Trigger Checks & Usefulness Scoring (`tracker/evals.py`)**:
   - **Eval Discovery & Scaffolding**: Looks for user-authored suites in `~/.copilot/skill-usage/evals/<skill>.json` (`$SKILL_USAGE_EVALS`) first, then provider-bundled `evals/evals.json` (or `evals.json`) inside each skill folder. `eval-init <skill>` creates a starter `<skill>/evals/evals.json` with a positive trigger+assertion case and a negative trigger control (refusing to overwrite unless `--force` is passed).
   - **A/B & Trigger-Accuracy Runner**: Runs standard prompts with the skill instructions (`with-skill`) and without (`baseline`) in isolated temp directories using a local agent CLI (`claude`, `codex`, `copilot`, `gemini`, `pi`, `hermes`) or `--runner-cmd`, grading deterministic assertions (`contains`, `not_contains`, `regex`, `file_exists`, `file_contains`, `json_valid`, `command`) or an optional `--judge-cmd`. Cases with optional `should_trigger: true|false` run in uniquely named `skill-eval-*` temp workspaces *without* injecting `<skill_instructions>`, sync agent logs once, and verify observed hook/sync load events—failing as `no session observed` if no session event was recorded for that workspace. *(Known limitation: agents whose recorded events lack a `cwd`/`workspace`, such as Hermes `.usage.json` loads, cannot be used for trigger cases and fail with `no session observed`.)*
   - **Eval Integrity & Staleness**: Anti-gaming validation rejects empty/whitespace assertions, regexes that match `""` or fail to compile, duplicate case IDs, and prompts starting with `-`. Every run stores `evals_digest` (the SHA-256 of `evals.json`); editing the suite marks prior results **stale** and zeroes rigor and efficacy until re-run.
   - **Composite Usefulness Score & Tier (0–100, S/A/B/C/D)**:
     - **Rigor (0–30)** (awarded only once a fresh, matching eval run completes): `+10` valid eval suite (`>= 1` case passing anti-gaming validation), `+10` non-trivial assertions or expectations, `+10` negative trigger control (`should_trigger: false`). Manual `eval-record` entries without an on-disk suite receive `10` rigor.
     - **Efficacy (0–50)**: For A/B runs with `benefit_delta`, `30 * with_skill_rate + 20 * min(max(benefit_delta, 0) / 0.25, 1.0)`; for single-arm runs, `50 * with_skill_rate`. Scaled by `0.5 + 0.5 * trigger_rate` when trigger cases are present, and zeroed if results are missing, unrun, or stale (`evals_digest` mismatch).
     - **Usage (0–20)**: `20 * min(sessions_30d, 10) / 10`, halved if follow-through is flagged `low` (`< 30%` across `>= 5` scored sessions).
     - **Tiers**: `S >= 90`, `A >= 75`, `B >= 50`, `C >= 25`, `D < 25`. Skills without a fresh, valid eval run (`missing`, `invalid`, `not-run`, or `stale`) receive `0` rigor and `0` efficacy and are hard-capped at **20 (Tier D)**.
   - **Static Health Lint**: Quick `eval --lint-only` checks `SKILL.md` frontmatter (`name`, `description`) and relative links, and flags missing or invalid provider evals with an actionable `eval-init` nudge.
8. **Deduplication, Reporting & Dashboard (`tracker/report.py`, `tracker/dashboard.py`)**:
   - **Slash-Read Pairing**: A `/skill` invocation followed by an `agent-read` of the same skill within 120 seconds in the same session is merged into a single counted load in reports.
   - **Phase 1 Zero-Cost Signals**: Tracks **copy drift** (`identical` vs `diverged` SHA-256 content across duplicate skill copies), **auto-trigger rate** (`(agent-read + skill-tool) / total`, flagging `manual-heavy` when `< 20%` across `>= 5` loads), and **cross-agent parity** (`agent-skew` when an inventoried copy has `>= 5` loads on one active agent and `0` on another).
   - **Evaluation Thresholds & Usefulness**: A skill with zero observed loads is labeled `insufficient data` until tracking covers at least 30 days and 20 sessions before being flagged as a `review candidate`. When eval scores are recorded, load counts and baseline lift (`benefit_delta`) are combined into `high-value`, `under-triggered`, `low-benefit`, `neutral`, or `review-candidate`. `report` also appends **Trigger & parity signals** (when triggered) and **Usefulness & eval readiness** sections in Markdown and trailing columns (`auto_rate`, `manual_heavy`, `copy_drift`, `agent_skew`, and usefulness columns) in CSV.
   - **Unified Dashboard & Cleanup Helper**: The standalone HTML snapshot combines load counts with Phase 1 signals, follow-through rates, static quality status/issue codes, A/B eval scores & benefit deltas, composite usefulness scores & tier counts, missing/stale eval nudges, and **Needs attention** / **Cleanup candidates** / **Evaluated** / **Missing evals** filters alongside a zero-server **Select for cleanup** bar that builds a copyable `python3 skill_usage.py remove ...` command and a dedicated **Report** tab.
9. **Reversible Skill Cleanup & Restore (`tracker/cleanup.py`)**:
   - **Safe Archive by Default**: `remove` moves `personal` and `project` skill copies into `~/.copilot/skill-usage/archive/<archive_id>/` with a `manifest.json` (`--delete` opts into permanent deletion) while keeping `builtin:*` and `plugin:*` copies protected. Symlinks are archived/unlinked as link records without touching their targets.
   - **Cleanup Candidates**: `--candidates` targets removable skills with positive evidence of disuse or low efficacy (`review-candidate`, fresh `low-benefit` eval, or `low-followthrough`), never merely missing evals (`Tier D`). Historical `events-*.jsonl` and `evals-*.jsonl` logs remain untouched.

## Use

```bash
# Sync usage from Claude, Antigravity, Pi Agent, Hermes Agent, and Codex logs (optional: report & dashboard auto-sync by default)
python3 skill_usage.py sync
python3 skill_usage.py sync --agent codex

# Print a unified or agent-filtered load report (automatically syncs default data dir unless --no-sync is given)
python3 skill_usage.py report --days 30
python3 skill_usage.py report --days 30 --agent codex
python3 skill_usage.py report --days 90 --csv report.csv --html dashboard.html --workspace /path/to/project

# Analyze post-load follow-through on skill support/linked files across transcripts (stores nothing unless --csv is passed)
python3 skill_usage.py followthrough
python3 skill_usage.py followthrough --days 30 --agent antigravity
python3 skill_usage.py followthrough --min-sessions 5 --low-rate 0.3 --workspace /path/to/project --csv followthrough.csv

# Audit static SKILL.md and support-file quality across all inventoried skills
python3 skill_usage.py audit
python3 skill_usage.py audit --issues-only --agent claude
python3 skill_usage.py audit --workspace /path/to/project --csv audit.csv

# Generate the standalone HTML dashboard (includes Report tab; accepts --min-days / --min-sessions)
python3 skill_usage.py dashboard
python3 skill_usage.py dashboard --agent codex --output codex-dashboard.html
python3 skill_usage.py dashboard --data-dir data --workspace /path/to/project --min-days 30 --min-sessions 20 --output dashboard.html

# Optional: install live hooks/extensions for Claude, Antigravity, Pi Agent, Hermes Agent, and Codex
python3 skill_usage.py install-hooks
python3 skill_usage.py install-hooks --agent codex

# Static health lint across installed skills (no LLM calls; flags missing/invalid provider evals)
python3 skill_usage.py eval --lint-only

# Scaffold a starter <skill>/evals/evals.json (positive trigger+assertion case + negative trigger control)
python3 skill_usage.py eval-init my-skill
python3 skill_usage.py eval-init my-skill --force

# Run A/B and trigger-accuracy evals for a skill or all skills with evals.json
python3 skill_usage.py eval --skill my-skill --runner claude
python3 skill_usage.py eval --all --dry-run

# Print a ranked Usefulness Score & Tier report with missing/stale eval nudges
python3 skill_usage.py usefulness
python3 skill_usage.py usefulness --days 30 --agent all --missing-only
python3 skill_usage.py usefulness --json
python3 skill_usage.py usefulness --csv usefulness.csv

# Or record an external/manual eval score into usage tracking
python3 skill_usage.py eval-record --skill my-skill --score 0.9 --baseline 0.4 --cases 10

# Preview or archive unwanted personal/project skills (reversible; use --delete for permanent removal)
python3 skill_usage.py remove --candidates --dry-run
python3 skill_usage.py remove my-old-skill --source personal
python3 skill_usage.py remove --candidates --yes

# List or restore archived skill copies
python3 skill_usage.py restore --list
python3 skill_usage.py restore my-old-skill
python3 skill_usage.py restore <archive_id> --force
```

> **Note on Manual Sync vs. Live Hooks:**
>
> - `report`, `usefulness`, and `dashboard` automatically run `sync` when using the default data directory, so running `python3 skill_usage.py sync` manually before reporting is **not required** (use `--no-sync` to skip auto-sync, or `--sync` to force sync when `--data-dir` is specified).
> - `followthrough` and `audit` inspect local session logs and skill directories directly on demand and do not read or write the `events-YYYY-MM.jsonl` store.
> - Running `python3 skill_usage.py sync` directly remains **required and recommended** for:
>   1. Synchronizing into custom `--data-dir` locations (auto-sync is disabled when `--data-dir` is specified unless `--sync` is passed).
>   2. Standalone periodic sync jobs or background scripts without rendering reports or dashboards.
>   3. Inspecting synchronization feedback (prints newly synced counts per agent).
>   4. Backfilling historical events from sessions run before hooks were installed, or capturing events from unhooked agents and events not exposed to live hooks (such as Antigravity prompt submissions).

The dashboard writes a local standalone HTML snapshot (`skill-usage-dashboard.html` in the current directory by default) with both **Dashboard** and **Report** tabs. Open it directly in a browser and use the **View** tabs (`Dashboard`, `Report`), **Agent** selector (`All agents`, `Copilot`, `Claude`, `Antigravity`, `Pi Agent`, `Hermes Agent`, `Codex`), or **Show** filters (`All skills`, `Observed`, `Not observed`, `Needs attention`, `Cleanup candidates`, `Evaluated`, `Missing evals`, `Exclude built-in`, `Unmatched loads`) to inspect specific agents, custom skills, static quality warnings, low follow-through skills, evaluated skills, skills missing valid evals, cleanup candidates, or the full Markdown report. Use the row checkboxes to build a path-free `python3 skill_usage.py remove ...` command.
`--workspace` can be repeated to add project skill roots, `--data-dir` selects the event directory, `--agent` filters by agent (`{all,copilot,claude,antigravity,pi,hermes,codex}` for `report`, `usefulness`, `audit`, `eval`, `eval-record`, and `dashboard`; `{all,antigravity,claude,pi,hermes,codex}` for `followthrough`), and `--output` selects the HTML path. Markdown reports (`report`, `usefulness`, `followthrough`, `audit`) and the dashboard contain skill names and aggregate metadata only—never skill contents or host filesystem paths.

**Interpretation caveats**: Inventory reflects the time a report or dashboard is generated. Load counts, follow-through rates, and static quality findings are review signals rather than ground-truth task outcome evaluations: “not observed” is not proof a skill is unnecessary, low follow-through can occur when `SKILL.md` alone was sufficient for the task, and static checks verify structural hygiene rather than runtime effectiveness.

A slash invocation of a skill such as `/grill-me` is followed by the agent reading the skill's `SKILL.md`. The report merges that read into the slash load when it is in the same session within 120 seconds, so one invocation counts once. Raw events keep both records.

## Dashboard

![dashboard example](./assets/Dashboard_Screenshot.png)

## Data

Events are stored in `~/.copilot/skill-usage/data/events-YYYY-MM.jsonl` and eval summaries in `evals-YYYY-MM.jsonl` by default (or `$SKILL_USAGE_DATA` / `--data-dir`), containing metadata only: time, session ID, workspace folder name, agent, skill, load source, and aggregate eval scores (never prompts or model outputs). User-authored eval suites live in `~/.copilot/skill-usage/evals/<skill>.json` (or `$SKILL_USAGE_EVALS`). Hook failures are logged by error type in `hook-errors.log`. Nothing leaves this machine and nothing is deleted automatically.

## Disable

Remove the relevant hook configuration if installed:

- Copilot: `~/.copilot/hooks/skill-usage.json`
- Claude: `"hooks"` entries for `hook.py` in `~/.claude/settings.json`
- Antigravity: `"skill-usage"` entry in `~/.gemini/config/hooks.json`
- Pi Agent: `~/.pi/agent/extensions/skill-usage.ts`
- Hermes Agent: `~/.hermes/plugins/skill-usage/`
- Codex: `~/.codex/hooks.json`

## Uninstall and erase data

Delete the hook files above, then delete the `~/.copilot/skill-usage` folder.

## Tests

```bash
python3 -m unittest discover -s tests -t . -v
```
