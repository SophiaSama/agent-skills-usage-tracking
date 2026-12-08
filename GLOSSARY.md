# Skill Usage Tracking

A personal, local-only tracker of which agent skills coding agents load across sessions, alongside on-demand follow-through, static quality review signals, skill evals, and composite usefulness scoring.

## Language

**Skill**:
A named folder with a `SKILL.md` that an agent can load on demand.
_Avoid_: Plugin, prompt, instruction

**Skill copy**:
One physical `SKILL.md` folder at a specific path. The same skill name can have several copies.
_Avoid_: Duplicate, install

**Skill load**:
A recorded event where a skill's instructions entered an agent session (GitHub Copilot, Claude, Antigravity, Pi Agent, Hermes Agent, or Codex), by any load source.
_Avoid_: Use, usage, invocation, consultation, read

**Skill source**:
Where a skill copy comes from: `project`, `personal`, `plugin:<name>`, or `builtin:<agent>`.
_Avoid_: Origin, provider

**Load source**:
How a skill load happened: `agent-read` (agent read its `SKILL.md`), `user-slash` (user typed its slash command), or `skill-tool` (`Skill` or `skill_view` tool call).
_Avoid_: Trigger, origin

**Not observed**:
A current skill copy with no recorded loads in the coverage window. Says nothing about whether the skill is useful.
_Avoid_: Unused, never used, unnecessary, dead

**Review candidate**:
A skill that is not observed after the coverage window meets the minimum size (30 days and 20 sessions by default); one signal used to identify a cleanup candidate.
_Avoid_: Removal candidate

**Coverage window**:
The period during which the hook was recording, bounded by the first recorded event.
_Avoid_: History, lifetime

**Support file**:
A non-metadata file inside a skill copy's folder (such as under `scripts/` or `references/`) or an existing local file linked from its `SKILL.md` that an agent may read or execute after loading the skill; excludes `SKILL.md` itself and packaging metadata (`README*`, `LICENSE*`, `CHANGELOG*`, `agents/*`, `package.json`, `pyproject.toml`, `plugin.json`, `manifest.json`).
_Avoid_: Asset, attachment, metadata file

**Follow-through**:
On-demand transcript evidence that, after a skill load in a session, the agent read or ran at least one of that skill's support files (including `skill_view` calls targeting a support `file_path`). Scored only for skill copies with support files; low follow-through (`< 30%` across at least 5 scored sessions by default) is a review signal, not proof of low quality.
_Avoid_: Effectiveness, success rate, compliance

**Quality audit**:
A static, session-independent check of inventoried skill copies covering `SKILL.md` YAML frontmatter, trigger description length and cues, `SKILL.md` line count, local markdown links, and unreferenced support files. Surfaces structural review signals rather than task outcome evaluations.
_Avoid_: Benchmark, task eval, effectiveness score

**Eval**:
A local test suite (`evals/evals.json` or `~/.copilot/skill-usage/evals/<skill>.json`) that grades a skill via A/B task prompts (with-skill vs. baseline) and/or trigger-accuracy cases (`should_trigger: true|false`) in isolated `skill-eval-*` workspaces.
_Avoid_: Lint, quality audit

**Usefulness score**:
A 0–100 composite score combining eval rigor (0–30, awarded once a fresh matching eval run exists), eval efficacy (0–50, scaled by trigger accuracy when present), and 30-day usage adjusted for low follow-through (0–20); skills without a fresh valid eval run are hard-capped at 20.
_Avoid_: Popularity, load count

**Tier**:
A letter band derived from a skill's usefulness score: `S` (`>= 90`), `A` (`>= 75`), `B` (`>= 50`), `C` (`>= 25`), or `D` (`< 25`; includes all skills lacking a fresh valid eval run).
_Avoid_: Grade, rank

**Stale eval**:
A recorded eval result whose stored `evals_digest` (SHA-256 of the eval suite file) no longer matches the current `evals.json` on disk, zeroing rigor and efficacy until the eval suite is re-run.
_Avoid_: Expired eval, failed eval

**Cleanup candidate**:
A removable (`personal` or `project`) skill copy flagged for cleanup review due to being a review candidate, having a fresh low-benefit eval, or showing low follow-through; never flagged solely for missing an eval.
_Avoid_: Unwanted skill, dead skill, Tier D

**Archived skill copy**:
A skill copy moved out of active agent discovery directories into local archive storage with its original location recorded so it can be restored.
_Avoid_: Deleted skill, disabled skill

**Copy drift**:
Whether multiple physical copies of the same skill name have matching (`identical`) or differing (`diverged`) contents.
_Avoid_: Duplicate mismatch, stale copy

**Auto-trigger rate**:
The share of a skill's recorded loads initiated autonomously by agents (`agent-read` and `skill-tool`) rather than explicitly via `user-slash`.
_Avoid_: Trigger score, autonomy score
