import tempfile
import unittest
from pathlib import Path

from tracker import inventory


def make_skill(root: Path, *parts):
    folder = root.joinpath(*parts)
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: x\n---\n", encoding="utf-8")


def build_tree(tmp):
    home = Path(tmp) / "home"
    ws = Path(tmp) / "ws"
    make_skill(home, ".copilot", "skills", "graphify")
    make_skill(home, ".claude", "skills", "graphify")
    make_skill(home, ".agents", "skills", "grill-me")
    make_skill(ws, ".github", "skills", "local-skill")
    make_skill(home, ".copilot", "installed-plugins", "market", "plug", "skills", "brainstorming")
    make_skill(home, ".vscode", "agent-plugins", "github.com", "owner", "repo", "skills", "engineering", "tdd")
    make_skill(home, ".copilot", "installed-plugins", ".github", "skills", "hidden")
    return home, ws


class InventoryTests(unittest.TestCase):
    def test_scan_tags_each_skill_copy_with_its_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, ws = build_tree(tmp)
            sources = {}
            for copy in inventory.scan(home, [ws]):
                sources.setdefault(copy.name, []).append(copy.source)
            self.assertEqual(sources["graphify"], ["personal", "personal"])
            self.assertEqual(sources["grill-me"], ["personal"])
            self.assertEqual(sources["local-skill"], ["project"])
            self.assertEqual(sources["brainstorming"], ["plugin:market/plug"])
            self.assertEqual(sources["tdd"], ["plugin:github.com/owner"])
            self.assertNotIn("hidden", sources)

    def test_listing_a_workspace_twice_does_not_duplicate_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, ws = build_tree(tmp)
            self.assertEqual(len(inventory.scan(home, [ws, ws])), len(inventory.scan(home, [ws])))

    def test_known_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, ws = build_tree(tmp)
            self.assertEqual(
                inventory.known_names(home, [ws]),
                {"graphify", "grill-me", "local-skill", "brainstorming", "tdd"},
            )

    def test_missing_roots_are_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(inventory.scan(Path(tmp) / "nohome", [Path(tmp) / "nows"]), [])

    def test_antigravity_cli_builtin_skills_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            make_skill(home, ".gemini", "antigravity-cli", "builtin", "skills", "cli-skill")
            copies = inventory.scan(home, [])
            self.assertEqual(len(copies), 1)
            self.assertEqual(copies[0].name, "cli-skill")
            self.assertEqual(copies[0].source, "builtin:antigravity")
            self.assertIn("antigravity", copies[0].agents)

    def test_copy_content_digest_and_drift_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a = root / "a" / "foo"
            b = root / "b" / "foo"
            (a / "scripts").mkdir(parents=True)
            (b / "scripts").mkdir(parents=True)
            (a / "SKILL.md").write_text("---\nname: foo\n---\nHello\n", encoding="utf-8")
            (b / "SKILL.md").write_text("---\nname: foo\n---\r\nHello\r\n", encoding="utf-8")
            (a / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
            (b / "scripts" / "run.py").write_text("print(1)\r\n", encoding="utf-8")
            # Metadata files are ignored in content digest
            (a / "README.md").write_text("Copy A readme", encoding="utf-8")
            (b / "LICENSE").write_text("MIT", encoding="utf-8")

            copy_a = inventory.SkillCopy("foo", str(a / "SKILL.md"), "personal")
            copy_b = inventory.SkillCopy("foo", str(b / "SKILL.md"), "project")
            self.assertIsNotNone(inventory.copy_content_digest(copy_a))
            self.assertEqual(inventory.copy_drift_status([copy_a, copy_b]), "identical")
            self.assertIsNone(inventory.copy_drift_status([copy_a]))

            # Editing support script triggers diverged status
            (b / "scripts" / "run.py").write_text("print(2)\n", encoding="utf-8")
            self.assertEqual(inventory.copy_drift_status([copy_a, copy_b]), "diverged")

            # Editing SKILL.md also triggers diverged status
            (b / "scripts" / "run.py").write_text("print(1)\n", encoding="utf-8")
            (b / "SKILL.md").write_text("---\nname: foo\n---\nChanged\n", encoding="utf-8")
            self.assertEqual(inventory.copy_drift_status([copy_a, copy_b]), "diverged")

            # Missing synthetic paths return None gracefully
            missing = inventory.SkillCopy("foo", str(root / "missing" / "SKILL.md"), "personal")
            self.assertIsNone(inventory.copy_content_digest(missing))
            self.assertIsNone(inventory.copy_drift_status([copy_a, missing]))


if __name__ == "__main__":
    unittest.main()
