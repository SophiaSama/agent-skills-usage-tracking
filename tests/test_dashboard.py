import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tracker import dashboard, followthrough
from tracker.inventory import SkillCopy

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


def load(skill, source, sid, days_ago, seconds=0):
    stamp = NOW - timedelta(days=days_ago) + timedelta(seconds=seconds)
    return {
        "type": "load",
        "ts": stamp.isoformat(),
        "session_id": sid,
        "skill": skill,
        "source": source,
    }


class DashboardDataTests(unittest.TestCase):
    def test_data_groups_copies_and_builds_consistent_range_summaries(self):
        copies = [
            SkillCopy("active", "C:/private/active/SKILL.md", "personal"),
            SkillCopy("active", "C:/other/active/SKILL.md", "plugin:team/plugin"),
            SkillCopy("idle", "C:/private/idle/SKILL.md", "project"),
        ]
        events = [
            load("active", "agent-read", "s1", 2),
            load("active", "user-slash", "s2", 3),
            load("active", "agent-read", "s2", 3, 20),
            load("active", "skill-tool", "s3", 40),
            load("ghost", "skill-tool", "s4", 5),
            load("ghost", "user-slash", "s5", 4),
        ]

        data = dashboard.build_dashboard_data(events, copies, NOW)
        recent = data["ranges"]["30d"]
        history = data["ranges"]["all"]
        recent_skills = {row["name"]: row for row in recent["skills"]}
        history_skills = {row["name"]: row for row in history["skills"]}

        self.assertEqual(set(recent_skills), {"active", "idle"})
        self.assertEqual(recent_skills["active"]["copyCount"], 2)
        self.assertEqual(recent_skills["active"]["sources"], ["personal", "plugin:team/plugin"])
        self.assertEqual(recent_skills["active"]["counts"], {"agent-read": 1, "user-slash": 1, "skill-tool": 0})
        self.assertEqual(recent_skills["active"]["total"], 2)
        self.assertEqual(recent_skills["active"]["sessions"], 2)
        self.assertTrue(recent_skills["active"]["observed"])
        self.assertFalse(recent_skills["idle"]["observed"])
        self.assertNotIn("path", recent_skills["active"])

        self.assertEqual(recent["summary"], {
            "installedSkills": 2,
            "recordedLoads": 4,
            "observedSkills": 1,
            "notObservedSkills": 1,
        })
        self.assertEqual(history_skills["active"]["counts"]["skill-tool"], 1)
        self.assertEqual(history["summary"]["recordedLoads"], 5)
        self.assertEqual(history["unmatched"], [{
            "name": "ghost",
            "loads": 2,
            "sources": ["user-slash", "skill-tool"],
            "last": (NOW - timedelta(days=4)).isoformat(),
        }])

    def test_renderer_emits_offline_dashboard_controls_and_empty_states(self):
        copies = [SkillCopy("idle", "C:/private/idle/SKILL.md", "personal")]
        html = dashboard.render_html(dashboard.build_dashboard_data([], copies, NOW))

        self.assertIn('id="range-control"', html)
        self.assertIn('data-range="30d"', html)
        self.assertIn('data-range="all"', html)
        self.assertIn('data-filter="all"', html)
        self.assertIn('data-filter="observed"', html)
        self.assertIn('data-filter="not-observed"', html)
        self.assertIn('data-filter="unmatched"', html)
        self.assertIn('selectedRange = button.dataset.range', html)
        self.assertIn('selectedFilter === "observed"', html)
        self.assertIn('selectedFilter === "not-observed"', html)
        self.assertIn('selectedFilter === "unmatched"', html)
        self.assertIn("Last 30 days", html)
        self.assertIn("All recorded history", html)
        self.assertIn("overflow-x:auto", html)
        self.assertIn("No valid load events are recorded", html)
        self.assertIn("No skills were found in the current inventory", html)

    def test_empty_inventory_keeps_unmatched_loads_in_dashboard_data(self):
        data = dashboard.build_dashboard_data([load("ghost", "skill-tool", "s1", 2)], [], NOW)
        view = data["ranges"]["30d"]

        self.assertEqual(view["summary"]["installedSkills"], 0)
        self.assertEqual(view["skills"], [])
        self.assertEqual(view["unmatched"][0]["name"], "ghost")
        self.assertIn("No skills were found in the current inventory", dashboard.render_html(data))

    def test_renderer_escapes_script_like_names_and_omits_paths(self):
        name = '</script><script>alert("x")</script><img src=x onerror=alert(1)>'
        copies = [SkillCopy(name, "C:/private/secret/SKILL.md", "personal")]
        html = dashboard.render_html(dashboard.build_dashboard_data([load(name, "skill-tool", "s1", 1)], copies, NOW))

        self.assertIn(r"\u003c/script\u003e", html)
        self.assertNotIn('</script><script>alert("x")', html)
        self.assertNotIn("<img src=x", html)
        self.assertNotIn("C:/private/secret", html)
        self.assertNotIn("SKILL.md", html)
        self.assertNotIn("<link", html)
        self.assertNotIn('src="http', html.lower())
        self.assertNotIn('href="http', html.lower())
        self.assertIn("textContent", html)
        self.assertNotIn("innerHTML", html)

    def test_dashboard_integrates_static_quality_followthrough_and_needs_attention(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            healthy_dir = root / "skills" / "healthy-skill"
            (healthy_dir / "references").mkdir(parents=True)
            (healthy_dir / "SKILL.md").write_text(
                "---\nname: healthy-skill\ndescription: Use when running healthy skill checks with references/guide.md.\n---\nRead [guide](references/guide.md).\n",
                encoding="utf-8",
            )
            (healthy_dir / "references" / "guide.md").write_text("guide\n", encoding="utf-8")

            low_ft_dir = root / "skills" / "low-ft-skill"
            (low_ft_dir / "scripts").mkdir(parents=True)
            (low_ft_dir / "SKILL.md").write_text(
                "---\nname: low-ft-skill\ndescription: Use when executing validation scripts inside scripts/check.py.\n---\nRun [check](scripts/check.py).\n",
                encoding="utf-8",
            )
            (low_ft_dir / "scripts" / "check.py").write_text("print('check')\n", encoding="utf-8")

            warn_dir = root / "skills" / "warn-skill"
            warn_dir.mkdir(parents=True)
            (warn_dir / "SKILL.md").write_text("missing frontmatter body\n", encoding="utf-8")

            info_dir = root / "skills" / "info-skill"
            (info_dir / "references").mkdir(parents=True)
            (info_dir / "SKILL.md").write_text(
                "---\nname: info-skill\ndescription: Use when checking info-only unreferenced support file findings.\n---\nMain instructions only.\n",
                encoding="utf-8",
            )
            (info_dir / "references" / "extra.md").write_text("extra\n", encoding="utf-8")

            copies = [
                SkillCopy("healthy-skill", str(healthy_dir / "SKILL.md"), "project", ("claude",)),
                SkillCopy("low-ft-skill", str(low_ft_dir / "SKILL.md"), "project", ("antigravity",)),
                SkillCopy("warn-skill", str(warn_dir / "SKILL.md"), "personal", ("claude",)),
                SkillCopy("info-skill", str(info_dir / "SKILL.md"), "personal", ("codex",)),
            ]

            sessions = []
            # 5 recent Claude sessions for healthy-skill: 4 followed through (80%)
            for idx in range(5):
                ts = NOW - timedelta(days=2 + idx)
                calls = [
                    followthrough.ToolCall(
                        ts.isoformat(), "Read", {"file_path": str(healthy_dir / "SKILL.md")}
                    )
                ]
                if idx < 4:
                    calls.append(
                        followthrough.ToolCall(
                            ts.isoformat(),
                            "Read",
                            {"file_path": str(healthy_dir / "references" / "guide.md")},
                        )
                    )
                sessions.append(followthrough.Session("claude", f"cl-{idx}", ts, calls))

            # 5 recent Antigravity sessions for low-ft-skill: 1 followed through (20% < 30%)
            for idx in range(5):
                ts = NOW - timedelta(days=1 + idx)
                calls = [
                    followthrough.ToolCall(
                        ts.isoformat(), "read_file", {"Path": str(low_ft_dir / "SKILL.md")}
                    )
                ]
                if idx == 0:
                    calls.append(
                        followthrough.ToolCall(
                            ts.isoformat(),
                            "run_command",
                            {"CommandLine": f"python3 {low_ft_dir / 'scripts' / 'check.py'}"},
                        )
                    )
                sessions.append(followthrough.Session("antigravity", f"ag-{idx}", ts, calls))

            # 1 older Antigravity session (45 days ago) that followed through -> visible in 'all' (2/6 = 33.3% >= 30%)
            old_ts = NOW - timedelta(days=45)
            sessions.append(
                followthrough.Session(
                    "antigravity",
                    "ag-old",
                    old_ts,
                    [
                        followthrough.ToolCall(
                            old_ts.isoformat(), "read_file", {"Path": str(low_ft_dir / "SKILL.md")}
                        ),
                        followthrough.ToolCall(
                            old_ts.isoformat(),
                            "run_command",
                            {"CommandLine": f"python3 {low_ft_dir / 'scripts' / 'check.py'}"},
                        ),
                    ],
                )
            )

            events = [load("healthy-skill", "agent-read", "cl-0", 2)]
            data = dashboard.build_dashboard_data(events, copies, NOW, sessions=sessions)

            recent = data["ranges"]["30d"]
            history = data["ranges"]["all"]
            self.assertEqual(
                recent["summary"],
                {
                    "installedSkills": 4,
                    "recordedLoads": 1,
                    "observedSkills": 1,
                    "notObservedSkills": 3,
                },
            )
            self.assertEqual(
                recent["qualitySummary"],
                {
                    "auditedSkills": 4,
                    "cleanSkills": 2,
                    "warningSkills": 1,
                    "infoOnlySkills": 1,
                    "scoredFollowSkills": 2,
                    "lowFollowSkills": 1,
                    "needsAttentionSkills": 2,
                },
            )

            by_name_30d = {row["name"]: row for row in recent["skills"]}
            self.assertTrue(by_name_30d["healthy-skill"]["quality"]["ok"])
            self.assertEqual(by_name_30d["healthy-skill"]["quality"]["status"], "clean")
            self.assertEqual(by_name_30d["healthy-skill"]["followthrough"]["rate"], 0.8)
            self.assertFalse(by_name_30d["healthy-skill"]["needsAttention"])

            self.assertTrue(by_name_30d["low-ft-skill"]["followthrough"]["low"])
            self.assertEqual(by_name_30d["low-ft-skill"]["followthrough"]["rate"], 0.2)
            self.assertTrue(by_name_30d["low-ft-skill"]["needsAttention"])

            # In all-history, low-ft-skill is 2/6 = 33.33% (>= 30%), so no longer flagged low!
            by_name_all = {row["name"]: row for row in history["skills"]}
            self.assertFalse(by_name_all["low-ft-skill"]["followthrough"]["low"])
            self.assertFalse(by_name_all["low-ft-skill"]["needsAttention"])

            self.assertEqual(by_name_30d["warn-skill"]["quality"]["status"], "warning")
            self.assertIn("missing-frontmatter", by_name_30d["warn-skill"]["quality"]["issueCodes"])
            self.assertTrue(by_name_30d["warn-skill"]["needsAttention"])

            self.assertEqual(by_name_30d["info-skill"]["quality"]["status"], "info")
            self.assertIn("unreferenced-file", by_name_30d["info-skill"]["quality"]["issueCodes"])
            self.assertFalse(by_name_30d["info-skill"]["needsAttention"])

            # Per-agent scoping: Antigravity view only has low-ft-skill
            agy_30d = data["agents"]["antigravity"]["30d"]
            self.assertEqual([r["name"] for r in agy_30d["skills"]], ["low-ft-skill"])
            self.assertEqual(agy_30d["qualitySummary"]["lowFollowSkills"], 1)

            html = dashboard.render_html(data)
            self.assertIn('data-filter="needs-attention"', html)
            self.assertIn('selectedFilter === "needs-attention"', html)
            self.assertIn("Follow-through", html)
            self.assertIn("Quality", html)
            self.assertIn("missing-frontmatter", html)
            self.assertNotIn(str(root), html)
            self.assertNotIn("SKILL.md", html)

    def test_dashboard_usefulness_scores_eval_summary_and_missing_evals_filter(self):
        import json
        from tracker import evals

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gold_dir = root / "skills" / "gold-skill"
            (gold_dir / "evals").mkdir(parents=True)
            (gold_dir / "SKILL.md").write_text(
                "---\nname: gold-skill\ndescription: Use when validating gold skill workflows.\n---\n# Gold\n",
                encoding="utf-8",
            )
            gold_eval = gold_dir / "evals" / "evals.json"
            gold_eval.write_text(
                json.dumps(
                    {
                        "skill_name": "gold-skill",
                        "evals": [
                            {
                                "id": "pos",
                                "prompt": "Run gold check",
                                "should_trigger": True,
                                "assertions": [{"type": "contains", "value": "GOLD_OK"}],
                            },
                            {
                                "id": "neg",
                                "prompt": "Unrelated task",
                                "should_trigger": False,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            gold_digest = evals.eval_file_digest(gold_eval)

            stale_dir = root / "skills" / "stale-skill"
            (stale_dir / "evals").mkdir(parents=True)
            (stale_dir / "SKILL.md").write_text(
                "---\nname: stale-skill\ndescription: Use when testing stale eval detection.\n---\n# Stale\n",
                encoding="utf-8",
            )
            (stale_dir / "evals" / "evals.json").write_text(
                json.dumps(
                    {
                        "skill_name": "stale-skill",
                        "evals": [
                            {
                                "id": "c1",
                                "prompt": "Check stale",
                                "assertions": [{"type": "contains", "value": "OK"}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            bare_dir = root / "skills" / "bare-skill"
            bare_dir.mkdir(parents=True)
            (bare_dir / "SKILL.md").write_text(
                "---\nname: bare-skill\ndescription: Use when testing missing eval nudges.\n---\n# Bare\n",
                encoding="utf-8",
            )

            copies = [
                SkillCopy("gold-skill", str(gold_dir / "SKILL.md"), "personal", ("claude",)),
                SkillCopy("stale-skill", str(stale_dir / "SKILL.md"), "personal", ("claude",)),
                SkillCopy("bare-skill", str(bare_dir / "SKILL.md"), "personal", ("claude",)),
            ]
            events = [load("gold-skill", "agent-read", f"s{i}", 1 + (i % 5)) for i in range(10)]
            eval_records = [
                {
                    "type": "eval",
                    "ts": NOW.isoformat(),
                    "skill": "gold-skill",
                    "agent": "claude",
                    "eval_source": "provider",
                    "cases_total": 2,
                    "with_skill_rate": 1.0,
                    "baseline_rate": 0.5,
                    "benefit_delta": 0.5,
                    "evals_digest": gold_digest,
                },
                {
                    "type": "eval",
                    "ts": NOW.isoformat(),
                    "skill": "stale-skill",
                    "agent": "claude",
                    "eval_source": "provider",
                    "cases_total": 1,
                    "with_skill_rate": 1.0,
                    "baseline_rate": 0.5,
                    "benefit_delta": 0.5,
                    "evals_digest": "outdated-digest",
                },
            ]

            data = dashboard.build_dashboard_data(events, copies, NOW, evals=eval_records)
            recent = data["ranges"]["30d"]
            ev_sum = recent["evalSummary"]
            self.assertEqual(ev_sum["evaluatedSkills"], 2)
            self.assertEqual(ev_sum["missingEvalsSkills"], 1)
            self.assertEqual(ev_sum["staleEvalsSkills"], 1)
            self.assertIsNotNone(ev_sum["avgUsefulnessScore"])
            self.assertEqual(sum(ev_sum["tierCounts"].values()), 3)
            self.assertEqual(ev_sum["tierCounts"]["S"], 1)

            by_name = {s["name"]: s for s in recent["skills"]}
            self.assertEqual(by_name["gold-skill"]["usefulnessScore"]["tier"], "S")
            self.assertEqual(by_name["gold-skill"]["usefulnessScore"]["evalStatus"], "evaluated")
            self.assertEqual(by_name["gold-skill"]["usefulnessScore"]["nudge"], "")
            self.assertTrue(by_name["stale-skill"]["usefulnessScore"]["stale"])
            self.assertEqual(by_name["stale-skill"]["usefulnessScore"]["evalStatus"], "stale")
            self.assertEqual(by_name["stale-skill"]["usefulnessScore"]["nudge"], evals.NUDGE_STALE)
            self.assertEqual(by_name["bare-skill"]["usefulnessScore"]["evalStatus"], "missing")
            self.assertEqual(by_name["bare-skill"]["usefulnessScore"]["tier"], "D")
            self.assertEqual(by_name["bare-skill"]["usefulnessScore"]["nudge"], evals.NUDGE_MISSING)

            html = dashboard.render_html(data)
            self.assertIn('data-filter="missing-evals"', html)
            self.assertIn('selectedFilter === "missing-evals"', html)
            self.assertIn("Eval readiness", html)
            self.assertIn("Usefulness", html)
            self.assertIn(evals.NUDGE_MISSING, html)
            self.assertIn(evals.NUDGE_STALE, html)
            self.assertNotIn("innerHTML", html)
            self.assertNotIn(str(root), html)
            self.assertNotIn("SKILL.md", html)

    def test_dashboard_includes_report_tab_and_syncs_threshold_and_duplicates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copies = [
                SkillCopy("alpha", str(root / "a" / "alpha" / "SKILL.md"), "personal", ("claude",)),
                SkillCopy("alpha", str(root / "b" / "alpha" / "SKILL.md"), "plugin:team/p", ("claude",)),
                SkillCopy("idle-one", str(root / "a" / "idle-one" / "SKILL.md"), "personal", ("claude",)),
            ]
            events = [
                {"type": "session", "ts": (NOW - timedelta(days=5)).isoformat(), "session_id": "s0"},
                load("alpha", "agent-read", "s1", 1),
            ]
            data = dashboard.build_dashboard_data(events, copies, NOW, min_days=3, min_sessions=1)

            rep_30 = data["ranges"]["30d"]["report"]
            self.assertTrue(rep_30["meetsThreshold"])
            self.assertEqual(rep_30["minDays"], 3)
            self.assertEqual(rep_30["minSessions"], 1)
            self.assertEqual(rep_30["duplicates"], [{"name": "alpha", "copyCount": 2, "sources": ["personal", "plugin:team/p"]}])
            self.assertIn("## Review candidates (not observed)", rep_30["markdown"])
            self.assertIn("idle-one", rep_30["markdown"])

            claude_rep = data["agents"]["claude"]["all"]["report"]
            self.assertIn("# Claude skill load report", claude_rep["markdown"])

            name = '</script><script>alert("xss")</script>'
            xss_copies = [SkillCopy(name, str(root / "x" / "SKILL.md"), "personal")]
            html = dashboard.render_html(dashboard.build_dashboard_data([load(name, "skill-tool", "s2", 1)], xss_copies, NOW))
            self.assertIn('role="tablist"', html)
            self.assertIn('focusgroup="tablist nomemory"', html)
            self.assertIn('id="tab-dashboard"', html)
            self.assertIn('id="tab-report"', html)
            self.assertIn('id="panel-report"', html)
            self.assertIn('hidden="until-found"', html)
            self.assertIn("beforematch", html)
            self.assertIn('id="copy-report-btn"', html)
            self.assertIn('id="download-report-btn"', html)
            self.assertNotIn("aria-controls", html)
            self.assertNotIn("innerHTML", html)
            self.assertNotIn("SKILL.md", html)
            self.assertNotIn(str(root), html)
            self.assertNotIn('</script><script>alert("xss")', html)

    def test_dashboard_phase1_signals_cleanup_filter_and_command_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_dir = root / "a" / "shared-skill"
            b_dir = root / "b" / "shared-skill"
            idle_dir = root / "a" / "idle-personal"
            plugin_dir = root / "plug" / "idle-plugin"
            for d, content in (
                (a_dir, "---\nname: shared-skill\ndescription: Use when testing shared skill A.\n---\nA\n"),
                (b_dir, "---\nname: shared-skill\ndescription: Use when testing shared skill B.\n---\nB\n"),
                (idle_dir, "---\nname: idle-personal\ndescription: Use when testing idle personal.\n---\nI\n"),
                (plugin_dir, "---\nname: idle-plugin\ndescription: Use when testing idle plugin.\n---\nP\n"),
            ):
                d.mkdir(parents=True)
                (d / "SKILL.md").write_text(content, encoding="utf-8")

            copies = [
                SkillCopy("shared-skill", str(a_dir / "SKILL.md"), "personal", ("claude", "codex")),
                SkillCopy("shared-skill", str(b_dir / "SKILL.md"), "project", ("claude", "codex")),
                SkillCopy("idle-personal", str(idle_dir / "SKILL.md"), "personal", ("claude",)),
                SkillCopy("idle-plugin", str(plugin_dir / "SKILL.md"), "plugin:team/p", ("claude",)),
            ]
            events = [
                {"type": "session", "ts": (NOW - timedelta(days=5)).isoformat(), "session_id": "s0", "agent": "codex"},
                *[
                    {
                        "type": "load",
                        "ts": (NOW - timedelta(days=1)).isoformat(),
                        "session_id": f"s{i}",
                        "agent": "claude",
                        "skill": "shared-skill",
                        "source": "user-slash",
                    }
                    for i in range(1, 6)
                ],
            ]

            data = dashboard.build_dashboard_data(events, copies, NOW, min_days=3, min_sessions=1)
            recent = data["ranges"]["30d"]
            self.assertEqual(
                recent["signalSummary"],
                {
                    "manualHeavySkills": 1,
                    "agentSkewSkills": 1,
                    "divergedDuplicateSkills": 1,
                    "cleanupCandidateSkills": 1,
                },
            )
            by_name = {s["name"]: s for s in recent["skills"]}

            shared = by_name["shared-skill"]
            self.assertEqual(shared["autoRate"], 0.0)
            self.assertTrue(shared["manualHeavy"])
            self.assertEqual(shared["copyDrift"], "diverged")
            self.assertTrue(shared["agentSkew"])
            self.assertEqual(shared["skewedAgents"], ["codex"])
            self.assertTrue(shared["removable"])
            self.assertFalse(shared["cleanupCandidate"])
            self.assertTrue(shared["needsAttention"])

            idle_p = by_name["idle-personal"]
            self.assertTrue(idle_p["removable"])
            self.assertTrue(idle_p["cleanupCandidate"])
            self.assertEqual(idle_p["cleanupReasons"], ["review-candidate"])

            idle_plug = by_name["idle-plugin"]
            self.assertFalse(idle_plug["removable"])
            self.assertFalse(idle_plug["cleanupCandidate"])
            self.assertEqual(idle_plug["cleanupReasons"], ["review-candidate"])

            self.assertEqual(
                recent["report"]["duplicates"],
                [
                    {
                        "name": "shared-skill",
                        "copyCount": 2,
                        "sources": ["personal", "project"],
                        "copyDrift": "diverged",
                    }
                ],
            )

            html = dashboard.render_html(data)
            self.assertIn("Agent Skill Usage Dashboard", html)
            self.assertIn('data-filter="cleanup-candidates"', html)
            self.assertIn('id="cleanup-bar"', html)
            self.assertIn("python3 skill_usage.py remove ", html)
            self.assertIn("Managed by plugin/built-in", html)
            self.assertNotIn("SKILL.md", html)
            self.assertNotIn(str(root), html)


if __name__ == "__main__":
    unittest.main()