# skill-usage-dashboard Specification (Delta)

## ADDED Requirements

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
