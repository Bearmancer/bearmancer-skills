"""Fail on a skill text that ties the skill to a folder, naming the file and the line.

Usage: uv run .github/scripts/check_skill_texts.py [repository root]

Reads each skill's SKILL.md and the Markdown files under its references folder. Two rules:

- A command that runs or loads a file under scripts/ names it from <skill dir>, in quotes, as the folder's path may
  hold a space and Git Bash drops the backslashes of an unquoted one. Code is a command when an interpreter
  or a loader comes before the script, when it starts with the script and an argument follows, or when the script starts
  a line of a fenced block. A script's path alone, in inline code or in a link, is a mention and passes.
- No text names a folder that an app installs skills or plugins into.
"""

import re
import sys
from collections.abc import Iterator
from pathlib import Path

RUNNERS = r"cmd|npx|tsx|uvx?|python3?|py|bunx?|node|deno|bash|sh|pwsh|powershell|Import-Module|source"
SCRIPT = r"(?<![\w-])scripts[/\\]"
PATH_TO_SCRIPT = rf"""["']?(?:[^\s"'/\\]*[/\\])*{SCRIPT}"""

# What a rule must not look into: a path under <skill dir>, and a web address.
SETTLED = re.compile(r"""(?:<skill dir>[/\\]|https?://)[^\s"'`]*""")
COMMAND = re.compile(rf"(?:^|[\s;|&(])(?:{RUNNERS})(?:\.exe)?\s.*?{SCRIPT}|(?:[;|&(]\s*|(?:^|\s)\.\s+){PATH_TO_SCRIPT}", re.IGNORECASE)
UNQUOTED = re.compile(rf"(?:^|[\s;|&(])(?:(?:{RUNNERS})(?:\.exe)?\s(?:.*?\s)?|&\s*)(?=<skill dir>[/\\])", re.IGNORECASE)
UNQUOTED_START = re.compile(r"\s*(?=<skill dir>[/\\]\S*\s+\S)")
STARTS_WITH_SCRIPT = re.compile(rf"\s*{PATH_TO_SCRIPT}\S+")
INSTALL_FOLDER = re.compile(r"\.agents[/\\]+skills|\.claude[/\\]+(?:skills|plugins)|\.bearmancer-skills|\.(?:config|cache)[/\\]+opencode[/\\]+(?:skills?|packages)|\.codex[/\\]+skills", re.IGNORECASE)

FENCE = re.compile(r"(?:[\s>]|[-*+]\s|\d+[.)]\s)*(`{3,}(?!.*`)|~{3,})")
NEW_BLOCK = re.compile(r"\s*(?:$|[|#>]|[-*+]\s|\d+[.)]\s)")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)", re.DOTALL)


def code(text: str) -> Iterator[tuple[int, str, bool]]:
	"""Each line of a fenced block and each inline code: its line number, its text, and whether it is fenced."""
	fence = ""
	paragraph, start = "", 1

	def inline() -> Iterator[tuple[int, str, bool]]:
		for match in INLINE_CODE.finditer(paragraph):
			yield start + paragraph.count("\n", 0, match.start(2)), match[2], False

	for number, line in enumerate(text.splitlines(), 1):
		mark = FENCE.match(line)
		if fence:
			if mark and mark[1].startswith(fence) and not line[mark.end() :].strip():
				fence = ""
				start = number + 1
			else:
				yield number, line, True
			continue
		if mark or NEW_BLOCK.match(line):
			yield from inline()
			paragraph, start = "", number
		if mark:
			fence = mark[1]
			start = number + 1
		else:
			paragraph += line + "\n"
	yield from inline()


def bare_script(command: str, fenced: bool) -> int | None:
	"""Where a command names a script without <skill dir>."""
	command = SETTLED.sub(lambda match: "_" * len(match[0]), command)
	match = COMMAND.search(command.replace("\n", " "))
	if not match:
		match = STARTS_WITH_SCRIPT.match(command)
		if match and not fenced and not command[match.end() :].strip():
			match = None
	return match and match.end()


def findings(text: str) -> Iterator[tuple[int, str]]:
	for start, command, fenced in code(text):
		if match := UNQUOTED.search(command) or UNQUOTED_START.match(command):
			yield start + command.count("\n", 0, match.end()), f"a command names <skill dir> without quotes: {' '.join(command.split())}"
		end = bare_script(command, fenced)
		if end is not None:
			yield start + command.count("\n", 0, end), f"a command names scripts/ without <skill dir>: {' '.join(command.split())}"
	for number, line in enumerate(text.splitlines(), 1):
		if match := INSTALL_FOLDER.search(line):
			yield number, f"a path to an install folder, {match[0]}"


def main() -> int:
	root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).parents[2])
	texts = sorted([*root.glob("skills/*/SKILL.md"), *root.glob("skills/*/references/**/*.md")])
	if not texts:
		print(f"no skill texts under {root}", file=sys.stderr)
		return 2
	found = [f"{path.relative_to(root).as_posix()}:{line}: {message}" for path in texts for line, message in sorted(findings(path.read_text(encoding="utf-8")))]
	for finding in found:
		print(finding)
	return bool(found)


if __name__ == "__main__":
	sys.exit(main())
