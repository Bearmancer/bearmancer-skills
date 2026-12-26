"""The test of check_skill_texts.py: each case is a skill's text and the lines the check must name in it."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CHECK = Path(__file__).with_name("check_skill_texts.py")


def run(files: dict[str, str]) -> subprocess.CompletedProcess[str]:
	with tempfile.TemporaryDirectory() as folder:
		for name, text in files.items():
			path = Path(folder, name)
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text(text, encoding="utf-8")
		return subprocess.run([sys.executable, CHECK, folder], capture_output=True, text=True, encoding="utf-8", check=False)


def lines_named(text: str) -> list[int]:
	"""The lines of a SKILL.md that the check names, with the exit code checked against them."""
	result = run({"skills/a/SKILL.md": text})
	lines = [int(line.split(":")[1]) for line in result.stdout.splitlines() if line.startswith("skills/a/SKILL.md:")]
	assert result.returncode == bool(lines), result.stdout + result.stderr
	return lines


class SkillTexts(unittest.TestCase):
	def test_a_runner_with_a_bare_script_path_fails(self) -> None:
		result = run({"skills/a/SKILL.md": "# A\n\nThen run `uv run scripts/x.py <file>` once.\n"})
		self.assertEqual(result.returncode, 1, result.stderr)
		self.assertEqual(result.stdout, "skills/a/SKILL.md:3: a command names scripts/ without <skill dir>: uv run scripts/x.py <file>\n")

	def test_every_form_of_a_bare_script_command_fails(self) -> None:
		for text, lines in {
			"`uv run --no-project scripts/x.py`": [1],
			'`uv run "scripts/x.py" a`': [1],
			"`uv run ./scripts/x.py`": [1],
			"`uv run scripts\\x.py`": [1],
			"`python.exe -I scripts/x.py`": [1],
			"`bun scripts/x.mjs a`": [1],
			"`& 'scripts/x.ps1' up`": [1],
			"`. scripts/x.ps1`": [1],
			"`Import-Module scripts/x.psm1`": [1],
			"`Start-Process -WindowStyle Hidden uv run scripts/x.py a`": [1],
			"`cd x; uv run scripts/x.py`": [1],
			"`scripts/x.py <file> <folder>`": [1],
			"`<skill>/scripts/x.py <file>`": [1],
			"`uv run <base directory>/scripts/x.py`": [1],
			'`uv run "<skill dir>/scripts/x.py" && uv run scripts/y.py`': [1],
			"Use `scripts/x.py --in a\n[--out b]` for it.": [1],
			"Use `uv run\nscripts/x.py` for it.": [2],
			"| `uv run scripts/x.py` | reads |\n| `uv run scripts/y.py` | writes |": [1, 2],
			"```\nuv run scripts/x.py\n```": [2],
			"1. Do:\n\n   ```powershell\n   cd x\n   scripts/x.ps1\n   ```": [5],
			"```js\nconst a = `b`;\n```\n\n`uv run scripts/x.py`": [5],
			"```x``` and `uv run scripts/x.py`": [1],
			"~~~\n```\nbun scripts/x.mjs\n~~~": [3],
			"```\nx\n```\ntext\n`uv run scripts/x.py`": [5],
			"`npx tsx scripts/x.ts`": [1],
			"`uv run <skill dir>/scripts/x.py`": [1],
			"`uv run --no-project <skill dir>/x.py`": [1],
			'`uv run --with "x" <skill dir>/scripts/x.py`': [1],
			"`& <skill dir>\\scripts\\x.ps1 up`": [1],
			"```\n<skill dir>/scripts/x.py a\n```": [2],
			"```\nbun <skill dir>/scripts/x.mjs a\n```": [2],
		}.items():
			with self.subTest(text):
				self.assertEqual(lines_named(text), lines)

	def test_what_is_no_bare_script_command_passes(self) -> None:
		for text in (
			'`uv run "<skill dir>/scripts/x.py" <file>`',
			"The script is `<skill dir>/scripts/x.py`.",
			"`pwsh -Command \"Import-Module '<skill dir>/x.psm1'; Get-Command\"`",
			'```\nuv run "<skill dir>/scripts/x.py" "<file>"\n```',
			'`& "<skill dir>\\scripts\\x.ps1" up`',
			"`scripts/x.py` reads both, and `TIERS` in `scripts/y.py` holds the tiers.",
			"[x.sh](../scripts/x.sh) finds it (Git Bash on Windows).",
			"Run uv first. The scripts/ folder holds the rest.",
			"`uv run x.py`, as `scripts/x.py` says",
			"`https://example.com/scripts/x.aspx?Id=3 a`",
			'`uv run "<skill dir>/x.py" https://example.com/scripts/a`',
			"`uv run my-scripts/x.py`",
			"A lone ` here.\n\nThen uv run, and `scripts/x.py`.",
		):
			with self.subTest(text):
				self.assertEqual(lines_named(text), [])

	def test_a_path_to_an_install_folder_fails_anywhere_in_a_text(self) -> None:
		for folder in (".agents/skills", ".claude/skills", ".claude/plugins", ".bearmancer-skills", ".config/opencode/skill", ".config/opencode/skills", ".cache/opencode/packages", ".codex/skills"):
			for path in (folder, folder.replace("/", "\\"), folder.replace("/", "\\\\")):
				with self.subTest(path):
					self.assertEqual(lines_named(f"# A\n\nIt is in ~/{path}/a.\n"), [3])
		self.assertEqual(lines_named("Claude keeps `~/.claude.json`, and OpenCode `~/.config/opencode/opencode.jsonc`."), [])

	def test_references_are_read_and_other_notes_are_not(self) -> None:
		bad = "`uv run scripts/x.py`\n"
		result = run({"skills/a/SKILL.md": "", "skills/a/references/b/c.md": bad, "skills/github-create/repos/x.md": bad, "docs/x.md": bad})
		self.assertEqual([line.split(": ")[0] for line in result.stdout.splitlines()], ["skills/a/references/b/c.md:1"])

	def test_a_root_without_skills_fails(self) -> None:
		self.assertNotEqual(run({"README.md": ""}).returncode, 0)


if __name__ == "__main__":
	unittest.main()
