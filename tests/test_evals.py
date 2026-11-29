import csv
import io
import json
import math
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import skill_usage
from tracker import dashboard, evals, report, store, sync
from tracker.inventory import SkillCopy

NOW = datetime(2026, 11, 20, tzinfo=timezone.utc)


def _make_skill(root: Path, name: str, *, description: str = "A helpful skill for testing workflows", link: str | None = None, with_evals: bool = False) -> SkillCopy:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    body = f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n"
    if link:
        body += f"\nSee [ref]({link}).\n"
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(body, encoding="utf-8")
    if with_evals:
        eval_dir = skill_dir / "evals"
        eval_dir.mkdir(exist_ok=True)
        (eval_dir / "evals.json").write_text(
            json.dumps(
                {
                    "skill_name": name,
                    "evals": [
                        {
                            "id": 1,
                            "prompt": "Format greeting",
                            "assertions": [{"type": "contains", "value": "HELLO_FROM_SKILL"}],
                        },
                        {
                            "id": 2,
                            "prompt": "Return JSON",
                            "assertions": [{"type": "json_valid"}],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
    return SkillCopy(name, str(skill_md), "personal", ("copilot", "claude"))


class EvalTests(unittest.TestCase):
    def test_store_eval_roundtrip_and_latest_by_skill(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            store.append_eval({"type": "eval", "ts": "2026-11-01T00:00:00+00:00", "skill": "alpha", "agent": "claude", "with_skill_rate": 0.5, "benefit_delta": 0.1}, data_dir)
            store.append_eval({"type": "eval", "ts": "2026-11-10T00:00:00+00:00", "skill": "Alpha", "agent": "claude", "with_skill_rate": 1.0, "benefit_delta": 0.5}, data_dir)
            store.append_eval({"type": "eval", "ts": "2026-11-12T00:00:00+00:00", "skill": "alpha", "agent": "codex", "with_skill_rate": 0.75, "benefit_delta": 0.25}, data_dir)
            with open(data_dir / "evals-2026-11.jsonl", "a", encoding="utf-8") as fh:
                fh.write("{bad json\n")

            records = store.read_evals(data_dir)
            self.assertEqual(len(records), 3)

            latest_all = store.latest_evals_by_skill(records)
            self.assertEqual(latest_all["alpha"]["with_skill_rate"], 0.75)

            latest_claude = store.latest_evals_by_skill(records, agent="claude")
            self.assertEqual(latest_claude["alpha"]["with_skill_rate"], 1.0)

    def test_lint_skill_checks_frontmatter_and_links(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = _make_skill(root, "good-skill", with_evals=True)
            res_good = evals.lint_skill(good)
            self.assertTrue(res_good.ok)
            self.assertTrue(res_good.has_provider_evals)

            bad = _make_skill(root, "bad-skill", description="short", link="references/missing.md")
            res_bad = evals.lint_skill(bad)
            self.assertFalse(res_bad.ok)
            self.assertTrue(any("short" in issue for issue in res_bad.issues))
            self.assertTrue(any("missing.md" in issue for issue in res_bad.issues))

    def test_discover_eval_file_prefers_user_override_over_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = _make_skill(root / "skills", "my-skill", with_evals=True)
            user_dir = root / "user-evals"
            user_dir.mkdir()
            user_file = user_dir / "my-skill.json"
            user_file.write_text('{"evals": []}', encoding="utf-8")

            found, source = evals.discover_eval_file("my-skill", [copy], evals_dir=user_dir)
            self.assertEqual(found, user_file)
            self.assertEqual(source, "user")

            user_file.unlink()
            found2, source2 = evals.discover_eval_file("my-skill", [copy], evals_dir=user_dir)
            self.assertEqual(source2, "provider")
            self.assertTrue(str(found2).endswith("evals/evals.json"))

    def test_grade_assertions_all_types(self):
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            (workdir / "out.txt").write_text("artifact content", encoding="utf-8")
            assertions = [
                {"type": "contains", "value": "hello"},
                {"type": "not_contains", "value": "error"},
                {"type": "regex", "pattern": r'"id":\s*\d+'},
                {"type": "file_exists", "path": "out.txt"},
                {"type": "file_contains", "path": "out.txt", "value": "artifact"},
                {"type": "json_valid"},
                {"type": "command", "cmd": f"{sys.executable} -c \"import os; assert 'hello' in os.environ['EVAL_OUTPUT']\""},
            ]
            output = '{"msg": "hello", "id": 42}'
            passed, total, _ = evals.grade_assertions(output, workdir, assertions)
            self.assertEqual(passed, 7)
            self.assertEqual(total, 7)

    def test_run_skill_eval_ab_computes_benefit_delta_and_privacy_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = _make_skill(root, "greeter", with_evals=True)

            def mock_runner(prompt: str, workdir: Path, skill_text: str | None) -> str:
                if "JSON" in prompt:
                    return '{"ok": true}'
                if skill_text is not None:
                    return "HELLO_FROM_SKILL"
                return "plain greeting"

            res = evals.run_skill_eval("greeter", [copy], runner=mock_runner, runner_label="mock", now=NOW)
            self.assertEqual(res.cases_total, 2)
            self.assertEqual(res.with_skill_passed, 2)
            self.assertEqual(res.baseline_passed, 1)
            self.assertEqual(res.with_skill_rate, 1.0)
            self.assertEqual(res.baseline_rate, 0.5)
            self.assertEqual(res.benefit_delta, 0.5)

            rec = evals.eval_record_from_run(res)
            self.assertEqual(rec["skill"], "greeter")
            self.assertEqual(rec["benefit_delta"], 0.5)
            self.assertNotIn("prompt", rec)

    def test_run_skill_eval_dry_run_and_judge_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = _make_skill(root, "judge-skill")
            eval_path = root / "custom-eval.json"
            eval_path.write_text(
                json.dumps(
                    {
                        "evals": [
                            {"id": "c1", "prompt": "Explain X", "expectations": ["Mentions X clearly"]},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            dry = evals.run_skill_eval("judge-skill", [copy], eval_file=eval_path, dry_run=True, now=NOW)
            self.assertTrue(dry.dry_run)
            self.assertEqual(dry.cases_total, 1)
            self.assertIsNone(dry.with_skill_rate)

            res = evals.run_skill_eval(
                "judge-skill",
                [copy],
                eval_file=eval_path,
                runner=lambda p, w, s: "X is clear" if s else "vague",
                judge=lambda out, exp, eo: ("clear" in out, "checked"),
                now=NOW,
            )
            self.assertEqual(res.with_skill_rate, 1.0)
            self.assertEqual(res.baseline_rate, 0.0)
            self.assertEqual(res.benefit_delta, 1.0)

    def test_report_and_dashboard_include_eval_scores_and_usefulness(self):
        copies = [
            SkillCopy("core-skill", "/p/core-skill/SKILL.md", "personal"),
            SkillCopy("hidden-gem", "/p/hidden-gem/SKILL.md", "personal"),
            SkillCopy("noisy-skill", "/p/noisy-skill/SKILL.md", "personal"),
        ]
        events = [
            {"type": "session", "ts": (NOW - timedelta(days=2)).isoformat(), "session_id": "s1"},
            {"type": "load", "ts": (NOW - timedelta(days=2)).isoformat(), "session_id": "s1", "skill": "core-skill", "source": "agent-read"},
            {"type": "load", "ts": (NOW - timedelta(days=1)).isoformat(), "session_id": "s2", "skill": "noisy-skill", "source": "agent-read"},
        ]
        eval_records = [
            {"type": "eval", "ts": NOW.isoformat(), "skill": "core-skill", "eval_source": "provider", "with_skill_rate": 0.9, "baseline_rate": 0.4, "benefit_delta": 0.5, "cases_total": 10},
            {"type": "eval", "ts": NOW.isoformat(), "skill": "hidden-gem", "eval_source": "user", "with_skill_rate": 1.0, "baseline_rate": 0.5, "benefit_delta": 0.5, "cases_total": 4},
            {"type": "eval", "ts": NOW.isoformat(), "skill": "noisy-skill", "eval_source": "provider", "with_skill_rate": 0.6, "baseline_rate": 0.6, "benefit_delta": 0.0, "cases_total": 5},
        ]

        summary = report.summarize(events, copies, NOW, 30, evals=eval_records)
        self.assertTrue(summary.has_evals)
        by_name = {r.name: r for r in summary.rows}
        self.assertEqual(report.usefulness_label(by_name["core-skill"], False), "high-value")
        self.assertEqual(report.usefulness_label(by_name["hidden-gem"], False), "under-triggered")
        self.assertEqual(report.usefulness_label(by_name["noisy-skill"], False), "low-benefit")

        md = report.render(summary, 30, 20)
        self.assertIn("| Eval | Benefit |", md)
        self.assertIn("90%", md)
        self.assertIn("+50%", md)
        self.assertIn("under-triggered", md)

        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "out.csv"
            report.write_csv(summary, csv_path, False)
            with open(csv_path, newline="", encoding="utf-8") as fh:
                csv_rows = {row["skill"]: row for row in csv.DictReader(fh)}
            self.assertEqual(csv_rows["core-skill"]["usefulness"], "high-value")
            self.assertEqual(csv_rows["hidden-gem"]["benefit_delta"], "0.5")

        dash_data = dashboard.build_dashboard_data(events, copies, NOW, evals=eval_records)
        self.assertEqual(dash_data["ranges"]["all"]["evalSummary"]["evaluatedSkills"], 3)
        skills_map = {s["name"]: s for s in dash_data["ranges"]["all"]["skills"]}
        self.assertEqual(skills_map["core-skill"]["eval"]["delta"], 0.5)
        self.assertEqual(skills_map["hidden-gem"]["usefulness"], "under-triggered")

        html = dashboard.render_html(dash_data)
        self.assertIn('data-filter="evaluated"', html)
        self.assertIn("Eval score", html)

    def test_cli_eval_record_and_lint_and_runner_cmd(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ws = root / "ws"
            data_dir = root / "data"
            _make_skill(ws / ".github" / "skills", "demo-skill", with_evals=True)

            # 1. Lint-only check
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = skill_usage.main(["eval", "--lint-only", "--skill", "demo-skill", "--workspace", str(ws)])
            self.assertEqual(rc, 0)
            self.assertIn("demo-skill: OK [has evals]", buf.getvalue())

            # 2. Run eval using python as a custom runner-cmd
            runner_script = root / "mock_agent.py"
            runner_script.write_text(
                "import sys\n"
                "prompt = sys.argv[1]\n"
                "if 'JSON' in prompt:\n"
                "    print('{\"ok\": true}')\n"
                "elif '<skill_instructions>' in prompt:\n"
                "    print('HELLO_FROM_SKILL')\n"
                "else:\n"
                "    print('baseline')\n",
                encoding="utf-8",
            )
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = skill_usage.main([
                    "eval",
                    "--skill", "demo-skill",
                    "--workspace", str(ws),
                    "--data-dir", str(data_dir),
                    "--runner-cmd", f"{sys.executable} {runner_script} {{prompt}}",
                ])
            self.assertEqual(rc, 0)
            self.assertIn("2/2 passed (100%, baseline 50%, benefit +50%)", buf.getvalue())

            # 3. Verify eval-record + report integration
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = skill_usage.main([
                    "eval-record",
                    "--skill", "manual-skill",
                    "--score", "0.8",
                    "--baseline", "0.2",
                    "--data-dir", str(data_dir),
                ])
            self.assertEqual(rc, 0)
            records = store.read_evals(data_dir)
            self.assertEqual(len(records), 2)

    def test_store_read_events_excludes_eval_workspaces_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            store.append_event(
                {"type": "session", "ts": NOW.isoformat(), "session_id": "s-real", "workspace": "my-repo"},
                data_dir,
            )
            store.append_event(
                {"type": "load", "ts": NOW.isoformat(), "session_id": "s-real", "skill": "alpha", "source": "agent-read", "workspace": "my-repo"},
                data_dir,
            )
            store.append_event(
                {"type": "session", "ts": NOW.isoformat(), "session_id": "s-eval", "workspace": f"{store.EVAL_WORKSPACE_PREFIX}abc123"},
                data_dir,
            )
            store.append_event(
                {"type": "load", "ts": NOW.isoformat(), "session_id": "s-eval", "skill": "alpha", "source": "agent-read", "workspace": f"{store.EVAL_WORKSPACE_PREFIX}abc123"},
                data_dir,
            )

            self.assertTrue(store.is_eval_event({"workspace": "skill-eval-xyz"}))
            self.assertFalse(store.is_eval_event({"workspace": "my-repo"}))
            self.assertFalse(store.is_eval_event({}))

            default_events = store.read_events(data_dir)
            self.assertEqual(len(default_events), 2)
            self.assertTrue(all(e["workspace"] == "my-repo" for e in default_events))

            all_events = store.read_events(data_dir, exclude_eval=False)
            self.assertEqual(len(all_events), 4)

    def test_sync_deduplicates_eval_workspace_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            data_dir = root / "data"
            proj = home / ".claude" / "projects" / "eval-proj"
            proj.mkdir(parents=True)
            eval_cwd = str(root / f"{store.EVAL_WORKSPACE_PREFIX}dedup1")
            (proj / "sess1.jsonl").write_text(
                json.dumps(
                    {
                        "type": "assistant",
                        "timestamp": NOW.isoformat(),
                        "sessionId": "eval-s1",
                        "cwd": eval_cwd,
                        "message": {"role": "assistant", "content": []},
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            first = sync.sync_events(data_dir=data_dir, home=home, agents=("claude",))
            second = sync.sync_events(data_dir=data_dir, home=home, agents=("claude",))
            self.assertEqual(first["claude"], 1)
            self.assertEqual(second["claude"], 0)
            self.assertEqual(len(store.read_events(data_dir)), 0)
            self.assertEqual(len(store.read_events(data_dir, exclude_eval=False)), 1)

    def test_validate_eval_suite_anti_gaming_and_cases_alias(self):
        # Valid scaffold and {"cases": [...]} alias
        self.assertEqual(evals.validate_eval_suite(evals.scaffold_eval_suite("demo")), [])
        self.assertEqual(
            evals.validate_eval_suite(
                {
                    "cases": [
                        {
                            "id": "k1",
                            "prompt": "Generate summary",
                            "assertions": [{"type": "regex", "value": r"summary:\s+\w+"}],
                        }
                    ]
                }
            ),
            [],
        )

        # Empty suite
        self.assertTrue(evals.validate_eval_suite({"evals": []}))
        self.assertTrue(evals.validate_eval_suite([]))

        # Anti-gaming checks: duplicate id, leading-dash prompt, bad should_trigger,
        # empty/whitespace assertions, empty-matching regex, invalid regex, unknown type
        bad_suite = {
            "evals": [
                {
                    "id": "dup",
                    "prompt": "  --dangerous-flag",
                    "should_trigger": "yes",
                    "assertions": [
                        {"type": "contains", "value": "   "},
                        {"type": "not_contains", "value": ""},
                        {"type": "regex", "pattern": ".*"},
                        {"type": "regex", "pattern": "[unclosed"},
                        {"type": "bogus"},
                    ],
                },
                {
                    "id": "dup",
                    "prompt": "",
                },
                {
                    "id": True,
                    "prompt": "Valid prompt",
                },
            ]
        }
        errs = evals.validate_eval_suite(bad_suite)
        joined = "\n".join(errs)
        self.assertIn("must not start with '-'", joined)
        self.assertIn("'should_trigger' must be a boolean", joined)
        self.assertIn("contains requires non-empty", joined)
        self.assertIn("not_contains requires non-empty", joined)
        self.assertIn("matches empty string", joined)
        self.assertIn("invalid regex", joined)
        self.assertIn("invalid assertion type", joined)
        self.assertIn("duplicate id 'dup'", joined)
        self.assertIn("'prompt' must be a non-empty string", joined)
        self.assertIn("'id' must be a non-empty string or integer", joined)

    def test_lint_skill_populates_eval_issues_without_breaking_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = _make_skill(root, "lint-eval", with_evals=False)
            eval_dir = Path(copy.path).parent / "evals"
            eval_dir.mkdir()
            (eval_dir / "evals.json").write_text(
                json.dumps({"evals": [{"id": "1", "prompt": "-bad", "assertions": [{"type": "regex", "pattern": ".*"}]}]}),
                encoding="utf-8",
            )
            res = evals.lint_skill(copy)
            self.assertTrue(res.ok)
            self.assertTrue(res.has_provider_evals)
            self.assertEqual(len(res.eval_issues), 2)

    def test_init_eval_file_create_refuse_force_and_copy_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy_with = _make_skill(root / "a", "MySkill", with_evals=True)
            copy_without = _make_skill(root / "b", "MySkill", with_evals=False)

            # Prefers copy without existing evals, case-insensitive lookup
            created = evals.init_eval_file("myskill", [copy_with, copy_without])
            self.assertEqual(created, Path(copy_without.path).parent / "evals" / "evals.json")
            self.assertEqual(evals.validate_eval_suite(created), [])
            cases = evals.load_eval_suite(created)
            self.assertEqual(len(cases), 2)
            self.assertEqual([c.should_trigger for c in cases], [True, False])

            # Now both have evals -> refuses overwrite without force
            with self.assertRaises(FileExistsError):
                evals.init_eval_file("myskill", [copy_with, copy_without])

            # Force overwrites first copy
            overwritten = evals.init_eval_file("myskill", [copy_with, copy_without], force=True)
            self.assertEqual(overwritten, Path(copy_with.path).parent / "evals" / "evals.json")
            self.assertEqual(evals.validate_eval_suite(overwritten), [])

            # Unknown skill raises FileNotFoundError when output is None
            with self.assertRaises(FileNotFoundError):
                evals.init_eval_file("does-not-exist", [copy_with])

            # Explicit output works even when skill is not in copies
            custom_out = root / "custom" / "out.json"
            written = evals.init_eval_file("brand-new", [], output=custom_out)
            self.assertEqual(written, custom_out)
            self.assertEqual(evals.validate_eval_suite(custom_out), [])

    def test_usefulness_score_math_tiers_rigor_efficacy_usage_and_caps(self):
        # Tier boundaries
        self.assertEqual(evals.tier_for_score(100.0), "S")
        self.assertEqual(evals.tier_for_score(90.0), "S")
        self.assertEqual(evals.tier_for_score(89.9), "A")
        self.assertEqual(evals.tier_for_score(75.0), "A")
        self.assertEqual(evals.tier_for_score(74.9), "B")
        self.assertEqual(evals.tier_for_score(50.0), "B")
        self.assertEqual(evals.tier_for_score(49.9), "C")
        self.assertEqual(evals.tier_for_score(25.0), "C")
        self.assertEqual(evals.tier_for_score(24.9), "D")
        self.assertEqual(evals.tier_for_score(0.0), "D")

        # 1. No evals -> hard-capped at 20 (Tier D) even with 50 sessions
        no_eval = evals.compute_usefulness_score(None, None, 50)
        self.assertEqual(no_eval.score, 20.0)
        self.assertEqual(no_eval.tier, "D")
        self.assertEqual(no_eval.rigor, 0.0)
        self.assertEqual(no_eval.efficacy, 0.0)
        self.assertEqual(no_eval.usage, 20.0)
        self.assertEqual(no_eval.eval_status, "missing")
        self.assertFalse(no_eval.has_evals)
        self.assertEqual(no_eval.nudge, evals.NUDGE_MISSING)

        # Low follow-through halves usage
        low_ft = evals.compute_usefulness_score(None, None, 10, low_followthrough=True)
        self.assertEqual(low_ft.usage, 10.0)
        self.assertEqual(low_ft.score, 10.0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Suite with cases only -> rigor withheld until run, +10 rigor after matching run
            s_basic = root / "basic.json"
            s_basic.write_text(json.dumps({"evals": [{"id": "1", "prompt": "Say hi"}]}), encoding="utf-8")
            u_basic_unrun = evals.compute_usefulness_score(s_basic, None, 0)
            self.assertEqual(u_basic_unrun.rigor, 0.0)
            self.assertEqual(u_basic_unrun.score, 0.0)
            self.assertEqual(u_basic_unrun.tier, "D")
            self.assertEqual(u_basic_unrun.eval_status, "not-run")
            self.assertTrue(u_basic_unrun.has_evals)
            self.assertEqual(u_basic_unrun.nudge, evals.NUDGE_NOT_RUN)

            u_basic = evals.compute_usefulness_score(
                s_basic,
                {"with_skill_rate": 0.0, "evals_digest": evals.eval_file_digest(s_basic)},
                0,
            )
            self.assertEqual(u_basic.rigor, 10.0)
            self.assertEqual(u_basic.eval_status, "evaluated")

            # Suite with assertions -> rigor withheld until run, +20 rigor after matching run
            s_assert = root / "assert.json"
            s_assert.write_text(
                json.dumps({"evals": [{"id": "1", "prompt": "Say hi", "assertions": [{"type": "contains", "value": "hi"}]}]}),
                encoding="utf-8",
            )
            self.assertEqual(evals.compute_usefulness_score(s_assert, None, 0).rigor, 0.0)
            u_assert = evals.compute_usefulness_score(
                s_assert,
                {"with_skill_rate": 0.0, "evals_digest": evals.eval_file_digest(s_assert)},
                0,
            )
            self.assertEqual(u_assert.rigor, 20.0)

            # Suite with assertions + negative control (+30 rigor)
            s_full = root / "full.json"
            s_full.write_text(json.dumps(evals.scaffold_eval_suite("demo")), encoding="utf-8")
            digest = evals.eval_file_digest(s_full)

            # Full A/B with +0.25 lift and 100% trigger -> 30 + 50 + 20 = 100 (Tier S)
            u_s = evals.compute_usefulness_score(
                s_full,
                {
                    "with_skill_rate": 1.0,
                    "benefit_delta": 0.25,
                    "trigger_total": 2,
                    "trigger_rate": 1.0,
                    "evals_digest": digest,
                },
                10,
            )
            self.assertEqual(u_s.score, 100.0)
            self.assertEqual(u_s.tier, "S")
            self.assertEqual(u_s.eval_status, "evaluated")
            self.assertEqual(u_s.nudge, "")

            # Zero-lift A/B -> efficacy = 30 * 1.0 + 0 = 30.0
            u_zero_lift = evals.compute_usefulness_score(
                s_full,
                {"with_skill_rate": 1.0, "benefit_delta": 0.0, "evals_digest": digest},
                10,
            )
            self.assertEqual(u_zero_lift.efficacy, 30.0)
            self.assertEqual(u_zero_lift.score, 80.0)
            self.assertEqual(u_zero_lift.tier, "A")

            # Trigger penalty: trigger_rate = 0.0 halves efficacy (50 -> 25)
            u_bad_trig = evals.compute_usefulness_score(
                s_full,
                {
                    "with_skill_rate": 1.0,
                    "benefit_delta": 0.25,
                    "trigger_total": 2,
                    "trigger_rate": 0.0,
                    "evals_digest": digest,
                },
                0,
            )
            self.assertEqual(u_bad_trig.efficacy, 25.0)
            self.assertEqual(u_bad_trig.score, 55.0)
            self.assertEqual(u_bad_trig.tier, "B")

            # Single-arm manual eval-record without on-disk suite -> rigor=10, efficacy=50*rate
            u_manual = evals.compute_usefulness_score(None, {"with_skill_rate": 0.8}, 5)
            self.assertEqual(u_manual.rigor, 10.0)
            self.assertEqual(u_manual.efficacy, 40.0)
            self.assertEqual(u_manual.usage, 10.0)
            self.assertEqual(u_manual.score, 60.0)
            self.assertEqual(u_manual.tier, "B")
            self.assertTrue(u_manual.has_evals)

            # to_dict contract check (no paths or SKILL.md)
            d = u_s.to_dict()
            self.assertEqual(
                set(d.keys()),
                {"score", "tier", "rigor", "efficacy", "usage", "evalStatus", "hasEvals", "stale", "nudge", "validationErrors"},
            )
            self.assertNotIn("SKILL.md", json.dumps(d))
            self.assertNotIn(str(root), json.dumps(d))

    def test_usefulness_staleness_invalid_suite_and_corrupt_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            suite_path = root / "evals.json"
            suite_path.write_text(json.dumps(evals.scaffold_eval_suite("demo")), encoding="utf-8")
            old_digest = evals.eval_file_digest(suite_path)

            # Edit evals.json -> stale!
            edited = evals.scaffold_eval_suite("demo")
            edited["evals"][0]["prompt"] = "Updated realistic prompt"
            suite_path.write_text(json.dumps(edited), encoding="utf-8")

            stale = evals.compute_usefulness_score(
                suite_path,
                {"with_skill_rate": 1.0, "benefit_delta": 0.5, "evals_digest": old_digest},
                10,
            )
            self.assertTrue(stale.stale)
            self.assertEqual(stale.eval_status, "stale")
            self.assertEqual(stale.efficacy, 0.0)
            self.assertEqual(stale.rigor, 0.0)
            self.assertEqual(stale.score, 20.0)
            self.assertEqual(stale.tier, "D")
            self.assertEqual(stale.nudge, evals.NUDGE_STALE)

            # Corrupt / out-of-range eval records are ignored
            for bad_rec in (
                {"with_skill_rate": 1.5},
                {"with_skill_rate": -0.1},
                {"with_skill_rate": True},
                {"with_skill_rate": math.nan},
                {"with_skill_rate": math.inf},
                {"with_skill_rate": "1.0"},
            ):
                res = evals.compute_usefulness_score(suite_path, bad_rec, 0)
                self.assertEqual(res.eval_status, "not-run")
                self.assertEqual(res.rigor, 0.0)
                self.assertEqual(res.efficacy, 0.0)

            # Invalid evals.json on disk -> invalid status, rigor=0, efficacy=0, no path leaked
            suite_path.write_text(json.dumps({"evals": [{"id": "1", "prompt": "-bad"}]}), encoding="utf-8")
            inv = evals.compute_usefulness_score(suite_path, {"with_skill_rate": 1.0}, 10)
            self.assertEqual(inv.eval_status, "invalid")
            self.assertFalse(inv.has_evals)
            self.assertEqual(inv.rigor, 0.0)
            self.assertEqual(inv.efficacy, 0.0)
            self.assertEqual(inv.score, 20.0)
            self.assertEqual(inv.nudge, evals.NUDGE_INVALID)
            self.assertTrue(inv.validation_errors)
            self.assertNotIn(str(root), json.dumps(inv.to_dict()))

    def test_run_skill_eval_trigger_accuracy_and_no_session_observed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            copy = _make_skill(root / "skills", "trig-skill", with_evals=False)
            eval_path = evals.init_eval_file("trig-skill", [copy])

            # 1. Passing positive (load + assertion) and negative (session only, no load)
            seen_skill_texts = []
            seen_prefixes = []
            sync_calls = []

            def runner_ok(prompt: str, workdir: Path, skill_text: str | None) -> str:
                seen_skill_texts.append(skill_text)
                seen_prefixes.append(workdir.name.startswith(store.EVAL_WORKSPACE_PREFIX))
                store.append_event(
                    {"type": "session", "ts": NOW.isoformat(), "session_id": workdir.name, "workspace": workdir.name},
                    data_dir,
                )
                if "should trigger" in prompt:
                    store.append_event(
                        {
                            "type": "load",
                            "ts": NOW.isoformat(),
                            "session_id": workdir.name,
                            "skill": "trig-skill",
                            "source": "agent-read",
                            "workspace": workdir.name,
                        },
                        data_dir,
                    )
                    return "result with TODO marker"
                return "unrelated answer"

            res = evals.run_skill_eval(
                "trig-skill",
                [copy],
                runner=runner_ok,
                runner_label="mock",
                now=NOW,
                data_dir=data_dir,
                sync_fn=lambda dirs: sync_calls.append(list(dirs)),
            )
            self.assertEqual(seen_skill_texts, [None, None])
            self.assertEqual(seen_prefixes, [True, True])
            self.assertEqual(len(sync_calls), 1)
            self.assertEqual(len(sync_calls[0]), 2)
            self.assertEqual(res.cases_total, 2)
            self.assertEqual(res.with_skill_passed, 2)
            self.assertEqual(res.with_skill_rate, 1.0)
            self.assertIsNone(res.baseline_passed)
            self.assertIsNone(res.baseline_rate)
            self.assertEqual(res.trigger_total, 2)
            self.assertEqual(res.trigger_passed, 2)
            self.assertEqual(res.trigger_rate, 1.0)
            self.assertEqual(res.evals_digest, evals.eval_file_digest(eval_path))

            rec = evals.eval_record_from_run(res)
            self.assertEqual(rec["evals_digest"], res.evals_digest)
            self.assertEqual(rec["trigger_passed"], 2)
            self.assertEqual(rec["trigger_total"], 2)
            self.assertEqual(rec["trigger_rate"], 1.0)

            # 2. Missing hooks (no events written for workspaces) MUST fail even negative control!
            empty_data = root / "empty-data"
            res_no_hooks = evals.run_skill_eval(
                "trig-skill",
                [copy],
                runner=lambda p, w, s: "TODO",
                runner_label="mock",
                now=NOW,
                data_dir=empty_data,
            )
            self.assertEqual(res_no_hooks.trigger_total, 2)
            self.assertEqual(res_no_hooks.trigger_passed, 0)
            self.assertEqual(res_no_hooks.trigger_rate, 0.0)
            self.assertEqual(res_no_hooks.with_skill_passed, 0)
            for cr in res_no_hooks.case_results:
                self.assertFalse(cr.with_skill.passed)
                self.assertTrue(any("no session observed" in d for d in cr.with_skill.details))

            # 3. Unexpected load on negative control fails trigger
            bad_neg_data = root / "bad-neg-data"

            def runner_overtrigger(prompt: str, workdir: Path, skill_text: str | None) -> str:
                store.append_event(
                    {"type": "session", "ts": NOW.isoformat(), "session_id": workdir.name, "workspace": workdir.name},
                    bad_neg_data,
                )
                store.append_event(
                    {
                        "type": "load",
                        "ts": NOW.isoformat(),
                        "session_id": workdir.name,
                        "skill": "trig-skill",
                        "source": "agent-read",
                        "workspace": workdir.name,
                    },
                    bad_neg_data,
                )
                return "TODO"

            res_over = evals.run_skill_eval(
                "trig-skill",
                [copy],
                runner=runner_overtrigger,
                now=NOW,
                data_dir=bad_neg_data,
            )
            self.assertEqual(res_over.trigger_passed, 1)
            self.assertEqual(res_over.trigger_total, 2)
            self.assertEqual(res_over.trigger_rate, 0.5)

    def test_build_cli_runner_timeout_validation_and_process_group_kill(self):
        with self.assertRaises(ValueError):
            evals.build_cli_runner(runner_cmd=f"{sys.executable} -c pass", timeout=0)
        with self.assertRaises(ValueError):
            evals.build_cli_runner(runner_cmd=f"{sys.executable} -c pass", timeout=-5)

        runner, _ = evals.build_cli_runner(
            runner_cmd=f"{sys.executable} -c \"import time; time.sleep(10)\"",
            timeout=0.2,
        )
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(subprocess.TimeoutExpired):
                runner("hello", Path(tmp), None)

    def test_score_skills_render_usefulness_report_and_write_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy_a = _make_skill(root, "alpha-skill", with_evals=True)
            copy_b = _make_skill(root, "beta-skill", with_evals=False)
            digest_a = evals.eval_file_digest(Path(copy_a.path).parent / "evals" / "evals.json")

            events = [
                {"type": "load", "ts": (NOW - timedelta(days=1)).isoformat(), "session_id": f"s{i}", "skill": "alpha-skill", "source": "agent-read"}
                for i in range(10)
            ] + [
                {"type": "load", "ts": (NOW - timedelta(days=1)).isoformat(), "session_id": f"b{i}", "skill": "beta-skill", "source": "agent-read"}
                for i in range(10)
            ]
            eval_records = [
                {
                    "type": "eval",
                    "ts": NOW.isoformat(),
                    "skill": "alpha-skill",
                    "with_skill_rate": 1.0,
                    "benefit_delta": 0.25,
                    "evals_digest": digest_a,
                }
            ]

            scores = evals.score_skills(
                events,
                [copy_a, copy_b],
                NOW,
                eval_records=eval_records,
                follow_by_skill={"BETA-SKILL": True},
            )
            self.assertEqual(scores["alpha-skill"].score, 90.0)
            self.assertEqual(scores["alpha-skill"].tier, "S")
            self.assertEqual(scores["beta-skill"].score, 10.0)
            self.assertEqual(scores["beta-skill"].tier, "D")
            self.assertEqual(scores["beta-skill"].eval_status, "missing")

            md_all = evals.render_usefulness_report(scores)
            self.assertIn("alpha-skill", md_all)
            self.assertIn("beta-skill", md_all)
            self.assertLess(md_all.index("alpha-skill"), md_all.index("beta-skill"))
            self.assertNotIn(str(root), md_all)
            self.assertNotIn("SKILL.md", md_all)

            md_missing = evals.render_usefulness_report(scores, missing_only=True)
            self.assertNotIn("alpha-skill", md_missing)
            self.assertIn("beta-skill", md_missing)
            self.assertIn(evals.NUDGE_MISSING, md_missing)

            csv_path = root / "usefulness.csv"
            evals.write_usefulness_csv(scores, csv_path)
            with open(csv_path, newline="", encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual([r["skill"] for r in rows], ["alpha-skill", "beta-skill"])
            self.assertEqual(rows[0]["tier"], "S")
            self.assertEqual(rows[1]["eval_status"], "missing")
            self.assertEqual(rows[1]["nudge"], evals.NUDGE_MISSING)


if __name__ == "__main__":
    unittest.main()
