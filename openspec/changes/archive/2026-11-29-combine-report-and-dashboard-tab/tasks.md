# Tasks

- [x] 1.1 Update `openspec/specs/skill-usage-dashboard/spec.md` and archive the combined-tab change under `openspec/changes/archive/2026-11-29-combine-report-and-dashboard-tab/`.
- [x] 2.1 Extend `tracker/dashboard.py` (`build_dashboard_data`, `_range_data`) with `min_days`/`min_sessions` and the `report` payload while preserving `summary`, `qualitySummary`, and zero `SKILL.md`/path leakage.
- [x] 2.2 Implement the accessible `Dashboard` and `Report` tabs, styles, `hidden="until-found"` + `beforematch` sync, keyboard fallback, and local Copy/Download Markdown controls in `tracker/dashboard.py`.
- [x] 3.1 Add `--min-days` and `--min-sessions` to `dashboard` and `--html` to `report` in `skill_usage.py`.
- [x] 4.1 Add tests in `tests/test_dashboard.py` and `tests/test_cli.py`, update `README.md` and `docs/design.md`, and verify the full test suite + `node --check`.
