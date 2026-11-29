# Design

## Decisions

- **Data model (`tracker/dashboard.py`)**: `build_dashboard_data(..., min_days=30, min_sessions=20)` passes threshold parameters to `_range_data` and uses `report.meets_threshold(summary, min_days, min_sessions)`. Existing `summary` (4 keys) and `qualitySummary` (7 keys) remain unchanged. Each range payload gains `"report"` containing sanitized `markdown`, `days`, `windowDays`, `started`, `sessions`, `minDays`, `minSessions`, `meetsThreshold`, `merged`, and `duplicates`.
- **Accessible tabs (`modern-web-guidance`: `tabs` + `search-hidden-content`)**:
  - Single-row tab bar (`role="tablist"`, `focusgroup="tablist nomemory"`) directly below `<header>` with `Dashboard` (default `aria-selected="true"`, `focusgroupstart`) and `Report` (`aria-selected="false"`), omitting `aria-controls`.
  - Selected tab styling relies on `aria-selected="true"` plus a 3px `::after` `border-block-end` underline (non-color indicator, preserved in forced-colors mode, no layout shift).
  - Inactive panels use `hidden="until-found"` so browser Find-in-Page can search across tabs, with `beforematch` listeners syncing tab selection and ARIA state. Panel padding/borders/backgrounds live on inner wrappers (`.report-view`) rather than `[role="tabpanel"]` elements.
  - Inline arrow/Home/End keyboard fallback is guarded by `!Object.hasOwn(HTMLElement.prototype, "focusGroup")`, plus linear-view fallback if `onbeforematch` is absent.
- **Privacy & CLI parity**: All report text in `tracker/dashboard.py` is sanitized (`_sanitize_detail` replacing `SKILL.md` references) and rendered strictly with `textContent` (never `innerHTML`). `dashboard` accepts `--min-days` and `--min-sessions`; `report --html <path>` emits the combined HTML snapshot alongside stdout Markdown.
