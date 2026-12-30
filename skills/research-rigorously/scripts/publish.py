import contextlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import site, workspace
from .fetch import http_fetch
from .locks import LockTimeout, file_lock

# What the site's build.py writes.
HOME_INDEX = ("index.html", "assets/course-index.js")
# What rr writes that the site's formatter shapes. A course's pictures go and come back byte for byte.
SHAPED = (".html", ".css", ".js")
MAIN = "refs/remotes/origin/main"


class PublishError(RuntimeError):
	pass


def default_live_fetch(url):
	r = http_fetch(url, {"User-Agent": "research-rigorously-live-check/1", "Cache-Control": "no-cache"}, 30)
	return r.status, r.body


# One policy for publish and remove: a 5 s poll over a 240 s window, so a page that is live early is
# seen early and a slow deploy still has its minutes.
LIVE_ATTEMPTS = 48
LIVE_DELAY = 5.0


def live_problems(fetch, base, expected, index=None):
	"""`expected`: page -> what may be served for it, each the file's bytes or None for a 404. The home
	index is shared with every other publish, so it is held only to what this one did to it: `index` is
	rel -> (the pages it must list, the pages it must not)."""
	problems = []
	for rel, wanted in expected.items():
		code, body = fetch(f"{base}/{rel}")
		if (code == 404 and None in wanted) or (code == 200 and site.lf(body) in wanted):
			continue
		if wanted == {None}:
			problems.append(f"{rel}: HTTP {code}, want 404")
		else:
			problems.append(f"{rel}: live bytes differ from the published file" if code == 200 else f"{rel}: HTTP {code}")
	for rel, (listed, unlisted) in (index or {}).items():
		code, body = fetch(f"{base}/{rel}")
		if code != 200:
			problems.append(f"{rel}: HTTP {code}")
			continue
		problems += [f"{rel}: does not list {page}" for page in listed if not _quotes(body, page)]
		problems += [f"{rel}: still lists {page}" for page in unlisted if _quotes(body, page)]
	return problems


def live_check_until(fetch, base, expected, sleep=None, index=None, newer=None):
	"""The one retry loop; returns (problems, attempts). `newer` widens what passes to what has been
	committed on top, and is asked every minute and before giving up."""
	sleep = sleep or time.sleep
	for attempt in range(LIVE_ATTEMPTS):
		last = attempt == LIVE_ATTEMPTS - 1
		problems = live_problems(fetch, base, expected, index)
		if problems and newer and (last or attempt % 12 == 0):
			newer()
			problems = live_problems(fetch, base, expected, index)
		if not problems or last:
			return problems, attempt + 1
		sleep(LIVE_DELAY)


def _quotes(data, page):
	return data is not None and f'"{page}"'.encode() in data


def find_dprint():
	return shutil.which("dprint")


def find_gh():
	return shutil.which("gh")


def run_gh(cwd, *args):
	return _run([find_gh(), *args], cwd, f"gh {' '.join(args[:2])}")


def missing(root):
	"""Why the clone at `root` cannot be published to, or empty."""
	if absent := [name for name in ("build.py", "dprint.json") if not (root / name).is_file()]:
		return f"{root} has no {' and no '.join(absent)}: the site's own build makes its home index, and its formatter's config shapes each page"
	if not find_dprint():
		return "dprint is not on PATH: the pages are formatted with it before they are committed, and the site's build.py needs it"
	return ""


def format_page(root, rel, data):
	"""`data` as the clone's dprint config formats a file named like `rel`, so that the site's formatter
	finds nothing to change."""
	# A name, not a path: dprint refuses a path in a folder that is not there yet.
	done = subprocess.run([find_dprint(), "fmt", "--stdin", Path(rel).name], cwd=root, input=data, capture_output=True, check=False)
	if done.returncode:
		raise PublishError(f"dprint could not format {rel}: {done.stderr.decode('utf-8', 'replace').strip()}")
	return site.lf(done.stdout)


def shaped(root, rel, data):
	"""`data` as rr commits it at `rel`; None, a deletion, and what no formatter shapes stay as they are."""
	if data is None or not rel.endswith(SHAPED):
		return data
	return format_page(root, rel, site.lf(data))


def run_python(cwd, *args):
	"""(exit code, what it said) of this interpreter run in `cwd`."""
	done = subprocess.run([sys.executable, "-X", "utf8", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
	return done.returncode, (done.stderr or done.stdout).strip()


def run_build(root):
	"""The site's own generator writes the home index, then proves what the site's CI asks of main."""
	for check in ((), ("--check",)):
		code, said = run_python(root, "build.py", *check)
		if code:
			raise PublishError(f"the site's build.py refused the pages:\n{said}")


@contextlib.contextmanager
def topic_lock(layout):
	"""One publish or removal of a topic at a time: they share its pages and its run's scratch folders."""
	with contextlib.ExitStack() as held:
		try:
			held.enter_context(file_lock(layout.lock, timeout=0))
		except LockTimeout:
			raise ValueError(f"{layout.topic} is already being published or removed by another rr") from None
		yield


def rendered_files(root):
	"""Every file the render phase staged, as site-relative posix paths."""
	root = Path(root)
	return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


def _run(command, cwd, name):
	done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=False)
	if done.returncode:
		raise PublishError(f"{name} failed ({done.returncode}): {(done.stderr or done.stdout).strip()[:300]}")
	return done.stdout.strip()


def run_git(cwd, *args):
	return _run(["git", *args], cwd, f"git {' '.join(args)}")


class GitPublisher:
	"""Changes the site by pull request, from a checkout of its own at origin's main.

	The owner's clone lends its objects and its sign-in. Its branch, index and files are never touched, so
	what a kill leaves is that checkout alone, and the next use starts it afresh.
	"""

	def __init__(self, main_root, state_root=None, lock_timeout=600.0):
		self.main_root = Path(main_root)
		if not (self.main_root / ".git").exists():
			raise PublishError(f"site root {self.main_root} is not a git clone; clone the site repo first")
		if not find_gh():
			raise PublishError("gh is not on PATH: a change reaches the site by a pull request")
		self.lock_timeout = lock_timeout
		self.lock_path = workspace.publish_lock_file(state_root)
		self.checkout = workspace.site_checkout(state_root)

	def _g(self, *args):
		return run_git(self.main_root, *args)

	def _fetch(self):
		self._g("fetch", "-q", "origin", f"+refs/heads/main:{MAIN}")

	def _clear(self):
		if self.checkout.exists():
			with contextlib.suppress(PublishError):
				self._g("worktree", "remove", "--force", str(self.checkout))
			if self.checkout.exists():
				shutil.rmtree(self.checkout)

	@contextlib.contextmanager
	def tree(self):
		"""A fresh checkout of origin's main that can be published from."""
		with file_lock(self.lock_path, timeout=self.lock_timeout):
			self._fetch()
			self._clear()
			try:
				self._g("worktree", "add", "-q", "--force", "--detach", str(self.checkout), MAIN)
				if why := missing(self.checkout):
					raise PublishError(why)
				yield self.checkout
			finally:
				self._clear()

	def propose(self, branch, title, body, writes):
		"""Open a pull request with what `writes(root)` returns (site path -> bytes, None to delete),
		formatted, and the home index rebuilt. Return its address."""
		with self.tree() as root:
			files = {rel: shaped(root, rel, data) for rel, data in writes(root).items() if data is not None or (root / rel).exists()}
			for rel, data in files.items():
				if data is None:
					(root / rel).unlink()
				else:
					workspace._atomic_write(root / rel, data)
			run_build(root)
			run_git(root, "add", "--", *files, *HOME_INDEX)
			if not run_git(root, "diff", "--cached", "--name-only"):
				raise PublishError("the site already holds exactly this: there is nothing to change")
			run_git(root, "commit", "-q", "-m", title, "-m", body)
			# Forced: a kill before the pull request was opened leaves the branch behind.
			run_git(root, "push", "-q", "--force", "origin", f"HEAD:refs/heads/{branch}")
			said = run_gh(root, "pr", "create", "--base", "main", "--head", branch, "--title", title, "--body", body)
			return next(line for line in said.splitlines() if line.startswith("https://"))

	def pull(self, branch):
		"""The branch's pull request (`url`, `state`, `mergeCommit`), or None. A fork's branch of the same name is a stranger's."""
		rows = json.loads(run_gh(self.main_root, "pr", "list", "--head", branch, "--state", "all", "--json", "url,state,mergeCommit,isCrossRepository"))
		return next((row for row in rows if not row["isCrossRepository"]), None)

	def changed(self, sha):
		"""(the files a merge wrote, the files it deleted), the home index aside."""
		names = lambda kind: [rel for rel in self._g("diff", "--name-only", "--no-renames", f"--diff-filter={kind}", f"{sha}^", sha).splitlines() if rel not in HOME_INDEX]
		return names("AM"), names("D")

	def _blobs(self, rev, rels):
		"""What `rev` holds at each of `rels`, None where it holds no file: one program for them all."""
		asked = "".join(f"{rev}:{rel}\n" for rel in rels).encode("utf-8")
		done = subprocess.run(["git", "-C", str(self.main_root), "cat-file", "--batch"], input=asked, capture_output=True, check=False)
		if done.returncode:
			raise PublishError(f"git cat-file failed: {done.stderr.decode('utf-8', 'replace').strip()}")
		found, rest = {}, done.stdout
		for rel in rels:
			head, _, rest = rest.partition(b"\n")
			if head.endswith(b" missing"):
				found[rel] = None
			else:
				size = int(head.split()[-1])
				found[rel], rest = rest[:size], rest[size + 1 :]
		return found

	def undo(self, branch, sha, body):
		"""Propose the pages as they were before the merge `sha`, unless someone has changed them since."""

		def before(root):
			written, deleted = self.changed(sha)
			pages = [*written, *deleted]
			ours, was, now = (self._blobs(rev, pages) for rev in (sha, f"{sha}^", MAIN))
			if any(now[rel] != ours[rel] and shaped(root, rel, now[rel]) != shaped(root, rel, ours[rel]) for rel in pages):
				raise PublishError("a later commit changed the published pages; put them back by hand")
			return was

		return self.propose(branch, f'Revert "{self._g("log", "-1", "--format=%s", sha)}"', body, before)

	def live(self, sha, fetch, base, sleep):
		"""(problems, attempts) of the live test of the merge `sha`: the pages it wrote are served and the
		pages it deleted answer 404, or are as origin has them where someone has committed on top."""
		written, deleted = self.changed(sha)
		rels = [*written, *deleted, *HOME_INDEX]
		ours = self._blobs(sha, rels)
		expected = {rel: {site.lf(ours[rel])} for rel in written} | {rel: {None} for rel in deleted}
		index = {rel: ([p for p in written if _quotes(ours[rel], p)], [p for p in deleted if not _quotes(ours[rel], p)]) for rel in HOME_INDEX if ours[rel] is not None}

		def newer():
			try:
				with file_lock(self.lock_path, timeout=self.lock_timeout):
					self._fetch()
			except PublishError:
				return
			theirs = self._blobs(MAIN, rels)
			for rel, wanted in expected.items():
				wanted.add(None if theirs[rel] is None else site.lf(theirs[rel]))
			for rel, (listed, unlisted) in index.items():
				listed[:] = [p for p in listed if _quotes(theirs[rel], p)]
				unlisted[:] = [p for p in unlisted if not _quotes(theirs[rel], p)]

		return live_check_until(fetch, base, expected, sleep, index, newer)

	def follow(self, branch, fetch, base, sleep, again):
		"""Where the pull request of `branch` stands, with what the owner must know printed: `none`, `open`,
		`closed`, `live`, `broken` (merged, and the site does not serve it) or `undone`; and the merge.
		A broken one gets a pull request that undoes it. `again` is the command that asks next."""
		pull = self.pull(branch)
		if pull is None:
			return "none", None
		if pull["state"] == "OPEN":
			print(f"waiting for the owner to merge {pull['url']}\nThen run: {again}")
			return "open", None
		if pull["state"] == "CLOSED":
			print(f"{pull['url']} was closed without a merge: the site is unchanged.")
			return "closed", None
		undo = self.pull(f"{branch}-undo")
		if undo and undo["state"] == "MERGED":
			print(f"{undo['url']} was merged: the site is as it was before.")
			return "undone", None
		sha = pull["mergeCommit"]["oid"]
		self._fetch()
		problems, attempts = self.live(sha, fetch, base, sleep)
		if not problems:
			if undo and undo["state"] == "OPEN":
				print(f"The site is right now. Close {undo['url']}: merging it would undo this.")
			return "live", sha
		print(f"the live test failed after {attempts} attempt(s):")
		for problem in problems:
			print(f"  {problem}")
		try:
			url = undo["url"] if undo else self.undo(f"{branch}-undo", sha, f"Undoes {pull['url']}, which failed the live test.")
		except (PublishError, OSError) as exc:
			print(f"the change is still live, and no pull request to undo it could be opened: {exc}")
		else:
			print(f"the change is still live. To undo it, the owner merges {url}\nThen run: {again}")
		return "broken", sha
