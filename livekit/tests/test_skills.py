import tempfile
import unittest
from pathlib import Path

from host.skills import build_skill_prompt, load_skills


class SkillLoaderTests(unittest.TestCase):
    def test_loads_valid_skill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_dir = root / "ochtend"
            skill_dir.mkdir()
            (skill_dir / "SKILL.md").write_text(
                '---\nname: ochtend\ndescription: "Gebruik bij: ochtend."\n---\n\nZeg goedemorgen.\n',
                encoding="utf-8",
            )
            skills = load_skills(root)
            self.assertEqual(len(skills), 1)
            self.assertEqual(skills[0].name, "ochtend")
            prompt = build_skill_prompt(root)
            self.assertIn("Zeg goedemorgen.", prompt)
            self.assertIn("Gebruik bij: ochtend.", prompt)

    def test_skips_invalid_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for index, text in enumerate(
                (
                    "no frontmatter",
                    "---\nname: [broken\n---\n\ntext\n",
                    "---\nname: empty\n---\n\n",
                )
            ):
                directory = root / f"bad-{index}"
                directory.mkdir()
                (directory / "SKILL.md").write_text(text, encoding="utf-8")
            self.assertEqual(load_skills(root), [])
            self.assertEqual(build_skill_prompt(root), "")

    def test_prompt_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / "long"
            directory.mkdir()
            (directory / "SKILL.md").write_text(
                "---\nname: long\n---\n\n" + ("x" * 10_000) + "\n",
                encoding="utf-8",
            )
            prompt = build_skill_prompt(root, max_chars=500)
            self.assertLessEqual(len(prompt), 500)
            self.assertIn("afgekapt", prompt)


if __name__ == "__main__":
    unittest.main()
