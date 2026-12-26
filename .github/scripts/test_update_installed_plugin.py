"""The test of the parts of update_installed_plugin.py that need neither app."""

import tempfile
import unittest
from pathlib import Path

from update_installed_plugin import claude_skills, delete_old, wrong_skills


class UpdatedInstall(unittest.TestCase):
	def test_the_skills_are_read_from_claudes_inventory(self) -> None:
		inventory = "bearmancer\n  Source: bearmancer@bearmancer\n\nComponent inventory\n  Skills (2)  a-b, c\n  Agents (1)  d\n"
		self.assertEqual(claude_skills(inventory), {"a-b", "c"})
		self.assertEqual(claude_skills("Component inventory\n  Skills (0)\n  Agents (1)  d\n"), set())

	def test_a_missing_skill_and_one_that_should_be_gone_are_named(self) -> None:
		self.assertEqual(wrong_skills({"a", "b"}, {"a", "b"}), "")
		self.assertEqual(wrong_skills({"a", "gone"}, {"a", "new"}), "does not list new; still lists gone")
		self.assertEqual(wrong_skills(set(), {"a", "b"}), "does not list a, b")

	def test_the_old_folder_is_deleted_only_when_the_update_left_it_and_this_run_made_it(self) -> None:
		with tempfile.TemporaryDirectory() as folder:
			old, new, outside = (Path(folder, name) for name in ("work/old", "work/new", "outside"))
			for path in (old, new, outside):
				path.mkdir(parents=True)
			for kept in (new, outside, old / "../../outside", old.parent):
				with self.subTest(kept), self.assertRaises(SystemExit):
					delete_old(kept, new, old.parent)
				self.assertTrue(kept.is_dir())
			delete_old(old, new, old.parent)
			self.assertEqual([path.name for path in old.parent.iterdir()], ["new"])


if __name__ == "__main__":
	unittest.main()
