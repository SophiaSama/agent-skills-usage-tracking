# skill-usage-dashboard Specification

## Purpose

This capability lets users inspect locally recorded skill-load metadata alongside the current skill inventory in a standalone dashboard. It supports exploration without treating lack of observed loads as proof that a skill is unused or unnecessary.

## Requirements

### Requirement: Generate a standalone dashboard from the CLI
The tracker SHALL provide a dashboard command that writes a self-contained HTML snapshot to the requested output path or to `skill-usage-dashboard.html` in the current directory by default.

#### Scenario: Generate with defaults
- **WHEN** a user runs the dashboard command without an output path
- **THEN** the tracker writes the standalone HTML dashboard to `skill-usage-dashboard.html` in the current directory

#### Scenario: Override data, inventory workspaces, and output
- **WHEN** a user supplies a data directory, one or more workspace paths, and an output path
- **THEN** the dashboard uses those event and inventory inputs and writes the HTML to the requested path

### Requirement: Summarize current inventory and recorded loads
The dashboard SHALL show each distinct inventoried skill name, including names with zero loads, and keep recorded names with no current inventory match separate. Duplicate copies SHALL aggregate by skill name rather than inflate the distinct-skill count.

#### Scenario: Show inventoried skills and usage metadata
- **WHEN** events and inventory contain loads for an inventoried skill
- **THEN** the dashboard shows its copy count, inventory source tags, per-source load counts, total loads, distinct sessions, last-load time, and observed status

#### Scenario: Include zero-load and unmatched names
- **WHEN** an inventoried skill has no loads or an event name has no current inventory match
- **THEN** the dashboard shows the inventoried skill as not observed and lists the unmatched event name separately with its load count, source categories, and last-seen time

#### Scenario: Merge paired slash-command and skill-file-read events
- **WHEN** a slash-command event is followed by a matching skill-file-read event for the same skill and session within the existing pairing interval
- **THEN** the dashboard counts the pair once using the existing report pairing behavior

### Requirement: Switch between time ranges consistently
The dashboard SHALL default to the last 30 days and offer all recorded history; changing the range SHALL update summary cards, chart values, and table values consistently while using the inventory captured when the dashboard was generated.

#### Scenario: Last 30 days is selected initially
- **WHEN** the dashboard is opened
- **THEN** it shows the last-30-days aggregates and identifies that range as selected

#### Scenario: View all recorded history
- **WHEN** a user selects all recorded history
- **THEN** the dashboard includes all valid dated load events available in the event store, including events older than 30 days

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

### Requirement: Keep the dashboard local and safe to render
The generated dashboard SHALL contain only skill names and aggregate usage metadata, SHALL NOT expose absolute filesystem paths or skill contents, and SHALL render event- and inventory-derived text as data rather than executable markup. It SHALL make no network requests or depend on external assets.

#### Scenario: Render hostile-looking skill names as text
- **WHEN** a skill name contains HTML or script-like characters
- **THEN** the dashboard displays the name as text without executing markup or script

#### Scenario: Open without network access
- **WHEN** a user opens the generated dashboard directly from disk with network access unavailable
- **THEN** its dashboard content and filtering remain available without external requests

### Requirement: Handle empty inputs and output failures clearly
The dashboard SHALL follow existing event-reading behavior for invalid JSONL lines and invalid timestamps, show clear empty states, and report output-write failures with a nonzero command result.

#### Scenario: No valid events
- **WHEN** the event store contains no valid dated events
- **THEN** the dashboard shows current inventory skills with zero counts and an explanatory empty-data message

#### Scenario: No inventory skills
- **WHEN** the current inventory is empty
- **THEN** the dashboard shows an empty-inventory state and still lists any unmatched recorded loads

#### Scenario: Output cannot be written
- **WHEN** the tracker cannot write the dashboard to the requested output path
- **THEN** the CLI reports the target path and exits unsuccessfully without claiming the dashboard was created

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

### Requirement: Present the skill load report as a dedicated tab
The standalone HTML snapshot SHALL combine the dashboard and skill load report into an accessible tabbed interface with `Dashboard` (default) and `Report` tabs, synchronized with the active agent and time-range selection while preserving all offline and privacy invariants.

#### Scenario: Accessible Dashboard and Report tabs
- **WHEN** the combined HTML snapshot is rendered
- **THEN** it renders a single-row tab bar (`role="tablist"`, `focusgroup="tablist nomemory"`) with `Dashboard` (`aria-selected="true"`, `focusgroupstart`) and `Report` (`aria-selected="false"`, without `aria-controls`), uses `hidden="until-found"` with `beforematch` synchronization on inactive panels (without panel-level padding/borders/backgrounds), and provides an inline arrow-key fallback when `focusgroup` is unsupported

#### Scenario: Report tab synchronizes with agent and range controls
- **WHEN** a user selects the `Report` tab or switches agent or time range (`30d` or `all`)
- **THEN** the Report tab shows coverage and review-threshold status, review candidates or not-observed skills, duplicate names, and the full Markdown report with local Copy Markdown and Download `.md` actions

#### Scenario: CLI flags support combined HTML output and threshold parity
- **WHEN** a user runs `dashboard --min-days <N> --min-sessions <M>` or `report --html <path>`
- **THEN** `dashboard` applies the requested review thresholds to the embedded report, and `report --html <path>` writes the combined HTML snapshot alongside printing Markdown to stdout (returning exit `1` on write failure)

#### Scenario: Preserve privacy and offline invariants in the Report tab
- **WHEN** report text, duplicate counts, or hostile skill names are embedded in the Report tab
- **THEN** all text is rendered via safe DOM text APIs (`textContent`, never `innerHTML`), no network requests or external assets exist, and neither host filesystem paths nor the literal string `"SKILL.md"` appear in the generated document