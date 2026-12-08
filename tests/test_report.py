import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from tracker import report
from tracker.inventory import SkillCopy

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)

COPIES = [
    SkillCopy("used", "/p/used/SKILL.md", "personal"),
    SkillCopy("idle", "/p/idle/SKILL.md", "personal"),
    SkillCopy("dup", "/a/dup/SKILL.md", "personal"),
    SkillCopy("dup", "/b/dup/SKILL.md", "plugin:m/p"),
]


def ts(days_ago):
    return (NOW - timedelta(days=days_ago)).isoformat()


def load(skill, source, sid, days_ago):
    return {
        "type": "load",
        "ts": ts(days_ago),
        "session_id": sid,
        "workspace": "w",
        "skill": skill,
        "path": "",
        "source": source,
    }


def load_at(skill, source, sid, seconds):
    base = NOW - timedelta(days=1)
    event = load(skill, source, sid, 0)
    event["ts"] = (base + timedelta(seconds=seconds)).isoformat()
    return event


def session(sid, days_ago):
    return {"type": "session", "ts": ts(days_ago), "session_id": sid, "workspace": "w"}


def rows_by_name(summary):
    return {row.name: row for row in summary.rows}


def enough_events():
    events = [session("old", 40)]
    events += [session(f"s{i}", 1 + i) for i in range(25)]
    events += [load("used", "agent-read", "s1", 2), load("ghost", "skill-tool", "s2", 3)]
    return events


class ReportTests(unittest.TestCase):
    def test_slash_and_the_agent_read_that_follows_count_once(self):
        events = [load_at("used", "user-slash", "s1", 0), load_at("used", "agent-read", "s1", 5)]
        summary = report.summarize(events, COPIES, NOW, 30)
        row = rows_by_name(summary)["used"]
        self.assertEqual(row.counts, {"agent-read": 0, "user-slash": 1, "skill-tool": 0})
        self.assertEqual(row.total, 1)
        self.assertEqual(summary.merged, 1)
        self.assertIn("merged into the slash load that triggered them", report.render(summary, 30, 20))

    def test_read_after_the_pairing_window_is_counted_separately(self):
        events = [load_at("used", "user-slash", "s1", 0), load_at("used", "agent-read", "s1", 121)]
        row = rows_by_name(report.summarize(events, COPIES, NOW, 30))["used"]
        self.assertEqual(row.counts["agent-read"], 1)

    def test_read_in_another_session_or_for_another_skill_is_not_merged(self):
        events = [
            load_at("used", "user-slash", "s1", 0),
            load_at("used", "agent-read", "s2", 5),
            load_at("idle", "agent-read", "s1", 5),
        ]
        summary = report.summarize(events, COPIES, NOW, 30)
        self.assertEqual(summary.merged, 0)
        self.assertEqual(rows_by_name(summary)["used"].counts["agent-read"], 1)

    def test_one_slash_absorbs_only_the_first_following_read(self):
        events = [
            load_at("used", "user-slash", "s1", 0),
            load_at("used", "agent-read", "s1", 5),
            load_at("used", "agent-read", "s1", 30),
        ]
        row = rows_by_name(report.summarize(events, COPIES, NOW, 30))["used"]
        self.assertEqual(row.counts, {"agent-read": 1, "user-slash": 1, "skill-tool": 0})

    def test_read_before_the_slash_is_not_merged(self):
        events = [load_at("used", "agent-read", "s1", 0), load_at("used", "user-slash", "s1", 5)]
        row = rows_by_name(report.summarize(events, COPIES, NOW, 30))["used"]
        self.assertEqual(row.counts["agent-read"], 1)

    def test_counts_by_source_with_sessions_and_last_load(self):
        events = [
            load("used", "agent-read", "s1", 5),
            load("used", "agent-read", "s1", 4),
            load("used", "user-slash", "s2", 6),
        ]
        row = rows_by_name(report.summarize(events, COPIES, NOW, 30))["used"]
        self.assertEqual(row.counts, {"agent-read": 2, "user-slash": 1, "skill-tool": 0})
        self.assertEqual(row.total, 3)
        self.assertEqual(row.sessions, {"s1", "s2"})
        self.assertEqual(row.last, NOW - timedelta(days=4))

    def test_all_history_includes_old_loads_and_preserves_pairing(self):
        events = [
            load("used", "user-slash", "s1", 40),
            load("used", "agent-read", "s1", 40),
            load("used", "skill-tool", "s2", 35),
            {**load("used", "agent-read", "s3", 50), "ts": "invalid"},
        ]

        history = report.summarize_all(events, COPIES, NOW)
        history_row = rows_by_name(history)["used"]
        self.assertEqual(history_row.counts, {"agent-read": 0, "user-slash": 1, "skill-tool": 1})
        self.assertEqual(history_row.sessions, {"s1", "s2"})
        self.assertEqual(history_row.last, NOW - timedelta(days=35))
        self.assertEqual(history.merged, 1)

        recent = report.summarize(events, COPIES, NOW, 30)
        self.assertEqual(rows_by_name(recent)["used"].total, 0)

    def test_insufficient_data_is_not_called_review_candidate(self):
        events = [session("s1", 3), load("used", "agent-read", "s1", 2)]
        summary = report.summarize(events, COPIES, NOW, 30)
        text = report.render(summary, 30, 20)
        self.assertIn("Insufficient data", text)
        self.assertIn("## Not observed (insufficient data)", text)
        self.assertNotIn("Review candidates", text)
        self.assertIn("idle", text)

    def test_enough_coverage_lists_review_candidates(self):
        summary = report.summarize(enough_events(), COPIES, NOW, 30)
        self.assertTrue(report.meets_threshold(summary, 30, 20))
        text = report.render(summary, 30, 20)
        self.assertIn("## Review candidates (not observed)", text)
        self.assertIn("- idle (personal)", text)

    def test_short_window_never_meets_threshold(self):
        summary = report.summarize(enough_events(), COPIES, NOW, 7)
        self.assertFalse(report.meets_threshold(summary, 30, 20))

    def test_duplicate_names_are_one_line_each_without_paths(self):
        summary = report.summarize(enough_events(), COPIES, NOW, 30)
        text = report.render(summary, 30, 20)
        self.assertIn("## Duplicate names", text)
        self.assertIn("- dup (2 copies: personal, plugin:m/p)", text)
        self.assertNotIn("/a/dup/SKILL.md", text)

    def test_loads_without_inventory_entry_are_unmatched(self):
        summary = report.summarize(enough_events(), COPIES, NOW, 30)
        self.assertEqual(rows_by_name(summary)["ghost"].copies, [])
        self.assertIn("- ghost: 1 loads", report.render(summary, 30, 20))

    def test_csv_status_values(self):
        summary = report.summarize(enough_events(), COPIES, NOW, 30)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.csv"
            report.write_csv(summary, out, True)
            with open(out, newline="", encoding="utf-8") as fh:
                rows = {row["skill"]: row for row in csv.DictReader(fh)}
        status = {name: row["status"] for name, row in rows.items()}
        self.assertEqual(
            status,
            {"used": "loaded", "idle": "review-candidate", "dup": "review-candidate", "ghost": "unmatched"},
        )
        self.assertEqual(rows["dup"]["paths"], "/a/dup/SKILL.md;/b/dup/SKILL.md")

    def test_case_insensitive_matching_and_slash_read_pairing(self):
        copies = [
            SkillCopy("My-Skill", "/p/skills/My-Skill/SKILL.md", "personal", ("copilot",)),
        ]
        # Uppercase inventory copy, lowercase slash command, uppercase agent read
        events = [
            session("s1", 2),
            load("my-skill", "user-slash", "s1", 2),
            load("My-Skill", "agent-read", "s1", 2),
        ]
        summary = report.summarize(events, copies, NOW, 30)
        self.assertEqual(summary.merged, 1)
        self.assertEqual(len(summary.rows), 1)
        row = summary.rows[0]
        self.assertEqual(row.name, "My-Skill")
        self.assertEqual(row.counts["user-slash"], 1)
        self.assertEqual(row.counts["agent-read"], 0)
        self.assertEqual(row.total, 1)

        # Confirm not-observed and unmatched lists are empty
        rendered = report.render(summary, 30, 20)
        self.assertNotIn("- My-Skill (personal)", rendered)
        self.assertIn("## Unmatched loads (no inventory entry)\n\nNone.", rendered)

    def test_render_includes_usefulness_section_without_review_candidates_phrase(self):
        from tracker import evals

        events = [session("s1", 3), load("used", "agent-read", "s1", 2)]
        scores = {
            "used": evals.UsefulnessScore(
                score=2.0,
                tier="D",
                rigor=0.0,
                efficacy=0.0,
                usage=2.0,
                eval_status="missing",
                has_evals=False,
                stale=False,
                nudge=evals.NUDGE_MISSING,
            ),
            "idle": evals.UsefulnessScore(
                score=92.0,
                tier="S",
                rigor=30.0,
                efficacy=50.0,
                usage=12.0,
                eval_status="evaluated",
                has_evals=True,
                stale=False,
                nudge="",
            ),
        }
        summary = report.summarize(events, COPIES, NOW, 30, usefulness_scores=scores)
        text = report.render(summary, 30, 20)
        self.assertIn("## Usefulness & eval readiness", text)
        self.assertIn("S: 1, A: 0, B: 0, C: 0, D: 1", text)
        self.assertIn("used (2.0/100, Tier D): add evals/evals.json", text)
        self.assertNotIn("Review candidates", text)

    def test_csv_appends_usefulness_trailing_columns(self):
        from tracker import evals

        events = [session("s1", 3), load("used", "agent-read", "s1", 2)]
        scores = {
            "used": evals.UsefulnessScore(
                score=10.0,
                tier="D",
                rigor=0.0,
                efficacy=0.0,
                usage=10.0,
                eval_status="stale",
                has_evals=True,
                stale=True,
                nudge=evals.NUDGE_STALE,
            ),
        }
        summary = report.summarize(events, COPIES, NOW, 30, usefulness_scores=scores)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "r.csv"
            report.write_csv(summary, out, False)
            with open(out, newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                self.assertEqual(
                    reader.fieldnames[-4:],
                    ["last_eval", "usefulness_score", "usefulness_tier", "eval_nudge"],
                )
                rows = {row["skill"]: row for row in reader}
        self.assertEqual(rows["used"]["usefulness_score"], "10.0")
        self.assertEqual(rows["used"]["usefulness_tier"], "D")
        self.assertEqual(rows["used"]["eval_nudge"], evals.NUDGE_STALE)
        self.assertEqual(rows["idle"]["usefulness_score"], "")
        self.assertEqual(rows["idle"]["usefulness_tier"], "")
        self.assertEqual(rows["idle"]["eval_nudge"], "")

    def test_phase1_signals_auto_rate_agent_skew_copy_drift_and_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a_dir = root / "a" / "shared-skill"
            b_dir = root / "b" / "shared-skill"
            a_dir.mkdir(parents=True)
            b_dir.mkdir(parents=True)
            (a_dir / "SKILL.md").write_text("---\nname: shared-skill\n---\nV1\n", encoding="utf-8")
            (b_dir / "SKILL.md").write_text("---\nname: shared-skill\n---\nV2\n", encoding="utf-8")

            copies = [
                SkillCopy("shared-skill", str(a_dir / "SKILL.md"), "personal", ("claude", "codex", "pi")),
                SkillCopy("shared-skill", str(b_dir / "SKILL.md"), "project", ("claude", "codex", "pi")),
                SkillCopy("manual-skill", str(root / "m" / "SKILL.md"), "personal", ("claude",)),
            ]
            events = [
                # Active agents in window: claude and codex (pi has no events, so excluded from skew)
                {"type": "session", "ts": ts(2), "session_id": "sc1", "agent": "codex", "workspace": "w"},
                {"type": "load", "ts": ts(2), "session_id": "s1", "agent": "claude", "skill": "shared-skill", "source": "agent-read"},
                {"type": "load", "ts": ts(2), "session_id": "s2", "agent": "claude", "skill": "shared-skill", "source": "agent-read"},
                {"type": "load", "ts": ts(2), "session_id": "s3", "agent": "claude", "skill": "shared-skill", "source": "agent-read"},
                {"type": "load", "ts": ts(2), "session_id": "s4", "agent": "claude", "skill": "shared-skill", "source": "agent-read"},
                {"type": "load", "ts": ts(2), "session_id": "s5", "agent": "claude", "skill": "shared-skill", "source": "skill-tool"},
                # manual-skill: 5 slash loads, 0 auto loads -> auto_rate 0.0 -> manual-heavy
                *[
                    {"type": "load", "ts": ts(1), "session_id": f"ms{i}", "agent": "claude", "skill": "manual-skill", "source": "user-slash"}
                    for i in range(5)
                ],
            ]

            summary = report.summarize(events, copies, NOW, 30)
            by_name = rows_by_name(summary)

            shared = by_name["shared-skill"]
            self.assertEqual(shared.copy_drift, "diverged")
            self.assertEqual(shared.auto_rate, 1.0)
            self.assertFalse(shared.manual_heavy)
            self.assertTrue(shared.agent_skew)
            self.assertEqual(shared.skewed_agents, ["codex"])

            manual = by_name["manual-skill"]
            self.assertEqual(manual.auto_rate, 0.0)
            self.assertTrue(manual.manual_heavy)

            md = report.render(summary, 30, 20)
            self.assertIn("# All agents skill load report", md)
            self.assertIn("- shared-skill (2 copies: personal, project) — diverged", md)
            self.assertIn("## Trigger & parity signals", md)
            self.assertIn("- manual-skill: manual-heavy (0% auto, 0/5 loads)", md)
            self.assertIn("- shared-skill: agent-skew (0 loads on codex)", md)
            self.assertIn("- shared-skill: diverged copies (2 copies: personal, project)", md)

            csv_out = root / "signals.csv"
            report.write_csv(summary, csv_out, False)
            with open(csv_out, newline="", encoding="utf-8") as fh:
                reader = csv.DictReader(fh)
                self.assertEqual(
                    reader.fieldnames[-4:],
                    ["last_eval", "usefulness_score", "usefulness_tier", "eval_nudge"],
                )
                for col in ("auto_rate", "manual_heavy", "copy_drift", "agent_skew"):
                    self.assertIn(col, reader.fieldnames)
                csv_rows = {row["skill"]: row for row in reader}
            self.assertEqual(csv_rows["manual-skill"]["auto_rate"], "0.0")
            self.assertEqual(csv_rows["manual-skill"]["manual_heavy"], "true")
            self.assertEqual(csv_rows["shared-skill"]["copy_drift"], "diverged")
            self.assertEqual(csv_rows["shared-skill"]["agent_skew"], "codex")


if __name__ == "__main__":
    unittest.main()

