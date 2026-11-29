# Proposal

## Why

Users currently generate two separate artifacts—the CLI Markdown load report (`skill_usage.py report`) and the standalone HTML dashboard (`skill_usage.py dashboard`)—even though both inspect the same inventory, load events, and usefulness scores. Combining them into a tabbed HTML snapshot with a dedicated **Report** tab lets users explore interactive charts/tables and inspect or export the full structured load report in one offline file.

## What Changes

- Embed structured report metadata and sanitized Markdown report text for every agent and time range inside `tracker/dashboard.py`.
- Add an accessible **Dashboard** (default) / **Report** tab interface to the standalone HTML snapshot using `role="tablist"`, `focusgroup="tablist nomemory"`, `hidden="until-found"` with `beforematch` sync, and a keyboard fallback for browsers without `focusgroup`.
- Display coverage & review-threshold metadata, review candidates / not-observed skills, duplicate skill names, and the full copyable/downloadable Markdown report inside the **Report** tab, synced live with the shared Agent and Time range controls.
- Add `--min-days` and `--min-sessions` to `skill_usage.py dashboard`, and add `--html <path>` to `skill_usage.py report`.

## Capabilities

### Modified Capabilities
- `skill-usage-dashboard`: Add the dedicated **Report** tab and CLI threshold/HTML parity flags.
