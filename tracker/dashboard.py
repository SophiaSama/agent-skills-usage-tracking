from __future__ import annotations

import re
from pathlib import Path

from tracker import cleanup, evals as evals_mod, followthrough, inventory, quality, report

DASHBOARD_AGENTS = ("all",) + inventory.ALL_AGENTS
_SKILL_MD_RE = re.compile(r"skill\.md", re.IGNORECASE)


def _sanitize_detail(text: str) -> str:
    return _SKILL_MD_RE.sub("skill file", str(text))


def _format_eval_payload(row: report.Row) -> dict | None:
    ev = row.eval_summary
    if ev is None:
        return None
    return {
        "score": ev.get("with_skill_rate"),
        "baseline": ev.get("baseline_rate"),
        "delta": ev.get("benefit_delta"),
        "source": ev.get("eval_source"),
        "cases": ev.get("cases_total"),
        "ts": ev.get("ts"),
    }


def _format_usefulness_payload(row: report.Row) -> dict | None:
    u = row.usefulness_score
    if u is None:
        return None
    raw = u.to_dict() if hasattr(u, "to_dict") else dict(u)
    nudge = raw.get("nudge") or ""
    return {
        "score": raw.get("score"),
        "tier": raw.get("tier"),
        "rigor": raw.get("rigor"),
        "efficacy": raw.get("efficacy"),
        "usage": raw.get("usage"),
        "evalStatus": raw.get("evalStatus"),
        "hasEvals": bool(raw.get("hasEvals", False)),
        "stale": bool(raw.get("stale", False)),
        "nudge": _sanitize_detail(nudge) if nudge else "",
        "validationErrors": [_sanitize_detail(err) for err in (raw.get("validationErrors") or [])],
    }


def _quality_entry(name: str, q_map) -> dict:
    raw = None
    if q_map:
        raw = q_map.get(name)
        if raw is None:
            raw = q_map.get(name.lower())
    if raw is None:
        return {
            "scanned": False,
            "ok": True,
            "status": "unscanned",
            "warningCount": 0,
            "infoCount": 0,
            "issueCodes": [],
            "issues": [],
        }
    issues = [
        {
            "code": str(iss.get("code", "")),
            "severity": str(iss.get("severity", "info")),
            "detail": _sanitize_detail(iss.get("detail", "")),
        }
        for iss in raw.get("issues", [])
    ]
    warning_count = int(raw.get("warningCount", 0))
    info_count = int(raw.get("infoCount", 0))
    status = str(raw.get("status") or ("warning" if warning_count else ("info" if info_count else "clean")))
    return {
        "scanned": True,
        "ok": bool(raw.get("ok", warning_count == 0)),
        "status": status,
        "warningCount": warning_count,
        "infoCount": info_count,
        "issueCodes": [iss["code"] for iss in issues if iss["code"]],
        "issues": issues,
    }


def _follow_entry(
    name: str,
    ft_lookup: dict[str, followthrough.SkillFollow] | None,
    min_sessions: int,
    low_rate: float,
) -> dict:
    if ft_lookup is None:
        return {
            "sessionsLoaded": 0,
            "sessionsScored": 0,
            "sessionsFollowed": 0,
            "rate": None,
            "readReference": 0,
            "ranScript": 0,
            "status": "unavailable",
            "low": False,
        }
    ft_row = ft_lookup.get(name.lower())
    if ft_row is None:
        return {
            "sessionsLoaded": 0,
            "sessionsScored": 0,
            "sessionsFollowed": 0,
            "rate": None,
            "readReference": 0,
            "ranScript": 0,
            "status": "not-loaded",
            "low": False,
        }
    st = followthrough.row_status(ft_row, min_sessions=min_sessions, low_rate=low_rate)
    return {
        "sessionsLoaded": ft_row.sessions_loaded,
        "sessionsScored": ft_row.sessions_scored,
        "sessionsFollowed": ft_row.sessions_followed,
        "rate": round(ft_row.rate, 4) if ft_row.rate is not None else None,
        "readReference": ft_row.kinds.get("reference", 0),
        "ranScript": ft_row.kinds.get("script", 0),
        "status": st,
        "low": st == "low-followthrough",
    }


def _range_data(
    summary,
    q_map=None,
    ft_rows=None,
    min_follow_sessions: int = followthrough.DEFAULT_MIN_SESSIONS,
    low_follow_rate: float = followthrough.DEFAULT_LOW_RATE,
    min_days: int = 30,
    min_sessions: int = 20,
):
    enough = report.meets_threshold(summary, min_days, min_sessions)
    ft_lookup = {r.name.lower(): r for r in ft_rows} if ft_rows is not None else None
    skills = []
    unmatched = []
    eval_scores = []
    eval_deltas = []
    for row in summary.rows:
        if row.copies:
            copy_agents = sorted({ag for copy in row.copies for ag in getattr(copy, "agents", ("copilot",))})
            ev_payload = _format_eval_payload(row)
            if ev_payload is not None:
                if ev_payload["score"] is not None:
                    eval_scores.append(float(ev_payload["score"]))
                if ev_payload["delta"] is not None:
                    eval_deltas.append(float(ev_payload["delta"]))
            q_info = _quality_entry(row.name, q_map)
            ft_info = _follow_entry(row.name, ft_lookup, min_follow_sessions, low_follow_rate)
            u_payload = _format_usefulness_payload(row)
            removable = any(cleanup.is_removable_copy(c) for c in row.copies)
            c_reasons = cleanup.cleanup_reasons(row, enough, low_followthrough=ft_info["low"])
            needs_attention = (
                (q_info["warningCount"] > 0)
                or ft_info["low"]
                or row.manual_heavy
                or row.agent_skew
                or (row.copy_drift == "diverged")
            )
            skills.append(
                {
                    "name": row.name,
                    "copyCount": len(row.copies),
                    "sources": sorted({copy.source for copy in row.copies}),
                    "agents": copy_agents,
                    "loadedAgents": sorted(row.agents),
                    "counts": dict(row.counts),
                    "total": row.total,
                    "sessions": len(row.sessions),
                    "last": row.last.isoformat() if row.last else None,
                    "observed": row.total > 0,
                    "autoRate": row.auto_rate,
                    "manualHeavy": row.manual_heavy,
                    "copyDrift": row.copy_drift,
                    "skewedAgents": list(row.skewed_agents),
                    "agentSkew": row.agent_skew,
                    "removable": removable,
                    "cleanupReasons": c_reasons,
                    "cleanupCandidate": bool(c_reasons) and removable,
                    "eval": ev_payload,
                    "usefulness": report.usefulness_label(row, enough),
                    "usefulnessScore": u_payload,
                    "quality": q_info,
                    "followthrough": ft_info,
                    "needsAttention": needs_attention,
                }
            )
        elif row.total:
            unmatched.append(
                {
                    "name": row.name,
                    "loads": row.total,
                    "sources": [source for source in report.SOURCES if row.counts[source]],
                    "last": row.last.isoformat() if row.last else None,
                }
            )

    observed = sum(skill["observed"] for skill in skills)
    tier_counts = {"S": 0, "A": 0, "B": 0, "C": 0, "D": 0}
    usefulness_scores = []
    missing_evals = 0
    stale_evals = 0
    for skill in skills:
        u_score = skill["usefulnessScore"]
        if u_score is None:
            continue
        if u_score.get("score") is not None:
            usefulness_scores.append(float(u_score["score"]))
        tier = u_score.get("tier")
        if tier in tier_counts:
            tier_counts[tier] += 1
        if u_score.get("evalStatus") in ("missing", "invalid"):
            missing_evals += 1
        if u_score.get("stale"):
            stale_evals += 1
    duplicates = []
    for row in summary.rows:
        if len(row.copies) > 1:
            dup_item = {
                "name": row.name,
                "copyCount": len(row.copies),
                "sources": sorted({copy.source for copy in row.copies}),
            }
            if row.copy_drift is not None:
                dup_item["copyDrift"] = row.copy_drift
            duplicates.append(dup_item)
    return {
        "summary": {
            "installedSkills": len(skills),
            "recordedLoads": sum(row.total for row in summary.rows),
            "observedSkills": observed,
            "notObservedSkills": len(skills) - observed,
        },
        "evalSummary": {
            "evaluatedSkills": sum(1 for skill in skills if skill["eval"] is not None),
            "avgScore": round(sum(eval_scores) / len(eval_scores), 4) if eval_scores else None,
            "avgBenefitDelta": round(sum(eval_deltas) / len(eval_deltas), 4) if eval_deltas else None,
            "missingEvalsSkills": missing_evals,
            "staleEvalsSkills": stale_evals,
            "avgUsefulnessScore": (
                round(sum(usefulness_scores) / len(usefulness_scores), 1) if usefulness_scores else None
            ),
            "tierCounts": tier_counts,
        },
        "qualitySummary": {
            "auditedSkills": sum(1 for skill in skills if skill["quality"]["scanned"]),
            "cleanSkills": sum(
                1 for skill in skills if skill["quality"]["scanned"] and skill["quality"]["status"] == "clean"
            ),
            "warningSkills": sum(1 for skill in skills if skill["quality"]["warningCount"] > 0),
            "infoOnlySkills": sum(
                1
                for skill in skills
                if skill["quality"]["warningCount"] == 0 and skill["quality"]["infoCount"] > 0
            ),
            "scoredFollowSkills": sum(1 for skill in skills if skill["followthrough"]["sessionsScored"] > 0),
            "lowFollowSkills": sum(1 for skill in skills if skill["followthrough"]["low"]),
            "needsAttentionSkills": sum(1 for skill in skills if skill["needsAttention"]),
        },
        "signalSummary": {
            "manualHeavySkills": sum(1 for skill in skills if skill["manualHeavy"]),
            "agentSkewSkills": sum(1 for skill in skills if skill["agentSkew"]),
            "divergedDuplicateSkills": sum(1 for skill in skills if skill["copyDrift"] == "diverged"),
            "cleanupCandidateSkills": sum(1 for skill in skills if skill["cleanupCandidate"]),
        },
        "report": {
            "markdown": _sanitize_detail(report.render(summary, min_days, min_sessions)),
            "days": summary.days,
            "windowDays": summary.window_days,
            "started": summary.first.date().isoformat() if summary.first else None,
            "sessions": len(summary.sessions),
            "minDays": min_days,
            "minSessions": min_sessions,
            "meetsThreshold": enough,
            "merged": summary.merged,
            "duplicates": duplicates,
        },
        "skills": skills,
        "unmatched": unmatched,
    }


def _normalize_quality_map(value):
    if value is None:
        return {}
    if isinstance(value, quality.QualitySummary):
        return {
            row.name: {
                "ok": row.ok,
                "status": row.status,
                "warningCount": row.warning_count,
                "infoCount": row.info_count,
                "issues": [iss.to_dict() for iss in row.issues],
            }
            for row in value.rows
        }
    return value


def build_dashboard_data(
    events,
    copies,
    now,
    sessions=None,
    evals: list[dict] | None = None,
    *,
    evals_dir: Path | None = None,
    follow_by_agent=None,
    quality_by_agent=None,
    min_follow_sessions: int = followthrough.DEFAULT_MIN_SESSIONS,
    low_follow_rate: float = followthrough.DEFAULT_LOW_RATE,
    min_days: int = 30,
    min_sessions: int = 20,
):
    session_list = list(sessions) if sessions is not None else None
    all_disk_copies = [c for c in copies if inventory._is_file(Path(c.path))]
    all_q_map = quality.quality_map(all_disk_copies) if (quality_by_agent is None and all_disk_copies) else {}

    agents_data = {}
    for ag in DASHBOARD_AGENTS:
        ag_copies = copies if ag == "all" else [c for c in copies if ag in getattr(c, "agents", ("copilot",))]

        if quality_by_agent is not None:
            if isinstance(quality_by_agent, dict) and any(k in quality_by_agent for k in DASHBOARD_AGENTS):
                q_map = _normalize_quality_map(
                    quality_by_agent.get(ag) or (quality_by_agent.get("all") if ag == "all" else {})
                )
            else:
                base_q = _normalize_quality_map(quality_by_agent)
                allowed = {c.name.lower() for c in ag_copies}
                q_map = {k: v for k, v in base_q.items() if k.lower() in allowed}
        else:
            ag_disk = [c for c in ag_copies if inventory._is_file(Path(c.path))]
            if not ag_disk:
                q_map = {}
            elif len(ag_disk) == len(all_disk_copies):
                q_map = all_q_map
            else:
                q_map = quality.quality_map(ag_disk)

        if follow_by_agent is not None:
            ag_ft = follow_by_agent.get(ag) or {}
            ft_recent = ag_ft.get("30d", [])
            ft_history = ag_ft.get("all", [])
        elif session_list is not None:
            if ag == "all" or ag in followthrough.FOLLOW_AGENTS:
                ft_agent = None if ag == "all" else ag
                ft_recent = followthrough.analyze(session_list, ag_copies, now, 30, agent=ft_agent)
                ft_history = followthrough.analyze(session_list, ag_copies, now, None, agent=ft_agent)
            else:
                ft_recent = []
                ft_history = []
        else:
            ft_recent = None
            ft_history = None

        low_ft_map = (
            {
                r.name.lower(): (
                    followthrough.row_status(r, min_sessions=min_follow_sessions, low_rate=low_follow_rate)
                    == "low-followthrough"
                )
                for r in ft_recent
            }
            if ft_recent is not None
            else None
        )
        usefulness_scores = evals_mod.score_skills(
            events,
            ag_copies,
            now,
            evals,
            evals_dir=evals_dir,
            agent=None if ag == "all" else ag,
            follow_by_skill=low_ft_map,
        )
        recent = report.summarize(
            events, copies, now, 30, agent=ag, evals=evals, usefulness_scores=usefulness_scores
        )
        history = report.summarize_all(
            events, copies, now, agent=ag, evals=evals, usefulness_scores=usefulness_scores
        )

        agents_data[ag] = {
            "30d": _range_data(recent, q_map, ft_recent, min_follow_sessions, low_follow_rate, min_days, min_sessions),
            "all": _range_data(history, q_map, ft_history, min_follow_sessions, low_follow_rate, min_days, min_sessions),
        }
    return {
        "ranges": agents_data["all"],
        "agents": agents_data,
    }


_HTML_PREFIX = '''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Agent Skill Usage Dashboard</title>
<style>
:root{color-scheme:light;--ink:#1c2434;--muted:#647087;--line:#dce2eb;--paper:#fff;--wash:#f4f6fa;--blue:#3268c8;--green:#3c9275;--gold:#d7952b;--amber-bg:#fef3dc;--amber-ink:#93560e;--info-bg:#eaf0fc;--info-ink:#174b9f;--shadow:0 14px 40px #24354d12}
*{box-sizing:border-box}body{margin:0;background:var(--wash);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1320px;margin:0 auto;padding:42px 28px 64px}.eyebrow{text-transform:uppercase;letter-spacing:.14em;font-size:12px;font-weight:750;color:var(--blue)}
h1{margin:6px 0 4px;font-size:clamp(28px,4vw,42px);letter-spacing:-.04em}.lede{margin:0;color:var(--muted)}
.view-tabs{display:flex;overflow-x:auto;gap:4px;border-bottom:1px solid var(--line);margin:22px 0 0;scrollbar-width:none}.view-tabs::-webkit-scrollbar{display:none}[role="tab"]{position:relative;flex:none;border:0;border-radius:9px 9px 0 0;background:transparent;padding:10px 16px;color:var(--muted);font-weight:700}[role="tab"]:hover{border:0;color:var(--ink)}[role="tab"][aria-selected="true"]{color:var(--blue)}[role="tab"][aria-selected="true"]::after{content:"";position:absolute;inset:auto 0 0;border-block-end:3px solid var(--blue)}.tab-panels{display:grid}.tab-panels>[role="tabpanel"]{grid-area:1/1;min-width:0}
.toolbar{display:flex;flex-wrap:wrap;gap:18px;align-items:center;justify-content:space-between;margin:20px 0 18px}.control-group{display:flex;gap:6px;align-items:center;flex-wrap:wrap}.control-label{font-size:12px;font-weight:700;color:var(--muted);margin-right:5px}
button{font:inherit;color:var(--ink);background:var(--paper);border:1px solid var(--line);border-radius:9px;padding:8px 12px;cursor:pointer}button:hover{border-color:var(--blue)}button[aria-pressed="true"]{background:#eaf0fc;border-color:#9bb5e7;color:#174b9f;font-weight:700}button:focus-visible{outline:3px solid #7aa5ef;outline-offset:2px}
.report-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.report-list{margin:8px 0 0;padding-left:20px;font-size:13px}.report-list li{margin:5px 0}.report-actions{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:10px 0 14px}.report-pre{margin:0;padding:16px;border:1px solid var(--line);border-radius:11px;background:var(--wash);font:12.5px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-x:auto}
@media(max-width:760px){.report-grid{grid-template-columns:1fr}}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;margin:18px 0 24px}.card,.panel{background:var(--paper);border:1px solid var(--line);border-radius:15px;box-shadow:var(--shadow)}.card{padding:18px 20px}.card span{display:block;color:var(--muted);font-size:13px}.card strong{display:block;margin-top:3px;font-size:29px;letter-spacing:-.03em}
.signal-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin-top:12px}.signal-stat{padding:12px 14px;border:1px solid var(--line);border-radius:11px;background:var(--wash)}.signal-stat span{display:block;color:var(--muted);font-size:12px}.signal-stat strong{display:block;margin-top:2px;font-size:22px;letter-spacing:-.02em}
.panel{padding:22px;margin:16px 0}.panel h2{font-size:19px;margin:0 0 4px;letter-spacing:-.02em}.panel-intro{margin:0 0 16px;color:var(--muted);font-size:13px}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin:13px 0 17px;color:var(--muted);font-size:12px}.legend span{display:inline-flex;align-items:center;gap:6px}.swatch{width:10px;height:10px;border-radius:3px;display:inline-block}.agent-read{background:var(--blue)}.user-slash{background:var(--green)}.skill-tool{background:var(--gold)}
.chart{display:grid;gap:11px}.chart-row{display:grid;grid-template-columns:minmax(120px,220px) 1fr 74px;gap:12px;align-items:center}.chart-name{overflow-wrap:anywhere;font-size:13px;font-weight:650}.bar-track{height:15px;background:#edf0f5;border-radius:99px;display:flex;overflow:hidden}.bar-segment{height:100%;min-width:0}.bar-total{text-align:right;color:var(--muted);font-size:12px;font-variant-numeric:tabular-nums}.zero-label{color:var(--muted);font-size:12px}
.table-scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;min-width:1360px;font-size:13px}th,td{text-align:left;padding:11px 10px;border-bottom:1px solid var(--line);vertical-align:top}th{font-size:11px;text-transform:uppercase;letter-spacing:.07em;color:var(--muted);white-space:nowrap}td.num{font-variant-numeric:tabular-nums;text-align:right}.status{display:inline-block;padding:2px 8px;border-radius:999px;background:#edf1f7;font-size:11px;font-weight:700;white-space:nowrap}.status.observed,.status.loaded,.status.clean,.status.high-value{background:#e6f4ef;color:#246b55}.status.warning{background:var(--amber-bg);color:var(--amber-ink)}.status.info,.status.under-triggered{background:var(--info-bg);color:var(--info-ink)}.status.low-benefit{background:#fdecea;color:#9b2c2c}.tier{display:inline-block;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700;margin-left:5px;white-space:nowrap}.tier-S{background:#e6f4ef;color:#1b5e46}.tier-A{background:var(--info-bg);color:var(--info-ink)}.tier-B{background:#edf1f7;color:#334155}.tier-C{background:var(--amber-bg);color:var(--amber-ink)}.tier-D{background:#fdecea;color:#9b2c2c}.eval-nudge{margin-top:4px;font-size:11px;text-align:left}.issue-codes{margin-top:4px;font-size:11px;color:var(--muted);overflow-wrap:anywhere}.source-tags{color:var(--muted);overflow-wrap:anywhere}.empty{padding:12px 14px;background:#f2f5fa;border-radius:9px;color:var(--muted);font-size:13px}.note{color:var(--muted);font-size:13px}.unmatched-table{min-width:580px}.footer{color:var(--muted);font-size:12px;margin-top:22px}.cleanup-bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:12px 14px;margin:0 0 14px;border:1px solid var(--line);border-radius:11px;background:var(--wash)}.cleanup-cmd{flex:1 1 260px;padding:7px 10px;border:1px solid var(--line);border-radius:8px;background:var(--paper);font:12px/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;overflow-x:auto;white-space:nowrap}.signal-badges{display:flex;flex-wrap:wrap;gap:4px;align-items:center}.cleanup-check{width:16px;height:16px;cursor:pointer}.cleanup-check:disabled{cursor:not-allowed;opacity:.45}
@media(max-width:760px){main{padding:28px 16px 44px}.cards,.signal-grid{grid-template-columns:repeat(2,minmax(0,1fr))}.chart-row{grid-template-columns:minmax(90px,150px) 1fr 58px;gap:8px}.panel{padding:17px}}
@media(max-width:420px){.cards,.signal-grid{gap:8px}.card{padding:13px}.card strong{font-size:24px}.chart-row{grid-template-columns:1fr 54px}.chart-name{grid-column:1/-1}}
</style>
</head>
<body>
<main>
<header><div class="eyebrow">Local snapshot</div><h1>Agent Skill Usage</h1>
<p class="lede">Observed skill-load metadata, support-file follow-through, static quality checks, and evaluation scores alongside the inventory scanned when this dashboard was generated.</p></header>
<div class="view-tabs" id="view-tabs" role="tablist" focusgroup="tablist nomemory" aria-label="View">
<button type="button" role="tab" id="tab-dashboard" data-tab="dashboard" aria-selected="true" focusgroupstart>Dashboard</button>
<button type="button" role="tab" id="tab-report" data-tab="report" aria-selected="false">Report</button>
</div>
<div class="toolbar">
<div class="control-group" id="agent-control" role="group" aria-label="Agent">
<span class="control-label">Agent</span><button type="button" data-agent="all" aria-pressed="true">All agents</button><button type="button" data-agent="copilot" aria-pressed="false">Copilot</button><button type="button" data-agent="claude" aria-pressed="false">Claude</button><button type="button" data-agent="antigravity" aria-pressed="false">Antigravity</button><button type="button" data-agent="pi" aria-pressed="false">Pi Agent</button><button type="button" data-agent="hermes" aria-pressed="false">Hermes Agent</button><button type="button" data-agent="codex" aria-pressed="false">Codex</button>
</div>
<div class="control-group" id="range-control" role="group" aria-label="Time range">
<span class="control-label">Time range</span><button type="button" data-range="30d" aria-pressed="true">Last 30 days</button><button type="button" data-range="all" aria-pressed="false">All recorded history</button>
</div>
<div class="control-group" id="filter-control" role="group" aria-label="Skill filter">
<span class="control-label">Show</span><button type="button" data-filter="all" aria-pressed="true">All skills</button><button type="button" data-filter="observed" aria-pressed="false">Observed</button><button type="button" data-filter="not-observed" aria-pressed="false">Not observed</button><button type="button" data-filter="needs-attention" aria-pressed="false">Needs attention</button><button type="button" data-filter="cleanup-candidates" aria-pressed="false">Cleanup candidates</button><button type="button" data-filter="evaluated" aria-pressed="false">Evaluated</button><button type="button" data-filter="missing-evals" aria-pressed="false">Missing evals</button><button type="button" data-filter="non-builtin" aria-pressed="false">Exclude built-in</button><button type="button" data-filter="unmatched" aria-pressed="false">Unmatched loads</button>
</div></div>
<div class="tab-panels" id="tab-panels">
<div id="panel-dashboard" role="tabpanel" aria-labelledby="tab-dashboard">
<section class="cards" aria-label="Summary">
<div class="card"><span>Installed skills</span><strong id="installed-count">0</strong></div><div class="card"><span>Recorded loads</span><strong id="load-count">0</strong></div><div class="card"><span>Observed skills</span><strong id="observed-count">0</strong></div><div class="card"><span>Not observed</span><strong id="not-observed-count">0</strong></div></section>
<section id="quality-summary-panel" class="panel" aria-label="Quality and follow-through signals"><h2>Quality &amp; follow-through signals</h2><p class="panel-intro">Static hygiene findings and post-load support-file follow-through (&lt; 30% across &gt;= 5 scored sessions) are review signals rather than task-outcome verdicts.</p>
<div class="signal-grid"><div class="signal-stat"><span>Needs attention</span><strong id="needs-attention-count">0</strong></div><div class="signal-stat"><span>Quality warnings</span><strong id="quality-warning-count">0</strong></div><div class="signal-stat"><span>Clean skills</span><strong id="quality-clean-count">0</strong></div><div class="signal-stat"><span>Low follow-through</span><strong id="low-followthrough-count">0</strong></div></div></section>
<section id="eval-summary-panel" class="panel" aria-label="Eval readiness and usefulness"><h2>Eval readiness &amp; usefulness</h2><p class="panel-intro">Composite usefulness score (0–100, tiers S–D) combines eval rigor, measured efficacy, and 30-day usage. Skills without valid evals are capped at 20 (Tier D).</p>
<div class="signal-grid"><div class="signal-stat"><span>Evaluated skills</span><strong id="evaluated-count">0</strong></div><div class="signal-stat"><span>Missing evals</span><strong id="missing-evals-count">0</strong></div><div class="signal-stat"><span>Avg usefulness</span><strong id="avg-usefulness-score">—</strong></div><div class="signal-stat"><span>Tier S / A</span><strong id="top-tier-count">0</strong></div></div></section>
<p id="empty-events" class="empty" hidden>No valid load events are recorded in this range.</p>
<p id="empty-inventory" class="empty" hidden>No skills were found in the current inventory. Unmatched recorded loads may still be listed below.</p>
<section class="panel"><h2>Loads by skill</h2><p class="panel-intro">Each bar is split by load source. Every current inventory skill is included, including zero-load skills.</p>
<div class="legend" aria-label="Load source legend"><span><i class="swatch agent-read"></i>Agent read</span><span><i class="swatch user-slash"></i>User slash</span><span><i class="swatch skill-tool"></i>Skill tool</span></div><div id="chart" class="chart"></div><p id="empty-filtered-chart" class="empty" hidden>No inventoried skills match this filter.</p></section>
<section class="panel"><h2>Skill details</h2><p class="panel-intro">Not observed means no loads were recorded in the selected range; it does not mean a skill is unnecessary. Eval scores show with-skill pass rate and lift over baseline.</p>
<div id="cleanup-bar" class="cleanup-bar" aria-label="Skill cleanup helper"><span id="cleanup-count" class="note">0 selected for cleanup</span><button type="button" id="select-candidates-btn">Select cleanup candidates</button><button type="button" id="clear-selection-btn">Clear</button><code id="cleanup-command" class="cleanup-cmd">Select skills below to build a removal command.</code><button type="button" id="copy-cleanup-btn" disabled>Copy command</button><span id="copy-cleanup-status" class="note" aria-live="polite"></span></div>
<div class="table-scroll"><table><thead><tr><th>Select</th><th>Skill</th><th>Copies</th><th>Inventory sources</th><th>Agent read</th><th>User slash</th><th>Skill tool</th><th>Total</th><th>Sessions</th><th>Last load</th><th>Signals</th><th>Follow-through</th><th>Quality</th><th>Eval score</th><th>Benefit</th><th>Usefulness</th><th>Status</th></tr></thead><tbody id="skills-table"></tbody></table></div><p id="empty-filtered-table" class="empty" hidden>No inventoried skills match this filter.</p></section>
<section id="unmatched-section" class="panel"><h2>Unmatched loads</h2><p class="panel-intro">An unmatched name has no current inventory match. It may have been removed, renamed, or be outside scanned locations; historical inventory snapshots are not retained, so the cause is unknown.</p>
<div class="table-scroll"><table class="unmatched-table"><thead><tr><th>Recorded skill name</th><th>Loads</th><th>Load sources</th><th>Last seen</th></tr></thead><tbody id="unmatched-table"></tbody></table></div><p id="empty-unmatched" class="empty" hidden>No unmatched loads in this range.</p></section>
</div>
<div id="panel-report" role="tabpanel" aria-labelledby="tab-report" hidden="until-found">
<div class="report-view">
<section class="panel" aria-label="Coverage and review threshold"><h2>Coverage &amp; review threshold</h2><p class="panel-intro">Reflects the selected agent and time range. Inventory reflects today rather than historical availability.</p><ul id="report-meta-list" class="report-list"></ul></section>
<div class="report-grid">
<section class="panel" aria-label="Not observed skills"><h2 id="report-idle-heading">Not observed</h2><p class="panel-intro">Zero recorded loads in this window is a review signal rather than proof a skill is unnecessary.</p><ul id="report-idle-list" class="report-list"></ul><p id="empty-report-idle" class="empty" hidden>None.</p></section>
<section class="panel" aria-label="Duplicate skill names"><h2>Duplicate names</h2><p class="panel-intro">Physical copies sharing a skill name across scanned locations.</p><ul id="report-dupes-list" class="report-list"></ul><p id="empty-report-dupes" class="empty" hidden>None.</p></section>
</div>
<section class="panel" aria-label="Markdown report"><h2>Markdown report</h2><p class="panel-intro">Full formatted load and usefulness report for the selected agent and time range.</p>
<div class="report-actions"><button type="button" id="copy-report-btn">Copy Markdown</button><button type="button" id="download-report-btn">Download .md</button><span id="copy-report-status" class="note" aria-live="polite"></span></div>
<pre id="report-markdown" class="report-pre"></pre></section>
</div>
</div>
</div>
<p class="footer">This file is a generated snapshot. It contains skill names and aggregate usage metadata only. No data is uploaded or refreshed automatically.</p>
</main>
<script id="dashboard-data" type="application/json">'''

_HTML_SUFFIX = '''</script>
<script>
"use strict";
const dashboardData = JSON.parse(document.getElementById("dashboard-data").textContent);
const sourceOrder = ["agent-read", "user-slash", "skill-tool"];
let selectedTab = "dashboard";
let selectedAgent = "all";
let selectedRange = "30d";
let selectedFilter = "all";
let selectedCleanup = new Set();
const hasFocusgroup = Object.hasOwn(HTMLElement.prototype, "focusGroup");
const tabListEl = document.getElementById("view-tabs");
const tabButtons = Array.from(tabListEl.querySelectorAll('[role="tab"]'));
const tabPanels = {
    dashboard: document.getElementById("panel-dashboard"),
    report: document.getElementById("panel-report"),
};

function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
}

function cell(row, value, className) {
    const node = element("td", className || "", value === null || value === undefined || value === "" ? "—" : String(value));
    row.appendChild(node);
}

function fmtPct(val) {
    if (val === null || val === undefined) return "—";
    return Math.round(val * 100) + "%";
}

function fmtDelta(val) {
    if (val === null || val === undefined) return "—";
    const pct = Math.round(val * 100);
    return (pct >= 0 ? "+" : "") + pct + "%";
}

function followCell(row, ft) {
    const td = element("td");
    if (ft && ft.sessionsScored > 0 && ft.rate !== null && ft.rate !== undefined) {
        const label = Math.round(ft.rate * 100) + "% (" + ft.sessionsFollowed + "/" + ft.sessionsScored + ")";
        if (ft.low) {
            const badge = element("span", "status warning", label);
            badge.title = "Low follow-through (< 30% across >= 5 scored sessions)";
            td.appendChild(badge);
        } else {
            td.textContent = label;
        }
    } else {
        td.textContent = "—";
    }
    row.appendChild(td);
}

function qualityCell(row, q) {
    const td = element("td");
    if (!q || !q.scanned) {
        td.textContent = "—";
    } else if (q.warningCount > 0) {
        const label = q.warningCount === 1 ? "1 warning" : q.warningCount + " warnings";
        td.appendChild(element("span", "status warning", label));
        if (q.issueCodes && q.issueCodes.length) {
            td.appendChild(element("div", "issue-codes", q.issueCodes.join(", ")));
        }
    } else if (q.infoCount > 0) {
        const label = q.infoCount === 1 ? "1 info" : q.infoCount + " infos";
        td.appendChild(element("span", "status info", label));
        if (q.issueCodes && q.issueCodes.length) {
            td.appendChild(element("div", "issue-codes", q.issueCodes.join(", ")));
        }
    } else {
        td.appendChild(element("span", "status clean", "Clean"));
    }
    row.appendChild(td);
}

function evalCell(row, ev, u) {
    const td = element("td", "num");
    td.appendChild(element("div", "", ev ? fmtPct(ev.score) : "—"));
    if (u && u.nudge) {
        td.appendChild(element("div", "note eval-nudge", u.nudge));
    }
    row.appendChild(td);
}

function usefulnessCell(row, u) {
    const td = element("td");
    if (!u || u.score === null || u.score === undefined) {
        td.textContent = "—";
    } else {
        td.appendChild(document.createTextNode(String(u.score)));
        if (u.tier) {
            td.appendChild(element("span", "tier tier-" + u.tier, "(" + u.tier + ")"));
        }
    }
    row.appendChild(td);
}

function signalsCell(row, skill) {
    const td = element("td");
    const box = element("div", "signal-badges");
    if (skill.autoRate !== null && skill.autoRate !== undefined) {
        const autoBadge = element("span", "status", "Auto " + Math.round(skill.autoRate * 100) + "%");
        autoBadge.title = "Autonomous load share (agent-read + skill-tool)";
        box.appendChild(autoBadge);
    }
    if (skill.manualHeavy) {
        const mh = element("span", "status warning", "Manual-heavy");
        mh.title = "Mostly manual /slash loads (< 20% auto across >= 5 loads)";
        box.appendChild(mh);
    }
    if (skill.agentSkew) {
        const skew = element("span", "status warning", "Agent skew");
        skew.title = "0 loads on active agents: " + (skill.skewedAgents || []).join(", ");
        box.appendChild(skew);
    }
    if (skill.copyDrift === "diverged") {
        const div = element("span", "status warning", "Diverged");
        div.title = "Duplicate copies have differing contents";
        box.appendChild(div);
    }
    if (skill.cleanupCandidate) {
        const cc = element("span", "status info", "Cleanup");
        cc.title = "Cleanup reasons: " + (skill.cleanupReasons || []).join(", ");
        box.appendChild(cc);
    }
    if (box.childElementCount === 0) {
        td.textContent = "—";
    } else {
        td.appendChild(box);
    }
    row.appendChild(td);
}

function quoteSkillArg(name) {
    return /^[A-Za-z0-9._-]+$/.test(name) ? name : "'" + name.replace(/'/g, "'\"'\"'") + "'";
}

function getCurrentView() {
    const agentRanges = (dashboardData.agents && dashboardData.agents[selectedAgent]) || dashboardData.ranges;
    return agentRanges[selectedRange];
}

function updateCleanupBar(view) {
    const removableNames = new Set((view.skills || []).filter(s => s.removable).map(s => s.name));
    for (const name of Array.from(selectedCleanup)) {
        if (!removableNames.has(name)) selectedCleanup.delete(name);
    }
    const chosen = (view.skills || []).filter(s => selectedCleanup.has(s.name)).map(s => s.name);
    document.getElementById("cleanup-count").textContent = chosen.length + " selected for cleanup";
    const cmdEl = document.getElementById("cleanup-command");
    const copyBtn = document.getElementById("copy-cleanup-btn");
    if (chosen.length) {
        cmdEl.textContent = "python3 skill_usage.py remove " + chosen.map(quoteSkillArg).join(" ");
        copyBtn.disabled = false;
    } else {
        cmdEl.textContent = "Select skills below to build a removal command.";
        copyBtn.disabled = true;
    }
    const candidateCount = (view.skills || []).filter(s => s.cleanupCandidate).length;
    document.getElementById("select-candidates-btn").disabled = candidateCount === 0;
    document.getElementById("clear-selection-btn").disabled = chosen.length === 0;
    document.getElementById("copy-cleanup-status").textContent = "";
}

function render() {
    const agentRanges = (dashboardData.agents && dashboardData.agents[selectedAgent]) || dashboardData.ranges;
    const view = agentRanges[selectedRange];
    const summary = view.summary;
    const qSummary = view.qualitySummary || {needsAttentionSkills: 0, warningSkills: 0, cleanSkills: 0, lowFollowSkills: 0};
    const eSummary = view.evalSummary || {evaluatedSkills: 0, missingEvalsSkills: 0, avgUsefulnessScore: null, tierCounts: {S: 0, A: 0, B: 0, C: 0, D: 0}};
    const tiers = eSummary.tierCounts || {S: 0, A: 0, B: 0, C: 0, D: 0};
    document.getElementById("installed-count").textContent = summary.installedSkills;
    document.getElementById("load-count").textContent = summary.recordedLoads;
    document.getElementById("observed-count").textContent = summary.observedSkills;
    document.getElementById("not-observed-count").textContent = summary.notObservedSkills;
    document.getElementById("needs-attention-count").textContent = qSummary.needsAttentionSkills;
    document.getElementById("quality-warning-count").textContent = qSummary.warningSkills;
    document.getElementById("quality-clean-count").textContent = qSummary.cleanSkills;
    document.getElementById("low-followthrough-count").textContent = qSummary.lowFollowSkills;
    document.getElementById("evaluated-count").textContent = eSummary.evaluatedSkills || 0;
    document.getElementById("missing-evals-count").textContent = eSummary.missingEvalsSkills || 0;
    document.getElementById("avg-usefulness-score").textContent = eSummary.avgUsefulnessScore !== null && eSummary.avgUsefulnessScore !== undefined ? eSummary.avgUsefulnessScore + "/100" : "—";
    document.getElementById("top-tier-count").textContent = (tiers.S || 0) + (tiers.A || 0);
    document.getElementById("empty-events").hidden = summary.recordedLoads > 0;
    document.getElementById("empty-inventory").hidden = summary.installedSkills > 0;

    const skills = selectedFilter === "observed" ? view.skills.filter(skill => skill.observed)
        : selectedFilter === "not-observed" ? view.skills.filter(skill => !skill.observed)
        : selectedFilter === "needs-attention" ? view.skills.filter(skill => skill.needsAttention)
        : selectedFilter === "cleanup-candidates" ? view.skills.filter(skill => skill.cleanupCandidate)
        : selectedFilter === "evaluated" ? view.skills.filter(skill => skill.eval !== null && skill.eval !== undefined)
        : selectedFilter === "missing-evals" ? view.skills.filter(skill => skill.usefulnessScore ? (skill.usefulnessScore.evalStatus === "missing" || skill.usefulnessScore.evalStatus === "invalid") : !skill.eval)
        : selectedFilter === "non-builtin" ? view.skills.filter(skill => !skill.sources.every(s => s.startsWith("builtin:")))
        : selectedFilter === "unmatched" ? [] : view.skills;
    updateCleanupBar(view);
    const chart = document.getElementById("chart");
    chart.replaceChildren();
    const table = document.getElementById("skills-table");
    table.replaceChildren();
    const maxTotal = Math.max(1, ...skills.map(skill => skill.total));

    for (const skill of skills) {
        const chartRow = element("div", "chart-row");
        chartRow.appendChild(element("div", "chart-name", skill.name));
        const track = element("div", "bar-track");
        track.setAttribute("role", "img");
        track.setAttribute("aria-label", skill.name + ": " + skill.total + " total loads");
        for (const source of sourceOrder) {
            const count = skill.counts[source] || 0;
            const segment = element("span", "bar-segment " + source);
            segment.style.width = (count / maxTotal * 100) + "%";
            segment.setAttribute("aria-label", source + ": " + count);
            segment.title = source + ": " + count;
            track.appendChild(segment);
        }
        chartRow.appendChild(track);
        chartRow.appendChild(element("span", skill.total ? "bar-total" : "zero-label", skill.total ? skill.total + " loads" : "0 loads"));
        chart.appendChild(chartRow);

        const tr = element("tr");
        const selectTd = element("td");
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "cleanup-check";
        cb.setAttribute("aria-label", "Select " + skill.name + " for cleanup");
        if (!skill.removable) {
            cb.disabled = true;
            cb.title = "Managed by plugin/built-in; uninstall via its owning agent/plugin";
        } else {
            cb.checked = selectedCleanup.has(skill.name);
            cb.addEventListener("change", () => {
                if (cb.checked) selectedCleanup.add(skill.name);
                else selectedCleanup.delete(skill.name);
                updateCleanupBar(getCurrentView());
            });
        }
        selectTd.appendChild(cb);
        tr.appendChild(selectTd);
        cell(tr, skill.name);
        cell(tr, skill.copyCount, "num");
        cell(tr, skill.sources.join(", "), "source-tags");
        for (const source of sourceOrder) cell(tr, skill.counts[source], "num");
        cell(tr, skill.total, "num");
        cell(tr, skill.sessions, "num");
        cell(tr, skill.last ? skill.last.slice(0, 10) : "—");
        signalsCell(tr, skill);
        followCell(tr, skill.followthrough);
        qualityCell(tr, skill.quality);
        const ev = skill.eval;
        evalCell(tr, ev, skill.usefulnessScore);
        cell(tr, ev ? fmtDelta(ev.delta) : "—", "num");
        usefulnessCell(tr, skill.usefulnessScore);
        const status = element("td");
        const label = skill.usefulness || (skill.observed ? "observed" : "not-observed");
        const badgeText = label === "observed" ? "Observed" : label === "not-observed" ? "Not observed" : label;
        const badgeClass = label === "observed" || label === "loaded" || label === "high-value" ? "status " + label
            : label === "under-triggered" || label === "low-benefit" ? "status " + label
            : "status";
        status.appendChild(element("span", badgeClass, badgeText));
        tr.appendChild(status);
        table.appendChild(tr);
    }
    document.getElementById("empty-filtered-chart").hidden = skills.length > 0;
    document.getElementById("empty-filtered-table").hidden = skills.length > 0;

    const unmatchedSection = document.getElementById("unmatched-section");
    unmatchedSection.hidden = selectedFilter !== "all" && selectedFilter !== "unmatched";
    const unmatchedTable = document.getElementById("unmatched-table");
    unmatchedTable.replaceChildren();
    for (const unmatched of view.unmatched) {
        const tr = element("tr");
        cell(tr, unmatched.name);
        cell(tr, unmatched.loads, "num");
        cell(tr, unmatched.sources.join(", "), "source-tags");
        cell(tr, unmatched.last ? unmatched.last.slice(0, 10) : "—");
        unmatchedTable.appendChild(tr);
    }
    document.getElementById("empty-unmatched").hidden = view.unmatched.length > 0;
    renderReport(view);
}

function renderReport(view) {
    const rep = view.report;
    const metaList = document.getElementById("report-meta-list");
    metaList.replaceChildren();
    const idleList = document.getElementById("report-idle-list");
    idleList.replaceChildren();
    const dupesList = document.getElementById("report-dupes-list");
    dupesList.replaceChildren();
    const pre = document.getElementById("report-markdown");
    if (!rep) {
        pre.textContent = "";
        document.getElementById("empty-report-idle").hidden = false;
        document.getElementById("empty-report-dupes").hidden = false;
        return;
    }
    const started = rep.started || "no events recorded yet";
    metaList.appendChild(element("li", "", "Window: " + (selectedRange === "30d" ? "last " + rep.days + " days" : "all recorded history (" + rep.days + " days)") + " (tracking started: " + started + ")"));
    metaList.appendChild(element("li", "", "Coverage in window: " + rep.windowDays + " days, " + rep.sessions + " sessions"));
    metaList.appendChild(element("li", "", rep.meetsThreshold ? "Coverage meets the review threshold (" + rep.minDays + " days, " + rep.minSessions + " sessions)." : "Insufficient data for review candidates: " + rep.windowDays + " of " + rep.minDays + " days, " + rep.sessions + " of " + rep.minSessions + " sessions."));
    if (rep.merged) {
        metaList.appendChild(element("li", "", rep.merged + " agent reads were merged into the slash load that triggered them."));
    }

    document.getElementById("report-idle-heading").textContent = rep.meetsThreshold ? "Review candidates (not observed)" : "Not observed (insufficient data)";
    const idleSkills = view.skills.filter(s => !s.observed);
    for (const skill of idleSkills) {
        let text = skill.name + " (" + skill.sources.join(", ") + ")";
        if (skill.eval) {
            text += " — eval " + fmtPct(skill.eval.score) + ", " + fmtDelta(skill.eval.delta) + " benefit (" + (skill.usefulness || "not-observed") + ")";
        }
        idleList.appendChild(element("li", "", text));
    }
    document.getElementById("empty-report-idle").hidden = idleSkills.length > 0;

    for (const dup of rep.duplicates || []) {
        const driftSuffix = dup.copyDrift ? " — " + dup.copyDrift : "";
        dupesList.appendChild(element("li", "", dup.name + " (" + dup.copyCount + " copies: " + dup.sources.join(", ") + ")" + driftSuffix));
    }
    document.getElementById("empty-report-dupes").hidden = (rep.duplicates || []).length > 0;

    pre.textContent = rep.markdown || "";
    document.getElementById("copy-report-status").textContent = "";
}

function selectTab(tabName, shouldFocus) {
    selectedTab = tabName === "report" ? "report" : "dashboard";
    for (const tab of tabButtons) {
        const isActive = tab.dataset.tab === selectedTab;
        tab.setAttribute("aria-selected", String(isActive));
        tab.toggleAttribute("focusgroupstart", isActive);
        if (!hasFocusgroup) {
            tab.tabIndex = isActive ? 0 : -1;
        }
        if (isActive) {
            try {
                tab.scrollIntoView({ block: "nearest", inline: "nearest", container: "nearest" });
            } catch (err) {
                tab.scrollIntoView({ block: "nearest", inline: "nearest" });
            }
            if (shouldFocus) tab.focus();
        }
    }
    for (const [name, panel] of Object.entries(tabPanels)) {
        panel.hidden = name === selectedTab ? false : "until-found";
    }
    document.getElementById("filter-control").hidden = selectedTab === "report";
    render();
}

for (const tab of tabButtons) {
    tab.addEventListener("click", () => selectTab(tab.dataset.tab, false));
}
if (!hasFocusgroup) {
    tabListEl.addEventListener("keydown", event => {
        const current = tabButtons.indexOf(document.activeElement);
        if (current < 0) return;
        let next = -1;
        if (event.key === "ArrowRight") next = (current + 1) % tabButtons.length;
        else if (event.key === "ArrowLeft") next = (current - 1 + tabButtons.length) % tabButtons.length;
        else if (event.key === "Home") next = 0;
        else if (event.key === "End") next = tabButtons.length - 1;
        if (next >= 0) {
            event.preventDefault();
            selectTab(tabButtons[next].dataset.tab, true);
        }
    });
}
document.getElementById("tab-panels").addEventListener("beforematch", event => {
    const matchedPanel = event.target.closest('[role="tabpanel"]');
    if (!matchedPanel) return;
    selectTab(matchedPanel.id === "panel-report" ? "report" : "dashboard", false);
});
document.getElementById("copy-report-btn").addEventListener("click", async () => {
    const text = document.getElementById("report-markdown").textContent || "";
    const status = document.getElementById("copy-report-status");
    try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
            status.textContent = "Copied.";
            return;
        }
    } catch (err) {}
    status.textContent = "Clipboard unavailable; select text below.";
});
document.getElementById("download-report-btn").addEventListener("click", () => {
    const text = document.getElementById("report-markdown").textContent || "";
    const blob = new Blob([text], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "skill-usage-report-" + selectedAgent + "-" + selectedRange + ".md";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
});

for (const button of document.querySelectorAll("[data-agent]")) {
    button.addEventListener("click", () => {
        selectedAgent = button.dataset.agent;
        document.querySelectorAll("[data-agent]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
        render();
    });
}
for (const button of document.querySelectorAll("[data-range]")) {
    button.addEventListener("click", () => {
        selectedRange = button.dataset.range;
        document.querySelectorAll("[data-range]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
        render();
    });
}
for (const button of document.querySelectorAll("[data-filter]")) {
    button.addEventListener("click", () => {
        selectedFilter = button.dataset.filter;
        document.querySelectorAll("[data-filter]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
        render();
    });
}
document.getElementById("select-candidates-btn").addEventListener("click", () => {
    const view = getCurrentView();
    for (const skill of view.skills || []) {
        if (skill.cleanupCandidate && skill.removable) selectedCleanup.add(skill.name);
    }
    render();
});
document.getElementById("clear-selection-btn").addEventListener("click", () => {
    selectedCleanup.clear();
    render();
});
document.getElementById("copy-cleanup-btn").addEventListener("click", async () => {
    const text = document.getElementById("cleanup-command").textContent || "";
    const status = document.getElementById("copy-cleanup-status");
    try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
            status.textContent = "Copied.";
            return;
        }
    } catch (err) {}
    status.textContent = "Clipboard unavailable; copy command manually.";
});
selectTab("dashboard", false);
</script>
</body>
</html>
'''


def render_html(data):
    import json

    payload = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    return _HTML_PREFIX + payload + _HTML_SUFFIX
