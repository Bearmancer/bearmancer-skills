"""Install the plugin as it was before the last commit, update it to that commit, and check what the apps then hold.

Usage: uv run .github/scripts/update_installed_plugin.py <folder to make> [repository root]

Claude Code and OpenCode get the README's own names for the plugin. A git setting answers their clones from a bare copy
of the repository, whose main branch moves from the commit's first parent to the commit. For a pull request's merge
commit that parent is the base branch. Both apps keep everything in the folder this makes, and neither signs in.

It then deletes the old plugin folders, and fails unless each app lists every skill of the commit and no other, from a
new folder that holds the commit's files. It prints Claude Code's folder, and sets it as the step output `folder`.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

REPO = "Bearmancer/skills"
CLAUDE_PLUGIN = "bearmancer@bearmancer"
LOAD_SECONDS = 60

Run = Callable[..., str]


def claude_skills(inventory: str) -> set[str]:
	"""The skills in the output of `claude plugin details`."""
	return set(re.findall(r"[^\s,]+", re.search(r"^ *Skills \(\d+\)(.*)$", inventory, re.MULTILINE)[1]))


def wrong_skills(listed: set[str], expected: set[str]) -> str:
	missing, extra = ", ".join(sorted(expected - listed)), ", ".join(sorted(listed - expected))
	return "; ".join([f"does not list {missing}"] * bool(missing) + [f"still lists {extra}"] * bool(extra))


def delete_old(old: Path, new: Path, work: Path) -> None:
	"""Delete the folder an update left behind. The app names it, so it must be one this run made."""
	if old.resolve() == new.resolve():
		sys.exit(f"the update stayed in {old}")
	if work.resolve() not in old.resolve().parents:
		sys.exit(f"not deleted, because it is outside {work}: {old}")
	shutil.rmtree(old)


def runner(work: Path, mirror: Path) -> Run:
	"""Runs a command with every setting and cache of both apps in the work folder, and returns its output."""
	home = work / "home"
	home.mkdir()
	env = os.environ | {
		"HOME": str(home),
		"USERPROFILE": str(home),
		"CLAUDE_CONFIG_DIR": str(work / "claude"),
		**{f"XDG_{kind}_HOME": str(work / "opencode" / kind.lower()) for kind in ("CONFIG", "DATA", "CACHE", "STATE")},
		"GIT_CONFIG_COUNT": "1",
		"GIT_CONFIG_KEY_0": f"url.{mirror.as_uri()}.insteadOf",
		"GIT_CONFIG_VALUE_0": f"https://github.com/{REPO}.git",
	}

	def run(*command: str) -> str:
		# Through a file, because the server that OpenCode leaves running could hold a pipe open.
		with tempfile.TemporaryFile() as file:
			code = subprocess.run(
				command, cwd=home, env=env, stdin=subprocess.DEVNULL, stdout=file, timeout=120, check=False
			).returncode
			file.seek(0)
			output = file.read().decode()
		if code:
			sys.exit(f"{output}\nexit code {code}: {' '.join(command)}")
		return output

	return run


class Claude:
	name = "Claude Code"

	def __init__(self, run: Run) -> None:
		self.run = run

	def install(self) -> None:
		self.run("claude", "plugin", "marketplace", "add", REPO)
		self.run("claude", "plugin", "install", CLAUDE_PLUGIN)

	def update(self) -> None:
		self.run("claude", "plugin", "marketplace", "update", CLAUDE_PLUGIN.split("@")[1])
		self.run("claude", "plugin", "update", CLAUDE_PLUGIN)

	def installed(self) -> tuple[Path, set[str]]:
		[plugin] = json.loads(self.run("claude", "plugin", "list", "--json"))
		return Path(plugin["installPath"]), claude_skills(self.run("claude", "plugin", "details", CLAUDE_PLUGIN))


class OpenCode:
	name = "OpenCode"

	def __init__(self, run: Run) -> None:
		self.run = run

	def install(self) -> None:
		self.run("opencode", "plugin", "add", f"github:{REPO}#main")

	def update(self) -> None:
		self.run("opencode", "plugin", "update")
		self.stop()

	def installed(self) -> tuple[Path, set[str]]:
		"""Starts the server if it is stopped. It answers before it has loaded the plugins, so this asks again."""
		deadline = time.monotonic() + LOAD_SECONDS
		while time.monotonic() < deadline:
			listed = json.loads(self.run("opencode", "api", "GET", "/api/skill"))["data"]
			skills = {skill["id"]: Path(skill["path"]) for skill in listed if not skill["path"].startswith("skill://")}
			if skills:
				[folder] = {path.parents[2] for path in skills.values()}
				return folder, set(skills)
			time.sleep(0.5)
		sys.exit(f"OpenCode lists no skill of the plugin after {LOAD_SECONDS} seconds")

	def stop(self) -> None:
		self.run("opencode", "service", "stop")


def main() -> None:
	work = Path(sys.argv[1]).resolve()
	root = Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).parents[2]).resolve()
	work.mkdir(parents=True)
	mirror = work / "skills.git"
	run = runner(work, mirror)

	def git(*args: str) -> str:
		return run("git", f"--git-dir={mirror}", *args)

	run("git", "clone", "--quiet", "--bare", str(root), str(mirror))
	after, before = git("rev-parse", "HEAD", "HEAD^").split()
	git("symbolic-ref", "HEAD", "refs/heads/main")
	expected = set(git("ls-tree", "-d", "--name-only", f"{after}:skills").split())

	claude, opencode = Claude(run), OpenCode(run)
	updated = [claude, opencode]
	if "package.json" not in git("ls-tree", "--name-only", before).split():
		print(f"OpenCode cannot install {before}, which has no package.json. It installs {after} and updates nothing.")
		updated.remove(opencode)
	try:
		git("update-ref", "refs/heads/main", before)
		old = []
		for app in updated:
			app.install()
			old.append(app.installed()[0])

		git("update-ref", "refs/heads/main", after)
		new = []
		for app in updated:
			app.update()
			new.append(app.installed()[0])
		# Windows keeps a folder that a running program uses.
		opencode.stop()
		for before_update, after_update in zip(old, new, strict=True):
			delete_old(before_update, after_update, work)
		if opencode not in updated:
			opencode.install()

		git("read-tree", after)
		for app in (claude, opencode):
			folder, skills = app.installed()
			wrong = wrong_skills(skills, expected)
			wrong = wrong or git(
				"-c", "core.fileMode=false", f"--work-tree={folder}", "status", "--porcelain", "--", "skills"
			)
			if wrong:
				sys.exit(f"{app.name}, in {folder}:\n{wrong}")
			print(f"{app.name} lists the {len(skills)} skills of {after} from {folder}")
	finally:
		opencode.stop()

	folder = claude.installed()[0].as_posix()
	print(f"folder={folder}")
	if output := os.environ.get("GITHUB_OUTPUT"):
		with Path(output).open("a", encoding="utf-8") as file:
			file.write(f"folder={folder}\n")


if __name__ == "__main__":
	main()
