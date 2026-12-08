import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import skill_usage
from tracker import cleanup, evals, report, store
from tracker.inventory import SkillCopy


def _make_skill_dir(base: Path, name: str, body: str = "---\nname: x\n---\n") -> Path:
    d = base / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(body, encoding="utf-8")
    (d / "scripts").mkdir(exist_ok=True)
    (d / "scripts" / "helper.py").write_text("print('ok')\n", encoding="utf-8")
    return d


class CleanupUnitTests(unittest.TestCase):
    def test_cleanup_reasons_exclude_missing_and_stale_tier_d(self):
        # Missing eval / Tier D loaded skill should NOT be a cleanup candidate
        missing_row = report.Row(
            name="loaded-no-eval",
            copies=[SkillCopy("loaded-no-eval", "/tmp/a/SKILL.md", "personal")],
            counts={"agent-read": 3, "user-slash": 0, "skill-tool": 0},
            usefulness_score=evals.UsefulnessScore(
                score=6.0,
                tier="D",
                rigor=0.0,
                efficacy=0.0,
                usage=6.0,
                eval_status="missing",
                has_evals=False,
                stale=False,
                nudge=evals.NUDGE_MISSING,
            ),
        )
        self.assertEqual(cleanup.cleanup_reasons(missing_row, enough=True), [])
        self.assertFalse(cleanup.is_cleanup_candidate(missing_row, enough=True))

        # Stale low-benefit eval should NOT trigger low-benefit
        stale_row = report.Row(
            name="stale-low",
            copies=[SkillCopy("stale-low", "/tmp/b/SKILL.md", "personal")],
            counts={"agent-read": 1, "user-slash": 0, "skill-tool": 0},
            eval_summary={"with_skill_rate": 0.2, "baseline_rate": 0.5, "benefit_delta": -0.3},
            usefulness_score=evals.UsefulnessScore(
                score=2.0,
                tier="D",
                rigor=0.0,
                efficacy=0.0,
                usage=2.0,
                eval_status="stale",
                has_evals=True,
                stale=True,
                nudge=evals.NUDGE_STALE,
            ),
        )
        self.assertEqual(cleanup.cleanup_reasons(stale_row, enough=True), [])

        # Fresh evaluated low-benefit + low-followthrough IS flagged
        fresh_low_row = report.Row(
            name="fresh-low",
            copies=[SkillCopy("fresh-low", "/tmp/c/SKILL.md", "personal")],
            counts={"agent-read": 2, "user-slash": 0, "skill-tool": 0},
            eval_summary={"with_skill_rate": 0.4, "baseline_rate": 0.5, "benefit_delta": -0.1},
            usefulness_score=evals.UsefulnessScore(
                score=42.0,
                tier="C",
                rigor=30.0,
                efficacy=8.0,
                usage=4.0,
                eval_status="evaluated",
                has_evals=True,
                stale=False,
                nudge="",
            ),
        )
        self.assertEqual(
            cleanup.cleanup_reasons(fresh_low_row, enough=False, low_followthrough=True),
            ["low-benefit", "low-followthrough"],
        )
        self.assertTrue(cleanup.is_cleanup_candidate(fresh_low_row, enough=False, low_followthrough=True))

        # Review-candidate requires enough coverage AND removable copy
        idle_personal = report.Row(
            name="idle-p",
            copies=[SkillCopy("idle-p", "/tmp/d/SKILL.md", "personal")],
        )
        self.assertEqual(cleanup.cleanup_reasons(idle_personal, enough=False), [])
        self.assertEqual(cleanup.cleanup_reasons(idle_personal, enough=True), ["review-candidate"])
        self.assertTrue(cleanup.is_cleanup_candidate(idle_personal, enough=True))

        idle_plugin = report.Row(
            name="idle-plug",
            copies=[SkillCopy("idle-plug", "/tmp/e/SKILL.md", "plugin:m/p")],
        )
        self.assertEqual(cleanup.cleanup_reasons(idle_plugin, enough=True), ["review-candidate"])
        self.assertFalse(cleanup.is_cleanup_candidate(idle_plugin, enough=True))

    def test_archive_and_restore_roundtrip_collisions_and_protected_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills_root = root / "home" / ".claude" / "skills"
            archive_dir = root / "archive"
            skill_dir = _make_skill_dir(skills_root, "my-skill")
            copy = SkillCopy("my-skill", str(skill_dir / "SKILL.md"), "personal", ("claude",))

            entry = cleanup.archive_copy(copy, archive_dir=archive_dir, reason="review-candidate")
            self.assertFalse(skill_dir.exists())
            listed = cleanup.list_archives(archive_dir)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0].archive_id, entry.archive_id)
            self.assertIsNotNone(listed[0].digest)

            # Create collision at destination -> refuse without --force
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text("new\n", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                cleanup.restore_archive(entry.archive_id, archive_dir=archive_dir, force=False)

            restored = cleanup.restore_archive(entry.archive_id, archive_dir=archive_dir, force=True)
            self.assertEqual(restored.skill, "my-skill")
            self.assertTrue((skill_dir / "scripts" / "helper.py").is_file())
            self.assertEqual(cleanup.list_archives(archive_dir), [])

            # Protected source raises BlockedSourceError
            plugin_dir = _make_skill_dir(root / "plugins", "plug-skill")
            plug_copy = SkillCopy("plug-skill", str(plugin_dir / "SKILL.md"), "plugin:m/p", ("claude",))
            with self.assertRaises(cleanup.BlockedSourceError):
                cleanup.archive_copy(plug_copy, archive_dir=archive_dir)
            with self.assertRaises(cleanup.BlockedSourceError):
                cleanup.delete_copy(plug_copy)

    def test_symlink_archive_delete_and_restore_preserves_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_dir = _make_skill_dir(root / "shared_store", "linked-skill")
            link_parent = root / "home" / ".claude" / "skills"
            link_parent.mkdir(parents=True)
            link_path = link_parent / "linked-skill"
            try:
                os.symlink(target_dir, link_path)
            except OSError:
                self.skipTest("Symlinks not supported in this environment")

            archive_dir = root / "archive"
            copy = SkillCopy("linked-skill", str(link_path / "SKILL.md"), "personal", ("claude",))

            entry = cleanup.archive_copy(copy, archive_dir=archive_dir, reason="manual")
            self.assertTrue(entry.is_symlink)
            self.assertEqual(entry.symlink_target, str(target_dir))
            self.assertFalse(link_path.is_symlink())
            self.assertTrue((target_dir / "SKILL.md").is_file())

            restored = cleanup.restore_archive("linked-skill", archive_dir=archive_dir)
            self.assertTrue(restored.is_symlink)
            self.assertTrue(link_path.is_symlink())
            self.assertEqual(os.readlink(link_path), str(target_dir))

            # Permanent delete of symlink also preserves target
            cleanup.delete_copy(copy)
            self.assertFalse(link_path.is_symlink())
            self.assertTrue((target_dir / "SKILL.md").is_file())

    def test_ambiguous_restore_raises_when_multiple_archives_share_skill_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive_dir = root / "archive"
            d1 = _make_skill_dir(root / "s1", "dup-skill")
            d2 = _make_skill_dir(root / "s2", "dup-skill")
            c1 = SkillCopy("dup-skill", str(d1 / "SKILL.md"), "personal")
            c2 = SkillCopy("dup-skill", str(d2 / "SKILL.md"), "project")
            t0 = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc)
            e1 = cleanup.archive_copy(c1, archive_dir=archive_dir, now=t0)
            e2 = cleanup.archive_copy(c2, archive_dir=archive_dir, now=t0 + timedelta(seconds=1))
            with self.assertRaises(cleanup.AmbiguousArchiveError):
                cleanup.restore_archive("dup-skill", archive_dir=archive_dir)
            cleanup.restore_archive(e1.archive_id, archive_dir=archive_dir)
            cleanup.restore_archive(e2.archive_id, archive_dir=archive_dir)
            self.assertTrue((d1 / "SKILL.md").is_file())
            self.assertTrue((d2 / "SKILL.md").is_file())


class CleanupCliTests(unittest.TestCase):
    def _setup_env(self, tmp: str):
        root = Path(tmp)
        home = root / "home"
        ws = root / "ws"
        data_dir = root / "data"
        archive_dir = root / "archive"
        p_idle = _make_skill_dir(home / ".claude" / "skills", "idle-skill")
        ws_dup = _make_skill_dir(ws / ".agents" / "skills", "dup-skill")
        p_dup = _make_skill_dir(home / ".claude" / "skills", "dup-skill")
        plug_dir = _make_skill_dir(home / ".claude" / "plugins" / "m" / "skills", "plug-only")
        # Record enough sessions/days so idle-skill is a review-candidate and events stay immutable
        now = datetime.now(timezone.utc)
        store.append_event(
            {"type": "session", "ts": (now - timedelta(days=40)).isoformat(), "session_id": "s0", "workspace": "ws", "agent": "claude"},
            data_dir,
        )
        for i in range(1, 22):
            store.append_event(
                {"type": "session", "ts": (now - timedelta(days=i)).isoformat(), "session_id": f"s{i}", "workspace": "ws", "agent": "claude"},
                data_dir,
            )
        store.append_event(
            {"type": "load", "ts": (now - timedelta(days=1)).isoformat(), "session_id": "s1", "workspace": "ws", "agent": "claude", "skill": "dup-skill", "source": "agent-read"},
            data_dir,
        )
        store.append_eval(
            {"type": "eval", "ts": now.isoformat(), "skill": "dup-skill", "agent": "claude", "with_skill_rate": 0.9},
            data_dir,
        )
        return root, home, ws, data_dir, archive_dir, p_idle, ws_dup, p_dup, plug_dir

    def test_cli_remove_dry_run_confirm_abort_archive_and_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home, ws, data_dir, archive_dir, p_idle, ws_dup, p_dup, plug_dir = self._setup_env(tmp)
            events_before = store.read_events(data_dir)
            evals_before = store.read_evals(data_dir)

            # Dry-run candidates previews idle-skill without touching disk
            out = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), contextlib.redirect_stdout(out):
                rc = skill_usage.main([
                    "remove", "--candidates", "--dry-run", "--no-sync",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc, 0)
            self.assertIn("[ARCHIVE] idle-skill", out.getvalue())
            self.assertIn("review-candidate", out.getvalue())
            self.assertTrue(p_idle.is_dir())

            # Interactive 'n' aborts cleanly
            out = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), patch("builtins.input", return_value="n"), contextlib.redirect_stdout(out):
                rc = skill_usage.main([
                    "remove", "--candidates", "--no-sync",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc, 0)
            self.assertIn("Aborted.", out.getvalue())
            self.assertTrue(p_idle.is_dir())

            # --candidates --yes archives idle-skill, leaves logs intact
            out = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), contextlib.redirect_stdout(out):
                rc = skill_usage.main([
                    "remove", "--candidates", "--yes", "--no-sync",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc, 0)
            self.assertIn("Archived idle-skill ->", out.getvalue())
            self.assertFalse(p_idle.exists())
            self.assertEqual(store.read_events(data_dir), events_before)
            self.assertEqual(store.read_evals(data_dir), evals_before)

            # restore --list & restore by skill name
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_list = skill_usage.main(["restore", "--list", "--archive-dir", str(archive_dir)])
            self.assertEqual(rc_list, 0)
            self.assertIn("idle-skill", out.getvalue())

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_res = skill_usage.main(["restore", "idle-skill", "--archive-dir", str(archive_dir)])
            self.assertEqual(rc_res, 0)
            self.assertTrue((p_idle / "SKILL.md").is_file())

    def test_cli_remove_multi_copy_disambiguation_protected_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, home, ws, data_dir, archive_dir, p_idle, ws_dup, p_dup, plug_dir = self._setup_env(tmp)

            # Protected plugin-only skill fails with clear message
            err = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), contextlib.redirect_stderr(err):
                rc_plug = skill_usage.main([
                    "remove", "plug-only", "--yes",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc_plug, 1)
            self.assertIn("protected source", err.getvalue())
            self.assertTrue(plug_dir.is_dir())

            # Non-interactive multi-copy without --source or --all-copies returns exit code 2
            err = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), contextlib.redirect_stderr(err):
                rc_amb = skill_usage.main([
                    "remove", "dup-skill", "--yes",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc_amb, 2)
            self.assertTrue(p_dup.is_dir())
            self.assertTrue(ws_dup.is_dir())

            # Interactive selection picks only copy #1
            out = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), patch("builtins.input", side_effect=["1", "y"]), contextlib.redirect_stdout(out):
                rc_pick = skill_usage.main([
                    "remove", "dup-skill",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc_pick, 0)
            removed_count = int(not p_dup.exists()) + int(not ws_dup.exists())
            self.assertEqual(removed_count, 1)

            # Restore it back, then test --source project --delete --yes
            skill_usage.main(["restore", "dup-skill", "--archive-dir", str(archive_dir)])
            self.assertTrue(p_dup.is_dir() and ws_dup.is_dir())

            out = io.StringIO()
            with patch("skill_usage.Path.home", return_value=home), contextlib.redirect_stdout(out):
                rc_del = skill_usage.main([
                    "remove", "dup-skill", "--source", "project", "--delete", "--yes",
                    "--workspace", str(ws), "--data-dir", str(data_dir), "--archive-dir", str(archive_dir),
                ])
            self.assertEqual(rc_del, 0)
            self.assertIn("Deleted dup-skill", out.getvalue())
            self.assertFalse(ws_dup.exists())
            self.assertTrue(p_dup.is_dir())
            self.assertEqual(cleanup.list_archives(archive_dir), [])


if __name__ == "__main__":
    unittest.main()
