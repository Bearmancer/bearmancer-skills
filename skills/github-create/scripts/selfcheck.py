"""The check bar of the scripts beside it: `uv run selfcheck.py [name part]`.

Each case runs a script as a user would, in a process, home and folder of its own. git is real and works on local
repositories; `gh`, `codegraph`, `act` and `docker` are answered from the case's own list, so nothing reaches GitHub. A
call the case did not list fails, as it would with no network. Set GITHUB_CREATE_SCRIPTS to another copy's `scripts`
folder to run the same cases on it. Needs git and ruamel.yaml. Exit 0 only when every case passes.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json, os, re, runpy, shutil, sqlite3, stat, subprocess, sys, tempfile, time

HERE = Path(__file__).resolve().parent
SCRIPTS = Path(os.environ.get("GITHUB_CREATE_SCRIPTS") or HERE)
CASES = []


# ---- inside the child process: run one script with the outside programs answered from the case's list

FAKED = ("gh", "codegraph", "bun", "act", "docker")


def drive(script, plan_file, argv):
	plan = json.loads(Path(plan_file).read_text(encoding="utf-8"))
	real_run, real_which, real_popen = subprocess.run, shutil.which, subprocess.Popen

	def listed(cmd):
		"""The case's answer to a command, which is then logged, and the command as one line."""
		line = " ".join([Path(str(cmd[0])).stem, *map(str, cmd[1:])])
		rule = next((rule for rule in plan["rules"] if re.search(rule["match"], line)), None)
		if rule:
			with open(plan["log"], "a", encoding="utf-8") as log:
				log.write(line + "\n")
		return rule, line

	class Popen(real_popen):
		"""A program that a script starts itself: its rule's `py` runs in its place, as a process of its own."""

		def __init__(self, cmd, *args, **kw):
			if Path(str(cmd[0])).stem in FAKED:
				rule, line = listed(cmd)
				rule = rule or {"py": f"import sys; print({f'not listed: {line}'!r}); sys.exit(1)"}
				cmd = [sys.executable, "-c", rule.get("py") or f"import sys; print({rule['out']!r}); sys.exit({rule['rc']})", *map(str, cmd[1:])]
			super().__init__(cmd, *args, **kw)

	def run(cmd, **kw):
		name = Path(str(cmd[0])).stem
		rule, line = listed(cmd)
		if rule:
			if "clone" in rule:
				at = cmd.index("--")
				cmd, kw["cwd"] = ["git", "clone", "-q", *cmd[at + 1 :], rule["clone"], cmd[at - 1]], None
			else:
				res = subprocess.CompletedProcess(cmd, rule.get("rc", 0), rule.get("out", ""), rule.get("err", ""))
				if kw.get("check") and res.returncode:
					raise subprocess.CalledProcessError(res.returncode, cmd, res.stdout, res.stderr)
				return res
		elif name not in ("git", "taskkill"):
			return subprocess.CompletedProcess(cmd, 1, "", f"not listed: {line}")
		# Windows reads a child's output in the ANSI code page unless told otherwise; do the same everywhere.
		if kw.get("text") and not kw.get("encoding"):
			kw["encoding"] = "cp1252"
		return real_run(cmd, **kw)

	subprocess.run, subprocess.Popen = run, Popen
	shutil.which = lambda name, *a, **kw: name if name in FAKED else real_which(name, *a, **kw)
	sys.argv = [script, *argv]
	sys.path.insert(0, str(Path(script).parent))
	runpy.run_path(script, run_name="__main__")


# ---- the harness


class Result:
	def __init__(self, proc, calls):
		self.code, self.out, self.err, self.calls = proc.returncode, proc.stdout, proc.stderr, calls
		self.all = proc.stdout + proc.stderr

	def __repr__(self):
		return f"exit {self.code}\n{self.all[-900:]}\ncalls: {self.calls}"


class Box:
	"""One case's folder, home and `gh` answers."""

	def __init__(self, root):
		self.root = root
		self.home, self.cwd, self.tmp = root / "home", root / "cwd", root / "tmp"
		for d in (self.home, self.cwd, self.tmp):
			d.mkdir()
		self.rules = []
		self.config = self.home / ".gitconfig"
		self.config.write_text('[user]\n\tname = t\n\temail = t@example.com\n[init]\n\tdefaultBranch = main\n[core]\n\tautocrlf = false\n[protocol "file"]\n\tallow = always\n[uploadpack]\n\tallowFilter = true\n\tallowAnySHA1InWant = true\n', encoding="utf-8")

	@property
	def env(self):
		drop = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITHUB_CREATE"))}
		return drop | {
			"HOME": str(self.home),
			"USERPROFILE": str(self.home),
			"GIT_CONFIG_GLOBAL": str(self.config),
			"GIT_CONFIG_NOSYSTEM": "1",
			"TMPDIR": str(self.tmp),
			"TEMP": str(self.tmp),
			"TMP": str(self.tmp),
			"PYTHONIOENCODING": "cp1252",
			"GIT_EDITOR": "true",
			"GITHUB_CREATE_STATE_DIR": str(self.root / "state"),
			"GIT_CEILING_DIRECTORIES": str(self.root),
			"PYTHONDONTWRITEBYTECODE": "1",
		}

	def git(self, where, *argv, ok=True):
		res = subprocess.run(["git", "-C", str(where), *argv], capture_output=True, text=True, encoding="utf-8", env=self.env)
		assert res.returncode == 0 or not ok, f"git {argv}: {res.stderr}"
		return res.stdout.strip()

	def commit(self, repo, name, text):
		(repo / name).parent.mkdir(parents=True, exist_ok=True)
		(repo / name).write_text(text, encoding="utf-8")
		self.git(repo, "add", "-A")
		self.git(repo, "commit", "-q", "-m", name)
		return self.git(repo, "rev-parse", "HEAD")

	def repo(self, path, **files):
		path.mkdir(parents=True)
		self.git(path, "init", "-q")
		for name, text in (files or {"README.md": "hello\n"}).items():
			self.commit(path, name, text)
		return path

	def gh(self, match, out="", rc=0, err="", **more):
		"""Answer the first call that matches; earlier answers win."""
		self.rules.append({"match": match, "out": out if isinstance(out, str) else json.dumps(out), "rc": rc, "err": err, **more})

	def run(self, script, *argv, cwd=None):
		plan, log = self.root / "plan.json", self.root / "calls.log"
		log.write_text("", encoding="utf-8")
		plan.write_text(json.dumps({"rules": self.rules, "log": str(log)}), encoding="utf-8")
		cmd = [sys.executable, str(Path(__file__).resolve()), "--drive", str(SCRIPTS / script), str(plan), *map(str, argv)]
		proc = subprocess.run(cmd, cwd=cwd or self.cwd, env=self.env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=100)
		return Result(proc, log.read_text(encoding="utf-8").splitlines())


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def expect(ok, res):
	assert ok, res


# ---- rebase.py


def pull_request(box, head="fix", base="main", conflict=False):
	"""An upstream that has moved on and a fork whose PR branch holds one commit; returns the fork and that commit."""
	up = box.repo(box.root / "up" / "own" / "app.git", **{"a.txt": "one\n"})
	fork = box.root / "up" / "me" / "app.git"
	fork.parent.mkdir()
	box.git(box.root, "clone", "-q", str(up), str(fork))
	if head != "main":
		box.git(fork, "switch", "-q", "-c", head)
	sha = box.commit(fork, "a.txt" if conflict else "pr.txt", "pr work\n")
	box.git(fork, "switch", "-q", "--detach")
	box.commit(up, "a.txt", "upstream moved\n")
	with open(box.config, "a", encoding="utf-8") as f:
		f.write(f'[url "{(box.root / "up").as_uri()}/"]\n\tinsteadOf = https://github.com/\n')
	info = {"headRefName": head, "baseRefName": base, "headRepository": {"nameWithOwner": "me/app"}, "headRepositoryOwner": {"login": "me"}, "headRefOid": sha}
	box.gh(r"^gh pr view", info)
	box.gh(r"^gh repo clone", clone=up.as_uri())
	box.gh(r"^codegraph init")
	return fork, sha


def workspaces(box):
	return [p for p in box.tmp.iterdir() if p.name.startswith("gh-rebase-")]


@case
def rebase_never_overwrites_a_pr_branch_named_like_the_base(box):
	fork, sha = pull_request(box, head="main")
	box.run("rebase.py", "own/app", 7, "--push")
	assert box.git(fork, "rev-parse", "main") == sha, "the fork's branch lost the PR's commit"
	res = box.run("rebase.py", "own/app", 7)
	expect(res.code == 0, res)
	work = workspaces(box)[0] / "repo"
	assert (work / "pr.txt").exists() and (work / "a.txt").read_text() == "upstream moved\n"


@case
def rebase_never_pushes(box):
	fork, sha = pull_request(box)
	res = box.run("rebase.py", "own/app", 7, "--push")
	expect(res.code != 0, res)
	assert box.git(fork, "rev-parse", "fix") == sha


@case
def rebase_keeps_a_clean_result_and_prints_a_lease_on_the_old_commit(box):
	fork, sha = pull_request(box)
	res = box.run("rebase.py", "own/app", 7)
	expect(res.code == 0 and f"--force-with-lease=fix:{sha} fork rebase-7:refs/heads/fix" in res.out, res)
	work = workspaces(box)[0] / "repo"
	box.git(work, "push", "-q", f"--force-with-lease=fix:{sha}", "fork", "rebase-7:refs/heads/fix")
	assert box.git(fork, "rev-parse", "fix") == box.git(work, "rev-parse", "HEAD") != sha


@case
def rebase_conflict_is_no_success(box):
	pull_request(box, conflict=True)
	res = box.run("rebase.py", "own/app", 7)
	expect(res.code == 3 and "[CONFLICT]" in res.out, res)
	assert workspaces(box)


@case
def rebase_push_command_cannot_drop_commits_in_the_middle_of_a_conflict(box):
	fork, _ = pull_request(box, conflict=True)
	box.git(fork, "switch", "-q", "fix")
	sha = box.commit(fork, "later.txt", "second commit\n")
	box.rules[0]["out"] = box.rules[0]["out"].replace(json.loads(box.rules[0]["out"])["headRefOid"], sha)
	box.git(fork, "switch", "-q", "--detach")
	res = box.run("rebase.py", "own/app", 7)
	push = re.search(r"git (push .*)", res.out)
	expect(res.code == 3 and push, res)
	box.git(workspaces(box)[0] / "repo", *push[1].split(), ok=False)
	assert "later.txt" in box.git(fork, "ls-tree", "--name-only", "fix"), "the push dropped a commit"


# ---- purge_branches.py


def fork_with(box, *branches, ahead=0, prs=(), count="0", batch=None, parent=True, more=False):
	"""One fork, me/app of own/app, with these branches besides main. `batch` is the GraphQL compare's answer for the first."""
	fork = {"nameWithOwner": "me/app", "name": "app", "parent": {"name": "app", "owner": {"login": "own"}} if parent else None, "defaultBranchRef": {"name": "main"}}
	box.gh(r"^gh api user", "me")
	box.gh(r"^gh repo list --fork", [fork])
	nodes = [{"headRefName": ref, "state": state, "headRepository": {"nameWithOwner": repo} if repo else None} for ref, state, repo in prs]
	box.gh(r"^gh api graphql .*viewer", {"data": {"viewer": {"pullRequests": {"pageInfo": {"hasNextPage": more, "endCursor": None}, "nodes": nodes}}}})
	box.gh(r"^gh api repos/own/app --jq", "main")
	box.gh(r"^gh api repos/me/app/branches", "\n".join(("main", *branches)))
	if batch is None:
		box.gh(r"^gh api graphql .*compare", rc=1)
	else:
		box.gh(r'^gh api graphql .*owner: "own", name: "app".*heads/main.*compare\(headRef: "me:', {"data": {"repository": {"c0": {"compare": {"status": "AHEAD" if batch else "BEHIND", "aheadBy": batch}}}}})
	box.gh(r"^gh api repos/own/app/compare/main\.\.\.me:", {"status": "ahead" if ahead else "behind", "ahead_by": ahead})
	box.gh(r"^gh api -X GET repos/\S+/pulls -f state=open", count)
	box.gh(r"^gh api -X DELETE")


def deleted(res):
	return [c.rsplit("/heads/", 1)[1] for c in res.calls if "-X DELETE" in c]


@case
def purge_keeps_a_branch_with_commits_of_its_own(box):
	fork_with(box, "squashed", ahead=2, prs=[("squashed", "MERGED", "me/app")])
	res = box.run("purge_branches.py")
	expect(deleted(res) == [] and res.code == 0, res)


@case
def purge_keeps_a_branch_pushed_to_after_the_batch_compare(box):
	fork_with(box, "done", batch=0, ahead=1)
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_a_branch_it_cannot_compare(box):
	fork_with(box, "done")
	box.rules = [r for r in box.rules if "own/app/compare" not in r["match"]]
	res = box.run("purge_branches.py")
	expect(deleted(res) == [] and "could not answer" in res.out, res)


@case
def purge_keeps_everything_when_the_upstream_is_unknown(box):
	fork_with(box, "done", parent=False)
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_default_branches(box):
	fork_with(box, "master", "dev")
	res = box.run("purge_branches.py")
	expect(deleted(res) == [] and res.code == 0, res)


@case
def purge_stops_on_an_incomplete_pr_census(box):
	fork_with(box, "done", more=True)
	res = box.run("purge_branches.py")
	expect(deleted(res) == [] and res.code == 2, res)


@case
def purge_keeps_a_branch_in_the_middle_of_a_bisect(box):
	repo = checked_out(box)
	first = box.git(repo, "rev-parse", "HEAD")
	for n in range(4):
		box.commit(repo, "sub/a.txt", f"{n}\n")
	box.git(repo, "bisect", "start", "HEAD", first)
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_dry_run_deletes_nothing(box):
	fork_with(box, "done")
	res = box.run("purge_branches.py", "--dry-run")
	expect(deleted(res) == [] and "[CANDIDATE] me/app:done" in res.out, res)


@case
def purge_stops_when_git_cannot_read_a_clone(box):
	fork_with(box, "done")
	box.repo(box.cwd / "app")
	box.gh(r"^git .* remote -v", rc=128, err="fatal")
	res = box.run("purge_branches.py")
	expect(deleted(res) == [] and res.code == 2, res)


@case
def purge_keeps_a_branch_someone_else_has_an_open_pr_on(box):
	fork_with(box, "shared", count="1")
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_a_branch_when_the_open_pr_check_fails(box):
	fork_with(box, "shared")
	box.rules = [r for r in box.rules if "/pulls" not in r["match"]]
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_an_open_pr_whose_head_repo_is_unknown(box):
	fork_with(box, "fix", prs=[("fix", "OPEN", None), ("fix", "CLOSED", "me/app")])
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_encodes_the_branch_name(box):
	fork_with(box, "fix/a?b#c")
	res = box.run("purge_branches.py")
	expect(deleted(res) == ["fix%2Fa%3Fb%23c"], res)


def checked_out(box, url="https://github.com/me/app.git", local="wip", tracks="wip"):
	repo = box.repo(box.cwd / "app", **{"sub/a.txt": "one\n"})
	box.git(repo, "remote", "add", "fork", url)
	box.git(repo, "update-ref", f"refs/remotes/fork/{tracks}", "HEAD")
	box.git(repo, "switch", "-q", "--track", "-c", local, f"fork/{tracks}")
	fork_with(box, "wip")
	return repo


@case
def purge_keeps_a_checked_out_branch(box):
	checked_out(box)
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_a_checked_out_branch_seen_from_a_subfolder(box):
	repo = checked_out(box)
	res = box.run("purge_branches.py", cwd=repo / "sub")
	expect(deleted(res) == [], res)


@case
def purge_keeps_a_checked_out_branch_behind_an_ssh_alias(box):
	checked_out(box, url="git@github-personal:me/app.git")
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_a_checked_out_branch_with_another_local_name(box):
	checked_out(box, local="my-wip")
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


@case
def purge_keeps_a_branch_in_the_middle_of_a_rebase(box):
	repo = checked_out(box)
	box.git(repo, "switch", "-q", "main")
	box.commit(repo, "sub/a.txt", "main\n")
	box.git(repo, "switch", "-q", "wip")
	box.commit(repo, "sub/a.txt", "wip\n")
	box.git(repo, "rebase", "main", ok=False)
	assert (repo / ".git" / "rebase-merge").exists()
	res = box.run("purge_branches.py")
	expect(deleted(res) == [], res)


# ---- sweep.py


def census(box, *rollup, detail=True, title="Fix it", state="open"):
	def item(number, state):
		return {"repository": {"nameWithOwner": "own/app"}, "number": number, "title": title, "state": state, "url": f"https://github.com/own/app/pull/{number}"}

	box.gh(r"^gh api user", "me")
	box.gh(r"^gh repo list --fork", "[]")
	box.gh(r"^gh search prs", [item(1, state), item(2, "merged")])
	box.gh(r"^gh search issues", [item(3, "open"), item(4, "closed")])
	if detail:
		box.gh(r"^gh pr view", {"mergeable": "MERGEABLE", "reviewDecision": "", "headRefName": "fix", "statusCheckRollup": list(rollup)})


GREEN = {"name": "build", "status": "COMPLETED", "conclusion": "SUCCESS"}


CANCELLED = GREEN | {"conclusion": "CANCELLED"}


@case
def a_failed_job_is_not_hidden_by_a_passed_one_of_the_same_name(box):
	box.gh(r"^gh pr checks", [{"name": "build", "bucket": "pass", "state": "SUCCESS", "link": ""}])
	res = status(box, GREEN | {"conclusion": "FAILURE"}, GREEN)
	expect("GREEN" not in res.out, res)


# ---- ci_status.py


def status(box, *rollup, title="Fix it"):
	box.gh(r"^gh pr view", {"title": title, "mergeable": "MERGEABLE", "headRefOid": "a" * 40, "commits": [{"oid": "b" * 40}], "statusCheckRollup": list(rollup)})
	return box.run("ci_status.py", "own/app", 1)


@case
def ci_status_green_when_all_passed(box):
	res = status(box, GREEN, {"context": "deploy", "state": "SUCCESS"})
	expect(res.code == 0 and "GREEN" in res.out and "aaaaaaaaaa" in res.out, res)


@case
def ci_status_no_checks_is_not_green(box):
	res = status(box)
	expect("GREEN" not in res.out, res)


# ---- preflight.py and rebase-gate.py

BANNER = "\n\n> *This was generated by AI during triage.*\n"
LEDGER = "| hypothesis | prediction | control run | outcome |\n| --- | --- | --- | --- |\n| user config | gone with defaults | ran with defaults | still red |\n"
LAYOUT = f"## Environment\n\ny\n\nhttps://github.com/own/app/blob/{'a' * 40}/x.py#L1-L2\n"


def comment(box, text):
	(box.root / "c.md").write_text(text + BANNER, encoding="utf-8")
	return box.run("preflight.py", "check-comment", "--body", box.root / "c.md")


@case
def comment_check_passes_a_clean_comment(box):
	res = comment(box, "Reproduced on main \N{RIGHTWARDS ARROW} see the log.")
	expect(res.code == 0, res)


@case
def comment_check_finds_a_token(box):
	res = comment(box, "ran with ghp_" + "a1B2" * 9)
	expect(res.code == 1, res)


@case
def comment_check_finds_a_home_path(box):
	for text in (r"C:\Users\someone\app.log", r"C:\\Users\\someone\\app.log", r"d:\users\someone", "C:/Users/someone", "/home/someone/x", "file:///home/someone", "/Users/someone/x", "/c/Users/someone/x", "/var/home/someone", "PATH=/bin:/Users/someone"):
		res = comment(box, f"log at {text} here")
		expect(res.code == 1, (text, res))


def clone_of(box, defaults=None, answer=None, folder="repo", **files):
	"""A clone of own/app; `defaults` is what own/.github holds, `answer` replaces GitHub's word on whether it exists."""
	d = box.root / "run"
	repo = box.repo(d / folder, **files)
	box.git(repo, "remote", "add", "origin", "https://github.com/own/app.git")
	if defaults:
		box.gh(r"^gh api repos/own/\.github", "own/.github")
		box.gh(r"^gh repo clone own/\.github", clone=box.repo(box.root / "defaults", **defaults).as_uri())
	box.gh(r"^gh api repos/own/\.github", **(answer or {"rc": 1, "err": "gh: Not Found (HTTP 404)"}))
	(d / "issue.md").write_text(LAYOUT, encoding="utf-8")
	(d / "ledger.md").write_text(LEDGER, encoding="utf-8")
	return repo, d / "issue.md"


def check_issue(box, repo, body, policy="none"):
	return box.run("preflight.py", "check", repo, "issue", "--body", body, "--title", "t", "--ai-policy", policy, "--ledger", box.root / "run" / "ledger.md")


@case
def contract_finds_an_inherited_policy(box):
	repo, body = clone_of(box, defaults={"CONTRIBUTING.md": "We do not accept AI-generated issues.\n"})
	res = box.run("preflight.py", "contract", repo, "issue")
	expect("owner's .github repo" in res.out and "AI-generated issues" in res.out, res)
	res = check_issue(box, repo, body)
	expect(res.code == 1 and "AI policy lines exist" in res.out, res)


@case
def check_refuses_when_github_cannot_say(box):
	repo, body = clone_of(box, answer={"rc": 1, "err": "HTTP 502"})
	res = check_issue(box, repo, body)
	expect(res.code == 3, res)


# ---- workspace.py

INDEX = """
import pathlib, sqlite3
home = pathlib.Path('.codegraph')
home.mkdir()
(home / '.gitignore').write_text('*\\n')
db = sqlite3.connect(home / 'codegraph.db')
db.execute('create table seen (what)')
db.execute('insert into seen values (?)', ('built in ' + pathlib.Path.cwd().name,))
db.commit()
"""
SYNC = """
import pathlib, sqlite3
db = sqlite3.connect('.codegraph/codegraph.db')
db.execute('insert into seen values (?)', ('synced in ' + pathlib.Path.cwd().name,))
db.commit()
"""


def indexed(folder):
	"""What was done to a folder's index, in order."""
	db = sqlite3.connect(folder / ".codegraph" / "codegraph.db")
	try:
		return [row[0] for row in db.execute("select what from seen")]
	finally:
		db.close()


def upstream(box, **files):
	"""own/app on GitHub, with rules, code in a folder, a tag and a second branch."""
	up = box.repo(box.root / "up", **({"CONTRIBUTING.md": "Run tox.\n", "docs/adr/one.md": "x\n", "src/app.py": "x = 1\n"} | files))
	box.git(up, "tag", "v1")
	box.git(up, "branch", "next")
	box.commit(up, "src/app.py", "x = 2\n")
	box.gh(r"^gh repo clone own/app", clone=up.as_uri())
	box.gh(r"^codegraph init", py=INDEX)
	box.gh(r"^codegraph sync", py=SYNC)
	return up


def opened(box, index=True, **files):
	up = upstream(box, **files)
	res = box.run("workspace.py", "open", "own/app")
	expect(res.code == 0, res)
	d = next(box.tmp.glob("gh-app-*"))
	if index:
		res = box.run("workspace.py", "index", d)
		expect(res.code == 0 and "index: ok" in res.out, res)
	return up, d


@case
def open_fetches_the_rules_and_no_code(box):
	policies = {"docs/ai/policy.md": "Ask first.\n", ".github/workflows/ci.yml": "on: pull_request\n", "PULL_REQUEST_TEMPLATE/fix.md": "x\n"}
	up, d = opened(box, index=False, **policies)
	repo = d / "repo"
	expect((repo / "CONTRIBUTING.md").exists() and (repo / "docs/adr/one.md").exists() and not (repo / "src").exists(), list(repo.iterdir()))
	assert all((repo / name).exists() for name in policies), [p for p in repo.rglob("*") if ".git/" not in p.as_posix()]
	assert box.git(repo, "rev-parse", "HEAD") == box.git(up, "rev-parse", "main")


@case
def index_brings_every_file_and_the_whole_history(box):
	up, d = opened(box)
	repo = d / "repo"
	assert (repo / "src/app.py").read_text() == "x = 2\n" and box.git(repo, "status", "--porcelain") == ""
	assert box.git(repo, "rev-list", "--count", "HEAD") == box.git(up, "rev-list", "--count", "main")
	assert box.git(repo, "rev-parse", "origin/next") == box.git(up, "rev-parse", "next") == box.git(repo, "rev-parse", "v1")
	assert indexed(repo) == ["built in repo"]


@case
def tree_gives_each_issue_its_own_files_and_index(box):
	up, d = opened(box)
	for name in ("one", "two"):
		res = box.run("workspace.py", "tree", d, name)
		expect(res.code == 0 and f"branch fix/{name}" in res.out and "index: ok" in res.out, res)
	(d / "one/src/app.py").write_text("x = 3\n")
	assert indexed(d / "one") == ["built in repo", "synced in one"] and indexed(d / "repo") == ["built in repo"]
	assert (d / "two/src/app.py").read_text() == (d / "repo/src/app.py").read_text() == "x = 2\n"
	assert box.git(d / "two", "status", "--porcelain") == "" and box.git(d / "two", "rev-parse", "HEAD") == box.git(up, "rev-parse", "main")


def run_directory(box, name="gh-app-1a2b3c4d"):
	"""A run directory whose clone holds nothing of its own, with a subagent's note beside it."""
	up = box.repo(box.root / "up")
	d = box.tmp / name
	(d / "notes").mkdir(parents=True)
	(d / "notes" / "trace.md").write_text("found it\n", encoding="utf-8")
	box.git(d, "clone", "-q", up.as_uri(), "repo")
	return d


def kept(box, d, *words):
	res = box.run("workspace.py", "close", d)
	expect(res.code == 1 and all(word in res.err for word in words), res)
	assert d.exists(), res


@case
def close_removes_a_run_directory_with_nothing_left_in_it(box):
	d = run_directory(box)
	box.git(d / "repo", "worktree", "add", "-q", "-b", "fix/one", str(d / "one"))
	res = box.run("workspace.py", "close", d)
	expect(res.code == 0 and not list(box.tmp.glob("gh-*")), res)


@case
def close_keeps_an_unposted_draft(box):
	d = run_directory(box)
	(d / "issue.md").write_text("never posted\n", encoding="utf-8")
	kept(box, d, "issue.md")


@case
def close_keeps_a_commit_that_was_never_pushed(box):
	d = run_directory(box)
	box.commit(d / "repo", "fix.txt", "work\n")
	kept(box, d, "commit", "fix.txt")


@case
def close_keeps_work_in_a_worktree(box):
	d = run_directory(box)
	box.git(d / "repo", "worktree", "add", "-q", "-b", "fix/one", str(d / "one"))
	(d / "one/new.txt").write_text("not committed\n")
	kept(box, d, "file in", "new.txt")
	box.commit(d / "one", "new.txt", "committed\n")
	kept(box, d, "commit", "new.txt")
	box.git(d / "one", "switch", "-q", "--detach")
	box.git(d / "one", "branch", "-D", "fix/one")
	kept(box, d, "commit on no branch", "new.txt")


@case
def close_keeps_a_stash(box):
	d = run_directory(box)
	(d / "repo/README.md").write_text("changed\n")
	box.git(d / "repo", "stash")
	kept(box, d, "stash")


@case
def close_keeps_what_git_cannot_read(box):
	d = run_directory(box)
	(d / "repo/.git/HEAD").write_text("broken")
	kept(box, d, "failed")


@case
def close_refuses_a_folder_that_is_no_run_directory(box):
	d = run_directory(box, name="Documents")
	for folder in (d, "", "gh-app-1a2b3c4d"):
		res = box.run("workspace.py", "close", folder, cwd=box.tmp)
		expect(res.code == 1 and "refusing" in res.err and d.exists(), res)


# ---- local_ci.py


def with_act(box, *events, workflow, clone_name="repo", rc=0):
	"""A clone with one workflow, and an act that prints these job results."""
	repo = box.repo(box.root / "run" / clone_name, **{".github/workflows/ci.yml": workflow})
	box.gh(r"^act --help", "--container-options-policy")
	box.gh(r"^docker info", "linux\n")
	lines = "\n".join(json.dumps(e) for e in events)
	box.gh(r"^act pull_request", lines, rc=rc)
	return repo


MATRIX = "on: pull_request\njobs:\n  test:\n    strategy:\n      matrix:\n        os: [ubuntu-latest, windows-latest]\n    runs-on: ${{ matrix.os }}\n    steps: [{run: x}]\n  win:\n    runs-on: windows-latest\n    steps: [{run: x}]\n"


@case
def local_ci_gives_the_jobs_no_token_socket_or_host(box):
	repo = with_act(box, workflow=MATRIX)
	res = box.run("local_ci.py", repo)
	call = next(c for c in res.calls if c.startswith("act pull_request"))
	for flag in ("--secret GITHUB_TOKEN= ", "--container-daemon-socket - ", "--container-options-policy restrict ", "--network bridge "):
		expect(flag in call, call)
	box.rules = [r for r in box.rules if "help" not in r["match"]]
	box.gh(r"^act --help", "an older act")
	res = box.run("local_ci.py", repo)
	expect(res.code == 3 and not any(c.startswith("act pull_request") for c in res.calls), res)


# ---- the history of a file in a blobless clone


def blobless(box):
	"""A blobless clone, and its upstream, of a file with 5 versions: 3 under an old name and one from a merged branch."""
	up = box.repo(box.root / "up", **{"old name.txt": "1\n2\n3\n"})
	box.commit(up, "old name.txt", "1\nb\n3\n")
	box.commit(up, "old name.txt", "1\nc\n3\n")
	box.git(up, "mv", "old name.txt", "new.txt")
	box.git(up, "commit", "-q", "-m", "move")
	box.git(up, "switch", "-q", "-c", "side")
	box.commit(up, "new.txt", "1\nc\n3\n4\n")
	box.git(up, "switch", "-q", "main")
	box.commit(up, "new.txt", "0\n1\nc\n3\n")
	box.git(up, "merge", "-q", "--no-edit", "side")
	repo = box.root / "repo"
	box.git(box.root, "clone", "-q", "--filter=blob:none", up.as_uri(), str(repo))
	return repo, up


def verdict(tmp, number, item):
	name, fn = item
	root = tmp / f"{number} {name[:30]}"
	root.mkdir()
	try:
		fn(Box(root))
		return ""
	except Exception as e:  # noqa: BLE001 - a case fails on any error
		return f"{type(e).__name__}: {str(e)[:1500]}"


def main():
	sys.stdout.reconfigure(encoding="utf-8")
	tmp = Path(tempfile.mkdtemp(prefix="github-create-")).resolve()
	shard, shards = map(int, os.environ.get("CHECK_SHARD", "1/1").split("/"))
	chosen = [c for c in CASES if "".join(sys.argv[1:2]) in c[0]][shard - 1 :: shards]
	failed = []
	with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
		for (name, _), why in zip(chosen, pool.map(lambda c: verdict(tmp, *c), enumerate(chosen)), strict=True):
			print(f"FAIL {name}: {why}" if why else f"PASS {name}")
			if why:
				failed.append(name)

	def writable(func, name, _):
		os.chmod(name, stat.S_IWRITE)
		func(name)

	print(json.dumps({"passed": len(chosen) - len(failed), "failed": failed}))
	try:
		shutil.rmtree(tmp, onexc=writable)
	except OSError as e:
		print(f"left behind: {tmp} ({e})")
	raise SystemExit(bool(failed) or not chosen)


if __name__ == "__main__":
	if sys.argv[1:2] == ["--drive"]:
		drive(sys.argv[2], sys.argv[3], sys.argv[4:])
	else:
		main()
