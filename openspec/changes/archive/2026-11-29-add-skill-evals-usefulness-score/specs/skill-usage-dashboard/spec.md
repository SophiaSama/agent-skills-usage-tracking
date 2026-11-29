# skill-usage-dashboard Specification (Delta)

## MODIFIED Requirements

### Requirement: Filter and explain dashboard entries
The dashboard SHALL provide filters for all skills, observed skills, not-observed skills, needs-attention skills, evaluated skills, missing-evals skills (`data-filter="missing-evals"`), excluding built-in skills, and unmatched loads, and SHALL explain that not-observed and unmatched statuses are descriptive rather than conclusions about skill utility or removal.

#### Scenario: Filter dashboard rows by missing evals
- **WHEN** a user selects the `Missing evals` filter (`data-filter="missing-evals"`)
- **THEN** the displayed rows are filtered to skills whose `usefulnessScore.evalStatus` is `"missing"` or `"invalid"` and retain visible text labels without relying on color alone

#### Scenario: Filter dashboard rows by existing status categories
- **WHEN** a user selects an observed, not-observed, needs-attention, evaluated, exclude-built-in, or unmatched filter
- **THEN** the displayed rows match the selected category and retain labels that distinguish the category without relying on color alone

#### Scenario: Explain unmatched names
- **WHEN** unmatched loads are displayed
- **THEN** the dashboard explains that no current inventory match was found and that the cause cannot be determined without historical inventory snapshots

## ADDED Requirements

### Requirement: Surface usefulness scores, tiers, and eval readiness
The dashboard SHALL compute and display per-skill composite usefulness scores, tiers, eval readiness summaries, and actionable missing/stale eval nudges while keeping existing `summary` and `qualitySummary` payload keys unchanged and excluding host filesystem paths and `SKILL.md` contents.

#### Scenario: Include usefulnessScore and extended evalSummary in embedded data
- **WHEN** `build_dashboard_data` builds range payloads for each agent
- **THEN** each skill entry carries `usefulnessScore` (`score`, `tier`, `rigor`, `efficacy`, `usage`, `evalStatus`, `hasEvals`, `stale`, `nudge`, `validationErrors`), `evalSummary` includes `missingEvalsSkills`, `staleEvalsSkills`, `avgUsefulnessScore`, and `tierCounts` (`S`, `A`, `B`, `C`, `D`), and `summary` (4 keys) and `qualitySummary` (7 keys) retain their exact existing key sets

#### Scenario: Render eval readiness strip, Usefulness column, and safe text nudges
- **WHEN** the standalone HTML dashboard is rendered
- **THEN** it displays a compact **Eval readiness & usefulness** strip (`Evaluated skills`, `Missing evals`, `Avg usefulness`, and `Tier S / A` count), a **Usefulness** column (`score (Tier)`) with tier badges in the skill details table, and subtle `.note` nudges rendered strictly via text APIs (`textContent`, never `innerHTML`) whenever `usefulnessScore.nudge` is non-empty

#### Scenario: Preserve dashboard privacy invariants
- **WHEN** usefulness scores, validation errors, or nudges are embedded in dashboard HTML, JS, or JSON
- **THEN** the generated document contains neither host filesystem paths nor the string `"SKILL.md"`
