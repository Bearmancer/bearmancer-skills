"""The skill's single check bar: `rr selfcheck`.

One line per check (PASS name / FAIL name: reason), a final count, exit 0 only when every check passes.
No network, no keys, no real state root and no real site: everything runs in temp dirs with fake pages,
fake programs and a fake MCP server.
"""

import argparse
import atexit
import contextlib
import copy
import functools
import hashlib
import io
import json
import multiprocessing
import os
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import threading
import types
import urllib.request
from concurrent.futures import ProcessPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import briefs, chapter, cli, domains, fetch, gate, live_test, plan, remove, render, replies, ship, site, workspace
from . import hub as hub_script
from . import publish as publishing
from . import run as runs
from .locks import file_lock

CHECKS = []


def check(name):
	def deco(fn):
		CHECKS.append((name, fn))
		return fn

	return deco


def quiet(fn):
	"""Keep what the check's own reads tell on stderr out of the report."""

	@functools.wraps(fn)
	def run():
		with contextlib.redirect_stderr(io.StringIO()):
			fn()

	return run


def raises(exc, fn):
	try:
		fn()
	except exc:
		return True
	return False


@contextlib.contextmanager
def removed(registry, name):
	"""Take one rule out of its dict for the body: the mutation a rule's bad sample must notice."""
	saved = dict(registry)
	del registry[name]
	try:
		yield
	finally:
		registry.clear()
		registry.update(saved)


# ---------------------------------------------------------------- gate: facts and quotes


def quote(url="https://a.test/p", publisher="Alpha", kind="official-data", stance="supports", words="the gate has three terminals", found=True, **extra):
	return {"quote": words, "url": url, "publisher": publisher, "kind": kind, "stance": stance, "found": found, **extra}


def press(n, **extra):
	return quote(**{"url": f"https://p{n}.test/x", "publisher": f"Paper {n}", "kind": "established-outlet", **extra})


def fact(*quotes, fid="f1", statement="A transistor has three terminals.", **extra):
	return {"id": fid, "statement": statement, "quotes": list(quotes), **extra}


GENERAL = gate.Context(mode="learn", rules="general", input="", question="how transistors work")


@check("gate.verdict-comes-from-the-quotes")
def _():
	sup, con = quote(), quote(url="https://b.test/q", publisher="Beta", stance="contradicts")
	for quotes, want in (((sup,), "true"), ((con,), "untrue"), ((sup, con), "disputed"), ((), "not-found"), ((press(1),), "not-found"), ((press(1), press(2)), "true")):
		assert gate.verdict(fact(*quotes), GENERAL) == want, (quotes, want, gate.verdict(fact(*quotes), GENERAL))


# Each constraint of the source rule: the dict it sits in, a fact it alone rejects, and the context.


# ---------------------------------------------------------------- gate: items


def item(text="A gate has three terminals.", facts=("f1",), **extra):
	return gate.Item(text=text, facts=list(facts), **extra)


def judged(it, facts, context, verdict="supported", words="has three terminals", says_who=False):
	return {"verdict": verdict, "words": words, "says_who": says_who, "signature": gate.signature(it, facts, context)}


def view(items, *, facts=None, verdicts=None, context=GENERAL, unexplained=None, plan_words=("transistor", "basics")):
	facts = [fact(quote())] if facts is None else facts
	by_id = {f["id"]: f for f in facts}
	marks = {iid: judged(it, by_id, context, *(("supported",) if it.facts else ("no-fact", ""))) for iid, it in items.items()}
	for iid, change in (verdicts or {}).items():
		if change is None:
			del marks[iid]
		else:
			marks[iid] = {**marks[iid], **change}
	return gate.View(context=context, items=items, facts={f["id"]: f for f in facts}, judged=marks, unexplained=unexplained or {}, plan_words=set(plan_words))


def one(it, **kw):
	return view({"i1": it}, **kw)


# Each item rule: a view that passes every rule, and one that breaks this rule alone.


@check("gate.unjudged-item-fails")
def _():
	assert gate.violations(one(item(), verdicts={"i1": None}))


def whole(items=("i1", "i2", "i3"), *, terms=("gate",)):
	rows = {"i2": item(), "i3": item("A gate is one of the three terminals.", explains="gate")}
	return gate.Whole(mode="learn", items={i: rows[i] for i in items if i in rows}, answer="i2", terms=list(terms), content=["i3"])


CHAPTER_RULES = {
	"answer-kept": (whole(), whole(("i3",))),
	"term-kept": (whole(), whole(terms=("gate", "drain"))),
	"items-kept": (whole(), whole(("i2",), terms=())),
}


PAGE_RULES = {
	"chapters-present": ({"planned": [1, 2], "finished": [1, 2]}, {"planned": [1, 2], "finished": [1]}),
	"quotes-on-page": ({"quotes": [{"url": "https://a.test", "quote": "x", "gone": ""}]}, {"quotes": [{"url": "https://a.test", "quote": "x", "gone": "the quote is gone"}]}),
	"doi-retracted": ({"dois": [{"url": "https://a.test", "doi": "10.1/x", "state": "clear"}]}, {"dois": [{"url": "https://a.test", "doi": "10.1/x", "state": "retracted"}]}),
}


# ---------------------------------------------------------------- chapters and plan

S = {"text": "One.", "facts": ["f1"]}


# ---------------------------------------------------------------- reading


def exa(url, body, title="A page"):
	return [False, f"# {title}\nURL: {url}\nAuthor: someone\n\n{body}"]


def tavily(url, body, title="A page"):
	return [False, f"Detailed Results:\n\nTitle: {title}\nURL: {url}\nContent: undefined\nRaw Content: {body}"]


FILLER = " ".join(["Further plain text about switching and current in small devices."] * 6)


def html(body):
	return f"<html><head><title>page</title></head><body><p>{body}</p><p>{FILLER}</p></body></html>"


class Web:
	"""Fake direct fetches and fake vendors. A page is HTML text, bytes, a status or a response; `seen` holds the path and
	headers of each request to the stand-in Hub, `calls` each vendor call, `plain` what the plain route answers, and `ends`
	whether the Hub ends during such an answer."""

	def __init__(self, root, pages=None, answers=None):
		self.root = Path(root)
		self.pages = pages or {}
		self.fetched = []
		self.seen, self.calls, self.plain, self.ends = [], [], (200, {"answer": "yes"}), None
		self.answer(answers or {})

	def answer(self, answers):
		self.answers = copy.deepcopy(answers)

	def call(self, vendor, tool, arguments):
		"""A vendor's result: the next answer for the page, and the last one from then on."""
		url = arguments["urls"][0]
		self.calls.append((vendor, tool, url, arguments))
		queue = self.answers.get(vendor, {}).get(url) or [[True, f"Error fetching {url}"]]
		failed, text = queue.pop(0) if len(queue) > 1 else queue[0]
		return {"isError": failed, "content": [{"type": "text", "text": block} for block in ([text] if isinstance(text, str) else text)]}

	def get(self, url, max_body=None):
		self.fetched.append(url)
		page = self.pages.get(url, 403)
		if isinstance(page, fetch.HttpResponse):
			return page
		if isinstance(page, int):
			return fetch.HttpResponse(page, final=url)
		kind = "application/pdf" if isinstance(page, bytes) and page.startswith(b"%PDF") else "text/html"
		return fetch.HttpResponse(200, page if isinstance(page, bytes) else page.encode("utf-8"), kind, final=url)

	@contextlib.contextmanager
	def reader(self, store="sources", *, stream=False, down=None, **kw):
		with stand_in_hub(self, stream, down):
			yield self.lone_reader(store, **kw)

	def lone_reader(self, store="sources", **kw):
		"""A reader without a stand-in Hub of its own."""
		return fetch.Reader(self.root / store, **{"http_get": self.get, **kw})


@contextlib.contextmanager
def temp():
	with tempfile.TemporaryDirectory(prefix="rr-selfcheck-", ignore_cleanup_errors=True) as tmp:
		yield Path(tmp)


QUOTE = "the gate has three terminals"

# No check reaches a Hub that runs on this PC: each one that needs a Hub starts a stand-in.
NO_HUB = "http://127.0.0.1:9"


@contextlib.contextmanager
def stand_in_hub(web, stream=False, down=None):
	"""A stand-in for the Hub at its own address while the block runs, with the vendors of `web` behind it. `down` maps a
	vendor to the line that refuses its connection. With `web.ends` set the Hub cuts an answer of the plain route off
	midway: "back" when it answers its next check, "gone" when it does not."""
	down = down or {}

	class Handler(BaseHTTPRequestHandler):
		def log_message(self, *args):
			pass

		def send(self, status, body="", kind="application/json", session=None):
			data = body.encode("utf-8")
			self.send_response(status)
			self.send_header("Content-Type", kind)
			self.send_header("Content-Length", str(len(data)))
			if session:
				self.send_header("Mcp-Session-Id", session)
			self.end_headers()
			self.wfile.write(data)

		def do_GET(self):
			if web.ends == "gone":
				return self.send(500)
			self.send(200, json.dumps({"name": "key-rotator", "version": "1", "calls": 0, "faults": []}))

		def do_POST(self):
			message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
			web.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
			vendor, _, rest = self.path[1:].partition("/")
			if rest.startswith("api/"):
				if web.ends:
					self.send_response(web.plain[0])
					self.send_header("Content-Length", "100")
					self.end_headers()
					return self.wfile.write(b'{"answer": ')
				return self.send(web.plain[0], json.dumps(web.plain[1]))
			if "id" not in message:
				return self.send(202)
			reply = {"jsonrpc": "2.0", "id": message["id"]}
			if message["method"] == "initialize":
				if vendor in down:
					reply["error"] = {"code": -32000, "message": down[vendor]}
				else:
					reply["result"] = {"protocolVersion": "2025-06-18"}
			elif self.headers.get("Mcp-Session-Id") != f"s-{vendor}":
				return self.send(404, "no session")
			else:
				reply["result"] = web.call(vendor, message["params"]["name"], message["params"]["arguments"])
			body, session = json.dumps(reply), f"s-{vendor}" if message["method"] == "initialize" else None
			if stream:
				return self.send(200, f"event: message\ndata: {body}\n\n", "text/event-stream", session)
			self.send(200, body, session=session)

	server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
	threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
	saved, hub_script.ADDRESS = hub_script.ADDRESS, f"http://127.0.0.1:{server.server_address[1]}"
	try:
		yield
	finally:
		hub_script.ADDRESS = saved
		server.shutdown()
		server.server_close()


# The Hub's lines as its contract gives them, and lines whose sentence was reworded: the code decides.
RETRY_LINES = (
	"[Hub may-have-run] exa key work is exhausted; now on home. This call may already have run: repeat it only if that is safe.",
	"[Hub may-have-run] tavily key work is nearly empty; no other key has more. This call may already have run: repeat it only if that is safe.",
	"[Hub in-doubt] apify key work is in doubt: a limit is reached although credit shows. Now on home. Retry once if that is safe.",
	"[Hub in-doubt] zenrows key work is in doubt: no credit shows and a balance read is hidden. No other key has more. Retry once if that is safe.",
	"[Hub may-have-run] Other words.",
	"[Hub in-doubt] Other words.",
)
# The same sentences without a code: a service's own words.


@check("read.own-fetch-first-then-exa-then-tavily")
def _():
	a, b, c = "https://a.test/p", "https://b.test/p", "https://c.test/p"
	with temp() as tmp:
		web = Web(tmp, {a: html(f"Here {QUOTE} in all."), c: html("Nothing of the kind.")}, {"exa": {b: [exa(b, f"Here {QUOTE}.")], c: [exa(c, "Other words.")]}, "tavily": {c: [tavily(c, f"And {QUOTE} indeed.")]}})
		with web.reader() as reader:
			assert reader.read(a, [QUOTE]).locate(QUOTE) == ("direct", "")
			assert web.calls == [], "a page the script reads itself needs no vendor"
			assert reader.read(b, [QUOTE]).locate(QUOTE)[0] == "exa"
			assert reader.read(c, [QUOTE]).locate(QUOTE)[0] == "tavily"
		calls = web.calls
		assert [(v, t, u) for v, t, u, _ in calls] == [("exa", "web_fetch_exa", b), ("exa", "web_fetch_exa", c), ("tavily", "tavily_extract", c)], calls
		assert calls[0][3]["maxCharacters"] == fetch.LONG_TEXT and calls[2][3]["extract_depth"] == "advanced"
		page = fetch.Reader(tmp / "sources").page(b)
		assert page.locate(QUOTE) and page.record["routes"]["direct"] == {"ok": False, "error": "direct fetch: HTTP 403"}


@check("read.a-quote-matches-the-page-never-the-reader's-header")
def _():
	url, title = "https://a.test/p", "Seven Hidden Words Only In The Title"
	with temp() as tmp:
		web = Web(tmp, {}, {"exa": {url: [exa(url, FILLER, title)]}, "tavily": {url: [tavily(url, FILLER, title)]}})
		with web.reader() as reader:
			page = reader.read(url, [title, "someone", url])
		assert page.read and not any(page.locate(q) for q in (title, "someone", "Detailed Results", "Raw Content")), page.texts


@check("hub.a-call-that-may-have-run-or-is-in-doubt-is-made-once-more")
@quiet
def _():
	url = "https://a.test/p"
	for line in RETRY_LINES:
		with temp() as tmp:
			web = Web(tmp, {}, {"exa": {url: [[True, ["Request failed", line]], exa(url, f"So {QUOTE}.")]}})
			with web.reader() as reader:
				assert reader.read(url, [QUOTE]).locate(QUOTE)[0] == "exa", line
			assert len(web.calls) == 2, (line, web.calls)


@check("read.a-402-is-out-of-credit-only-from-the-service")
def _():
	a, b = "https://a.test/p", "https://b.test/p"
	refusals = (
		([True, "web_fetch_exa error (402): You have exceeded your credits limit."], ["exa", "tavily", "tavily"]),
		([True, "web_fetch_exa error (402): X402_PAYMENT_REQUIRED"], ["exa", "tavily", "exa"]),
		([True, "Error fetching URL(s): https://a.test/p: HTTP 402"], ["exa", "tavily", "exa"]),
	)
	for refusal, wanted in refusals:
		with temp() as tmp:
			web = Web(tmp, {a: 402, b: 402}, {"exa": {a: [refusal], b: [exa(b, f"So {QUOTE}.")]}, "tavily": {a: [tavily(a, f"So {QUOTE}.")], b: [tavily(b, f"So {QUOTE}.")]}})
			with web.reader() as reader:
				reader.read(a, [QUOTE])
				reader.read(b, [QUOTE])
			assert [v for v, *_ in web.calls] == wanted, (refusal, web.calls)


# What both vendors returned for a scanned paper with a typed cover note: the note alone, and no error.


class Programs:
	"""Fake yt-dlp and whisper-ctranslate2, recording each call."""

	def __init__(self, info, *, captions="", heard="", fail="", missing=()):
		self.info, self.captions, self.heard, self.fail, self.missing = info, captions, heard, fail, missing
		self.ran = []

	def which(self, name):
		return None if name in self.missing else f"/bin/{name}"

	def run(self, args, **kw):
		self.ran.append((args, kw))
		done = lambda out="", code=0, err="": subprocess.CompletedProcess(args, code, out, err)
		if self.fail:
			return done(code=1, err=self.fail)
		if "whisper" in args[0]:
			assert not any(Path(kw["cwd"]).iterdir()), "whisper reads a folder named like the model as the model"
			out = Path(args[args.index("--output_dir") + 1])
			assert out.name != fetch.MODEL
			(out / "audio.txt").write_text(self.heard, encoding="utf-8")
		elif "--dump-single-json" in args:
			return done(json.dumps(self.info))
		else:
			template = Path(args[args.index("-o") + 1])
			if "--skip-download" in args:
				lang = args[args.index("--sub-langs") + 1]
				(template.parent / f"subs.{lang}.vtt").write_text(self.captions, encoding="utf-8")
			else:
				(template.parent / "audio.webm").write_bytes(b"sound")
		return done()

	def reader(self, web, store="sources"):
		return web.reader(store, run_cmd=self.run, which=self.which)


VIDEO = "https://www.youtube.com/watch?v=abc"


@check("read.refusal-pages-are-not-the-page")
def _():
	for text, why in (("Just a moment... Checking your browser before accessing.", "robot-check page"), ("Subscribe to continue reading.", "paywall"), ("404 Page not found", "soft 404"), (FILLER, None)):
		assert fetch.page_refusal(text) == why, (text, fetch.page_refusal(text))


# ---------------------------------------------------------------- replies and briefs


# ---------------------------------------------------------------- a whole run: a temporary site, fake pages, saved replies

SITE = "https://site.test"


def git(cwd, *args):
	return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()


# The site template the parent built, so that no worker builds its own.
_SHARED = []


def _share(template):
	_SHARED.append(Path(template))


# The site's generator, small. rr runs the clone's build.py and keeps no index code of its own.
BUILD = r"""import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent


def read(path):
	return path.read_bytes().decode("utf-8").replace("\r\n", "\n")


def heading(page):
	found = re.search(r"<h1[^>]*>(.*?)</h1>", read(page), re.S)
	if not found:
		sys.exit(f"no <h1>: {page.relative_to(ROOT).as_posix()}")
	return " ".join(html.unescape(found[1]).split())


def meta(page, name):
	found = re.search(rf'<meta\s+name="{name}"\s+content="([^"]*)"', read(page))
	return html.unescape(found[1]) if found else ""


def entry(page):
	return {"subject": meta(page, "subject") or "Other", "label": heading(page), "href": page.relative_to(ROOT).as_posix()}


found = [{**entry(p), "chapters": [entry(c) for c in sorted(p.parent.glob("lessons/*.html"))]} for p in sorted(ROOT.glob("[!.]*/index.html"))]
found += [entry(p) for p in sorted(ROOT.glob("answers/*.html")) if meta(p, "robots") != "noindex"]
rows = "".join(f'<p>{f["subject"]}: <a href="{f["href"]}">{html.escape(f["label"])}</a></p>\n' for f in found)
outputs = {"index.html": f"<h1>Index</h1>\n<!-- made by build.py -->\n{rows}", "assets/course-index.js": "window.COURSE_INDEX = " + json.dumps(found, indent="\t") + ";\n"}
stale = [rel for rel, text in outputs.items() if not (ROOT / rel).is_file() or read(ROOT / rel) != text]
if "--check" in sys.argv:
	problems = [f"stale: {rel}" for rel in stale]
else:
	problems = []
	for rel in stale:
		(ROOT / rel).parent.mkdir(exist_ok=True)
		(ROOT / rel).write_bytes(outputs[rel].encode("utf-8"))
for page in ROOT.rglob("*.html"):
	top = page.relative_to(ROOT).parts[0]
	if top == "assets" or top.startswith("."):
		continue
	for link in re.findall(r'\s(?:href|src)="([^"#?]+)', read(page)):
		if not re.match(r"[a-z]+:|//", link) and not (page.parent / link).exists() and not link.endswith(".js"):
			problems.append(f"broken link: {page.relative_to(ROOT).as_posix()} -> {link}")
if problems:
	sys.exit("\n".join(problems))
"""

# What the checks replace, for the checks that run them as they are.
REAL_FIND, REAL_FORMAT, REAL_PYTHON = publishing.find_dprint, publishing.format_page, publishing.run_python


def build_here(cwd, script, *args):
	"""The clone's build.py run in this process: an interpreter for each build is most of a second in all."""
	argv, out = sys.argv, io.StringIO()
	sys.argv = [script, *args]
	try:
		with contextlib.redirect_stdout(out):
			runpy.run_path(str(Path(cwd) / script), run_name="__main__")
	except SystemExit as exc:
		return (1 if exc.code else 0), str(exc.code or "")
	finally:
		sys.argv = argv
	return 0, out.getvalue()


def stand_in(data, indent=b"\t"):
	"""The stand-in formatter: every line that opens a tag is indented once. The formatter's bot in
	these checks indents them further, which formatting puts back."""
	return re.sub(rb"(?m)^[ \t]*(?=<)", indent, data)


def ref(repo):
	return (repo / "refs" / "heads" / "main").read_text(encoding="utf-8").strip()


def _clone_of(e, name):
	tree = e.tmp / name
	if not tree.exists():
		git(e.tmp, "clone", "-q", "-c", "core.autocrlf=false", "-c", "user.name=bot", "-c", "user.email=bot@site.test", "-c", "maintenance.auto=false", "-c", "core.hooksPath=no-hooks", "-c", "commit.gpgsign=false", str(e.remote), str(tree))
	else:
		git(tree, "pull", "-q", "origin", "main")
	return tree


def elsewhere(e, message, change):
	"""Someone else's commit on origin: `change(tree)` in another clone, pushed."""
	tree = _clone_of(e, "elsewhere")
	change(tree)
	git(tree, "add", "-A")
	git(tree, "commit", "-q", "-m", message)
	git(tree, "push", "-q", "origin", "main")


def bot(e):
	"""The site's workflow: it reformats what was pushed, the index files aside, and commits on top."""

	def reformat(tree):
		for page in tree.rglob("*.html"):
			if page != tree / "index.html":
				page.write_bytes(stand_in(page.read_bytes(), b"\t\t\t"))

	elsewhere(e, "style: dprint fmt", reformat)


def green(e):
	"""What the site's CI asks of main: the build is not stale, and formatting changes no page."""
	tree = _clone_of(e, "ci")
	code, said = build_here(tree, "build.py", "--check")
	assert code == 0, said
	for page in tree.rglob("*.html"):
		if page != tree / "index.html":
			assert stand_in(page.read_bytes()) == page.read_bytes(), page


@functools.cache
def _site_template():
	"""A bare remote and its clone on main, built once and copied for each run."""
	if _SHARED:
		return _SHARED[0]
	root = Path(tempfile.mkdtemp(prefix="rr-selfcheck-site-"))
	atexit.register(shutil.rmtree, root, onexc=_writable)
	git(root, "init", "-q", "--bare", "-b", "main", "remote.git")
	git(root, "init", "-q", "-b", "main", "site")
	clone = root / "site"
	# Upkeep is one more program after each commit, fetch and push, and starting programs is what takes the time.
	quiet = (("maintenance.auto", "false"), ("gc.auto", "0"), ("receive.autogc", "false"))
	for key, value in (("user.name", "rr"), ("user.email", "rr@site.test"), ("commit.gpgsign", "false"), ("core.autocrlf", "false"), ("core.hooksPath", "no-hooks"), *quiet):
		git(clone, "config", key, value)
	for key, value in quiet:
		git(root / "remote.git", "config", key, value)
	git(clone, "remote", "add", "origin", "../remote.git")
	(clone / "README.md").write_text("a site\n", encoding="utf-8")
	(clone / "build.py").write_text(BUILD, encoding="utf-8")
	(clone / "dprint.json").write_text("{}\n", encoding="utf-8")
	assert build_here(clone, "build.py")[0] == 0
	git(clone, "add", "-A")
	git(clone, "commit", "-q", "-m", "A site")
	git(clone, "push", "-q", "origin", "main")
	return root


def _writable(function, path, _exc):
	"""Git marks its objects read-only, which Windows will not delete."""
	os.chmod(path, stat.S_IWRITE)
	function(path)


def Q(url="https://a.test/parts", words="the gate terminal controls the current", kind="official-data", stance="supports", publisher="Alpha"):
	return {"quote": words, "url": url, "publisher": publisher, "kind": kind, "stance": stance}


def F(fid, statement, *quotes, **extra):
	return {"id": fid, "statement": statement, "quotes": list(quotes), **extra}


def I(text, *facts, **extra):
	return {"text": text, "facts": list(facts), **extra}


def concept(title, answer, heading, *items):
	return {"chapter": {"title": title, "answer": answer, "layout": "concept", "body": {"sections": [{"heading": heading, "items": list(items)}]}}}


def job_of(brief):
	return json.loads(re.search(r"```json\n(.*?)\n```", brief, re.DOTALL)[1])


def agree(job, **verdicts):
	"""A checker that supports every item from its first fitting quote, except those named in `verdicts`."""
	rows = []
	for row in job["items"]:
		quotes = [q for f in row["facts"] for q in job["facts"].get(f, {}).get("quotes", [])]
		stance = "contradicts" if row.get("box") == "errata" else "supports"
		words = next((q["quote"] for q in sorted(quotes, key=lambda q: q["stance"] != stance)), "")
		rows.append({"item": row["id"], "verdict": verdicts.get(row["id"], "supported" if row["facts"] else "no-fact"), "words": words, "says_who": bool(row.get("attributed"))})
	return {"verdicts": rows, **({"wrong_sides": []} if "claims_to_confirm" in job else {})}


PARTS, COUNT, HISTORY = "https://a.test/parts", "https://b.test/count", "https://c.test/history"
GATE_WORDS, DRAIN_WORDS, COUNT_WORDS, LAB_WORDS = "the gate terminal controls the current", "the drain terminal collects the current", "the device has three terminals", "the first device was built at a lab"


def pages():
	return {PARTS: html(f"Here {GATE_WORDS} and {DRAIN_WORDS}."), COUNT: html(f"Note that {COUNT_WORDS}."), HISTORY: html(f"In fact {LAB_WORDS}.")}


def parts_replies():
	"""One chapter with three body items: i4 (gate), i5 (count, from its own page) and i6 (drain)."""
	return {
		(1, "research"): {"facts": [F("f1", "The gate controls the current.", Q()), F("f2", "It has three terminals.", Q(COUNT, COUNT_WORDS, publisher="Beta")), F("f3", "The drain collects the current.", Q(words=DRAIN_WORDS))]},
		(1, "write"): concept("Parts", I("It switches current.", "f1"), "Terminals", I("A gate controls the current.", "f1", explains="gate"), I("It has three terminals.", "f2"), I("The drain collects the current.", "f3")),
	}


def history_replies():
	return {
		(2, "research"): {"facts": [F("f1", "A lab built the first one.", Q(HISTORY, LAB_WORDS, publisher="Gamma"))]},
		(2, "write"): concept("History", I("It was built in a lab.", "f1"), "Origin", I("A lab built the first one.", "f1"), I("The gate was part of it.", "f1")),
	}


def chapter_plan(title, terms=()):
	return {"title": title, "covers": title.lower(), "terms": list(terms)}


def run_plan(mode="learn", *chapters, **extra):
	return {"topic": "transistors", "mode": mode, "title": "Transistors", "rules": "general", "subject": "Electronics", "question": "teach me transistors", "chapters": list(chapters) or [chapter_plan("Parts", ["gate"])], **extra}


def two_chapters(mode="learn"):
	return run_plan(mode, chapter_plan("Parts", ["gate"]), chapter_plan("History")), {**parts_replies(), **history_replies()}


class Sandbox:
	"""A run under a temp state root, against a temp site whose live host serves the remote's main."""

	def __init__(self, tmp, plan=None, replies=None, web=None, programs=None):
		self.tmp = Path(tmp)
		if not (self.tmp / "git").exists():
			shutil.copytree(_site_template(), self.tmp / "git")
		self.remote, self.clone = self.tmp / "git" / "remote.git", self.tmp / "git" / "site"
		self.plan = run_plan() if plan is None else plan
		self.replies = parts_replies() if replies is None else replies
		self.web = Web(self.tmp, pages() if web is None else web)
		self.programs = programs or Programs({})
		self.hub = functools.partial(stand_in_hub, self.web)
		self.topic = self.plan["topic"]
		self.layout = workspace.Layout(self.tmp / "state", self.topic)
		self.out, self.live_status, self._served = "", None, {}

	@property
	def reader(self):
		return {"http_get": self.web.get, "run_cmd": self.programs.run, "which": self.programs.which}

	def live(self, url, sha=None):
		"""The remote's main, or the commit `sha`: one program for each state rather than for each page."""
		if self.live_status:
			return self.live_status, b""
		sha = sha or ref(self.remote)
		if sha not in self._served:
			done = subprocess.run(["git", "-C", str(self.remote), "-c", "core.autocrlf=false", "archive", "--format=tar", sha], capture_output=True, check=True)
			with tarfile.open(fileobj=io.BytesIO(done.stdout)) as tar:
				self._served[sha] = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
		body = self._served[sha].get(url.removeprefix(f"{SITE}/"))
		return (404, b"") if body is None else (200, body)

	def main(self, *argv, live=None):
		out = io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), self.hub():
			code = cli.main(list(argv), reader=self.reader, publisher={"fetch": live or self.live, "sleep": lambda _s: None})
		self.out = out.getvalue()
		return code

	def rr(self, command, *args, **kw):
		topic = () if command in ("start", "remove", "read") else ("--topic", self.topic)
		return self.main(command, "--state-root", str(self.tmp / "state"), *topic, *args, **kw)

	def start(self):
		path = self.tmp / "plan.json"
		path.write_text(json.dumps(self.plan), encoding="utf-8")
		return self.rr("start", "--plan", str(path), "--site-root", str(self.clone), "--site-url", SITE)

	def held(self):
		"""The Need or Stuck of every chapter that is not finished."""
		with self.hub():
			return [o for _e, o in runs.Run(self.layout, **self.reader).evaluate() if not isinstance(o, runs.Chapter)]

	def answer(self, need):
		saved = self.replies.get((need.number, need.step))
		if need.role == "checker" and not isinstance(saved, dict):
			job = job_of(need.brief.read_text(encoding="utf-8"))
			saved = saved(job) if saved else agree(job)
		need.reply.write_text(saved if isinstance(saved, str) else json.dumps(saved), encoding="utf-8")

	def drive(self):
		"""Answer every helper from the saved replies until none is waited for."""
		for _round in range(30):
			needs = [o for o in self.held() if isinstance(o, runs.Need)]
			if not needs:
				return
			for need in needs:
				self.answer(need)
		raise AssertionError(f"the run does not come to rest: {self.held()}")

	def ready(self):
		assert self.start() in (cli.DONE, cli.WAITING), self.out
		self.drive()
		assert self.rr("resume") == cli.DONE, self.out
		return self

	def publish(self, *args, **kw):
		return self.rr("publish", *args, **kw)

	def page(self, rel):
		code, body = self.live(f"{SITE}/{rel}")
		return body.decode("utf-8") if code == 200 else None

	def commits(self):
		return git(self.remote, "log", "--format=%s", "main").splitlines()


@contextlib.contextmanager
def sandbox(*args, **kw):
	with temp() as tmp:
		yield Sandbox(tmp, *args, **kw)


LESSON = "transistors/lessons/01-ch1-parts.html"


@check("run.learn-mode-publishes-a-page-per-chapter")
def _():
	with sandbox(*two_chapters()) as e:
		e.ready()
		assert e.publish() == cli.DONE, e.out
		first, second = e.page(LESSON), e.page("transistors/lessons/02-ch2-history.html")
		assert "<h1>Parts</h1>" in first and "A gate controls the current." in first and GATE_WORDS not in first and f'href="{PARTS}"' in first and 'class="appendix"' in first
		assert "The gate was part of it." in second and f'href="{HISTORY}"' in second and f'href="{PARTS}"' not in second, "a page cites its own chapter's facts"
		index, home = e.page("transistors/index.html"), e.page("index.html")
		assert "<h1>Transistors</h1>" in index and "lessons/01-ch1-parts.html" in index and "lessons/02-ch2-history.html" in index
		true = [int(re.search(r'claims-true"\s+content="(\d+)"', page).group(1)) for page in (index, first, second)]
		assert true[0] == true[1] + true[2] and min(true) > 0, f"the course's page counts every chapter: {true}"
		assert "transistors/index.html" in home and "Electronics" in home and "made by build.py" in home and e.page("assets/lesson.css")
		assert git(e.clone, "status", "--porcelain") == ""
		green(e)


@check("run.answer-mode-joins-chapters-on-one-page")
def _():
	with sandbox(*two_chapters("answer")) as e:
		e.ready()
		assert e.publish() == cli.DONE, e.out
		page = e.page("answers/answer-transistors.html")
		order = [page.find(x) for x in ("<h1>Transistors</h1>", "It switches current.", "<h2>Parts</h2>", "A gate controls the current.", "<h2>History</h2>", "It was built in a lab.", "A lab built the first one.")]
		assert -1 not in order and order == sorted(order), order
		assert "answers/answer-transistors.html" in e.page("index.html")


@check("run.rules-mode-publishes")
def _():
	words = "place the board and then deal the cards"
	saved = {
		(1, "research"): {"facts": [F("f1", "Setup places the board and deals the cards.", Q(words=words, kind="rulebook"))]},
		(1, "write"): {"chapter": {"title": "Setup", "answer": I("Set up, then deal.", "f1"), "layout": "steps", "body": {"steps": [I("Place the board.", "f1"), I("Deal the cards.", "f1")]}}},
	}
	with sandbox(run_plan("rules", chapter_plan("Setup")), saved, {PARTS: html(f"You {words}.")}) as e:
		e.ready()
		assert e.publish() == cli.DONE, e.out
		page = e.page("answers/rules-transistors.html")
		assert '<ol class="steps">' in page and "Deal the cards." in page and "<h1>Transistors</h1>" in page, "a page of one chapter carries the plan's title"


@check("run.recommend-mode-publishes-without-the-banned-pick")
def _():
	words = "glass composed his fifth symphony late in life"
	saved = {
		(1, "research"): {"facts": [F("f1", "Louis Glass wrote a fifth symphony.", Q(words=words), pick="Louis Glass: Symphony 5"), F("f2", "Brahms wrote a fourth symphony.", Q(words=words), pick="Johannes Brahms: Symphony 4")]},
		(1, "write"): concept("Picks", I("One work is worth hearing.", "f1"), "Louis Glass: Symphony 5", I("Glass wrote a fifth symphony.", "f1")),
	}
	with sandbox(run_plan("recommend", chapter_plan("Picks"), rules="music/classical"), saved, {PARTS: html(f"So {words}.")}) as e:
		e.ready()
		assert e.publish() == cli.DONE, e.out
		page = e.page("answers/recommend-transistors.html")
		assert "Louis Glass: Symphony 5" in page and "Brahms" not in page and "banned composer brahms" in e.out, e.out


TALK = "my private preamble about nothing\nThe gate controls the current.\nThe device has two terminals.\nThe moon is made of iron.\n"


TOOL_ERROR = "ERROR: C:\\Users\\me\\AppData\\Local\\Temp\\audio.webm: unreadable"


def verify_sandbox(tmp):
	talk = Path(tmp) / "talk.txt"
	talk.write_bytes(TALK.encode("utf-8"))
	claims = [
		{"id": "c1", "text": "The gate controls the current.", "quotes": [Q()]},
		{"id": "c2", "text": "The device has two terminals.", "at": "02:10", "quotes": [Q(COUNT, COUNT_WORDS, stance="contradicts", publisher="Somebody's desktop")]},
		{"id": "c3", "text": "The moon is made of iron.", "at": "see C:\\Users\\me\\notes.txt", "quotes": []},
		{"id": "c4", "text": "A film shows it.", "quotes": [Q(VIDEO, COUNT_WORDS, publisher="Gamma")]},
	]
	saved = {
		(1, "research"): {"claims": claims, "facts": [], "skipped": 2},
		(1, "write"): {"chapter": {"title": "Claims checked", "answer": I("Some claims do not hold."), "explanations": {"c2": [I("The count is three terminals.", "c2")]}}},
	}
	return Sandbox(tmp, run_plan("verify", chapter_plan("Claims"), input=str(talk)), saved, programs=Programs({}, fail=TOOL_ERROR))


@check("run.verify-mode-publishes-unlisted-and-withholds-the-input")
def _():
	with temp() as tmp:
		e = verify_sandbox(tmp).ready()
		assert e.publish() == cli.DONE, e.out
		[name] = git(e.remote, "ls-tree", "--name-only", "main", "answers/").splitlines()
		assert re.fullmatch(r"answers/verify-transistors-\d{4}-\d\d-\d\d\.html", name), name
		page = e.page(name)
		for wanted in ('<meta name="robots" content="noindex">', "<h1>Transistors</h1>", "The device has two terminals.", "st-untrue", "02:10", COUNT_WORDS, "The count is three terminals.", "The moon is made of iron.", "4 claims were checked: 1 is true, 1 is untrue and 2 are not settled."):
			assert wanted in page, wanted
		assert "AppData" not in page and "Somebody" not in page and "notes.txt" not in page and "b.test" in page, "no tool error, helper's name for a source or free text in `at`"
		assert "the page could not be read" in page and "AppData" in e.out, e.out
		assert "<b>4</b>checked" in page and "<b>2</b>skipped" in page and "The gate controls the current." not in page, "a true claim is counted, not listed"
		assert "Some claims do not hold." not in page, "no helper writes a fact-check's answer"
		assert "private preamble" not in page and "talk.txt" not in page and hashlib.sha256(TALK.encode()).hexdigest()[:16] in page
		assert "verify-" not in e.page("index.html") + e.page("assets/course-index.js")


@check("run.killed-midway-resumes-without-redoing-a-step")
def _():
	with sandbox(*two_chapters()) as e:
		assert e.start() == cli.WAITING, e.out
		e.answer(e.held()[0])
		assert e.rr("resume") == cli.WAITING
		assert "chapter 1 (Parts) (step write): do this step yourself" in e.out and "chapter 2 (History) (step research): do this step yourself" in e.out, e.out
		assert [(n.number, n.step) for n in e.held()] == [(1, "write"), (2, "research")]
		real = e.web.get

		def dies(url, max_body=None):
			if url == HISTORY:
				raise KeyboardInterrupt
			return real(url, max_body)

		asked = [(n.number, n.step) for n in e.held()]
		e.answer(e.held()[1])
		with patched(e.web, "get", dies):
			assert raises(KeyboardInterrupt, lambda: e.rr("resume")), "killed in the source check"
		assert asked == [(1, "write"), (2, "research")]
		e.drive()
		assert e.rr("resume") == cli.DONE and "Next: rr publish" in e.out, e.out
		assert e.web.fetched.count(PARTS) == 1, "a read page is not read again"
		with patched(e.web, "get", dies):
			assert raises(KeyboardInterrupt, lambda: e.publish()), "killed in the publish gate"
		assert e.commits() == ["A site"] and e.held() == []

		def killed(_url):
			raise KeyboardInterrupt

		assert raises(KeyboardInterrupt, lambda: e.publish(live=killed)), "killed after the push, before the live test"
		assert len(e.commits()) == 2
		fetched = list(e.web.fetched)
		assert e.rr("resume") == cli.DONE, e.out
		assert len(e.commits()) == 2 and e.web.fetched == fetched, "neither the pages nor the commit are made again"


# ---------------------------------------------------------------- publishing


def settle(e, rule=None):
	"""Publish, answer the rereads a removal asks for, and publish again."""
	with removed(gate.PAGE_RULES, rule) if rule else contextlib.nullcontext():
		code = e.publish()
		if code == cli.WAITING and any(isinstance(o, runs.Need) for o in e.held()):
			e.drive()
			assert e.rr("resume") == cli.DONE, e.out
			code = e.publish()
	return code


@check("ship.a-quote-gone-at-publishing-removes-its-item")
def _():
	for rule in (None, "quotes-on-page"):
		with sandbox() as e:
			e.ready()
			e.web.pages[COUNT] = html("The count was rewritten.")
			assert settle(e, rule) == cli.DONE, e.out
			assert ("It has three terminals." in e.page(LESSON)) is bool(rule), (rule, e.out)
			assert bool(rule) or ("removed: It has three terminals." in e.out and "A gate controls the current." in e.page(LESSON)), e.out
	with sandbox() as e:
		e.ready()
		e.web.pages[COUNT] = 410
		assert e.publish() == cli.WAITING and "reread1" in e.out and e.commits() == ["A site"], e.out
		assert settle(e) == cli.DONE and "three terminals." not in e.page(LESSON), e.out
		assert f"{COUNT}: it was gone when the page was published" in e.page(LESSON), "the appendix says why"


def crossref(state):
	if state in (404, 503):
		return fetch.HttpResponse(state)
	updates = [{"type": "retraction"}] if state == "retracted" else []
	return fetch.HttpResponse(200, json.dumps({"message": {"updated-by": updates}}).encode("utf-8"), "application/json")


DOI_URL = "https://api.crossref.org/works/10.1000/xyz.1"


def doi_sandbox(tmp, state="clear"):
	web = pages()
	web[COUNT] = web[COUNT].replace("<head>", '<head><meta name="citation_doi" content="10.1000/xyz.1">')
	web[DOI_URL] = crossref(state)
	return Sandbox(tmp, web=web)


@check("ship.a-retracted-doi-removes-its-item")
def _():
	for rule in (None, "doi-retracted"):
		with temp() as tmp:
			e = doi_sandbox(tmp).ready()
			e.web.pages[DOI_URL] = crossref("retracted")
			assert settle(e, rule) == cli.DONE, e.out
			assert ("It has three terminals." in e.page(LESSON)) is bool(rule), (rule, e.out)


PDF_URL, SOUND_URL = "https://a.test/paper.pdf", "https://a.test/talk.mp3"


# ---------------------------------------------------------------- what the review found


@contextlib.contextmanager
def patched(owner, name, value):
	saved = owner.__dict__.get(name)
	setattr(owner, name, value)
	try:
		yield
	finally:
		if saved is None:
			delattr(owner, name)
		else:
			setattr(owner, name, saved)


def kill(*_args, **_kw):
	raise KeyboardInterrupt


def status(e):
	return git(e.clone, "status", "--porcelain")


def wrong_sides(*wrong, **reply):
	return lambda job: {**agree(job), "wrong_sides": [{"id": qid, "takes": takes} for qid, takes in wrong], **reply}


@check("ship.the-owners-unpushed-commits-stay-at-home")
def _():
	with sandbox() as e:
		e.ready()
		(e.clone / "wip.txt").write_text("draft", encoding="utf-8")
		git(e.clone, "add", "wip.txt")
		git(e.clone, "commit", "-q", "-m", "WIP draft")
		assert e.publish() == cli.FAILED and "not on origin" in e.out and "WIP draft" in e.out, e.out
		assert e.commits() == ["A site"]
		git(e.clone, "reset", "-q", "--hard", "HEAD~1")
		real = publishing.GitPublisher._g

		def no_push(self, *args, **kw):
			if args[0] == "push":
				raise KeyboardInterrupt
			return real(self, *args, **kw)

		with patched(publishing.GitPublisher, "_g", no_push):
			assert raises(KeyboardInterrupt, e.publish)
		assert e.rr("resume") == cli.DONE and len(e.commits()) == 2, "the publisher's own unpushed commit is recovered: " + e.out


# ---- a kill at every step

# The git commands that change the clone; with each file write, the steps a kill can fall between.
CHANGES = ("add", "commit", "push", "reset", "restore", "clean", "revert")
ANSWER, RULES_PAGE, OTHER = "answers/answer-transistors.html", "answers/rules-transistors.html", "answers/answer-other.html"
OLD = {ANSWER: b"\t<h1>Old</h1>\n", RULES_PAGE: b"\t<h1>Rules</h1>\n"}
NEW = {ANSWER: b"\t<h1>New</h1>\n", RULES_PAGE: None}


def publisher_of(tmp):
	return publishing.GitPublisher(Path(tmp) / "git" / "site", state_root=Path(tmp) / "state")


@contextlib.contextmanager
def before_each_change(seen, within=None):
	"""Call `seen` before each change the publisher makes to the clone, counted from its method `within`."""
	real_git, real_write = publishing.GitPublisher._g, workspace._atomic_write
	armed = [within is None]

	def change():
		if armed[0]:
			seen()

	def git_(self, *args, **kw):
		if args[0] in CHANGES:
			change()
		done = real_git(self, *args, **kw)
		if args[0] == "push":
			# The one step nothing follows in the clone: what the publisher does next is its own.
			change()
		return done

	def write(path, data):
		change()
		real_write(path, data)

	real_build = publishing.run_build

	def built(root):
		# Before it, the clone is as the last write left it; a kill inside it has its own check.
		real_build(root)
		change()

	with patched(publishing.GitPublisher, "_g", git_), patched(workspace, "_atomic_write", write), patched(publishing, "run_build", built):
		if within is None:
			yield
			return
		real = getattr(publishing.GitPublisher, within)

		def entered(*args, **kw):
			armed[0] = True
			return real(*args, **kw)

		with patched(publishing.GitPublisher, within, entered):
			yield


def every_kill(base, operation, within=None):
	"""The site as a kill before each step of `operation` would leave it: the operation runs once, on a
	copy of `base`, and the disk is kept as each step begins. Yields them in turn, at the path it ran at."""
	with temp() as tmp:
		work, kept = Path(tmp) / "work", []
		shutil.copytree(base, work)

		def keep():
			kept.append(Path(tmp) / f"at-{len(kept) + 1}")
			shutil.copytree(work, kept[-1], ignore=shutil.ignore_patterns("*.lock"))

		with before_each_change(keep, within):
			operation(work)
		assert len(kept) > 4, f"only {len(kept)} steps"
		for step, snapshot in enumerate(kept, 1):
			shutil.rmtree(work, onexc=_writable)
			shutil.copytree(snapshot, work)
			yield step, Sandbox(work)


def whole(e, *states):
	"""The clone is clean and level with its remote, and the topic's pages are all of one state."""
	assert status(e) == "", status(e)
	assert ref(e.clone / ".git") == ref(e.remote), "not level with origin"
	found = {rel: (e.clone / rel).read_bytes() if (e.clone / rel).exists() else None for rel in states[0]}
	assert found in states, found


def recovers(operation, meanwhile, before, after):
	"""A kill at each step is undone or finished; `meanwhile` is what the owner does before the next run."""
	for step, e in every_kill(before, operation):
		try:
			if meanwhile:
				meanwhile(e)
			publisher_of(e.tmp).recover()
			whole(e, *after)
		except Exception as exc:
			raise AssertionError(f"killed at step {step}: {exc}") from exc


def publish_kills(meanwhile=None):
	with temp() as base:
		Sandbox(base)
		publisher_of(base).apply("Publish old", lambda: dict(OLD))
		recovers(lambda tmp: publisher_of(tmp).apply("Publish new", lambda: dict(NEW)), meanwhile, base, (OLD, NEW))


@check("ship.a-kill-at-any-step-of-a-publish-is-recovered")
def _():
	publish_kills()


def removal(tmp, **kw):
	e = Sandbox(tmp)
	return e.main("remove", "--state-root", str(e.tmp / "state"), "--site-root", str(e.clone), "--topic", "transistors", "--site-url", SITE, **kw)


# ---------------------------------------------------------------- the site's own build and formatter


@check("ship.a-build-that-fails-is-refused-and-restored")
def _():
	def publish(tmp):
		publisher_of(tmp).apply("Publish x", lambda: dict(OLD))

	def refusal(tmp):
		try:
			publish(tmp)
		except publishing.PublishError as exc:
			return str(exc)
		raise AssertionError("published")

	with temp() as tmp:
		e = Sandbox(tmp)
		draft = e.clone / "answers" / "answer-draft.html"
		draft.parent.mkdir()
		draft.write_text("<h1>Draft</h1>", encoding="utf-8")
		why = refusal(tmp)
		assert "uncommitted" in why and "answer-draft.html" in why, "the index would list the owner's draft: " + why
		draft.unlink()
		(e.clone / "build.py").write_text("import sys\nsys.exit('broken link: kant.html -> gone.html')\n", encoding="utf-8")
		git(e.clone, "commit", "-q", "-m", "A broken build", "--", "build.py")
		git(e.clone, "push", "-q", "origin", "main")
		why = refusal(tmp)
		assert "broken link: kant.html -> gone.html" in why and "build.py" in why, why
		assert status(e) == "" and e.commits()[0] == "A broken build", (status(e), e.commits())


# A dprint to put on PATH: it takes only what the real one does, and writes the line ends Windows would.


# ---------------------------------------------------------------- remove


@check("remove.another-topics-fact-check-stays")
def _():
	with temp() as tmp:
		answers = Path(tmp) / "answers"
		answers.mkdir()
		for name in ("verify-debate-2026-01-01.html", "verify-debate-2024-09-10-2026-12-26.html"):
			(answers / name).write_text("x", encoding="utf-8")
		assert [p.name for p in remove.resolve_footprint(Path(tmp), "debate")] == ["verify-debate-2026-01-01.html"]


@check("remove.a-topic-goes-and-its-urls-answer-404")
def _():
	with sandbox() as e:
		e.ready()
		assert e.publish() == cli.DONE, e.out
		args = ("--site-root", str(e.clone), "--topic", "transistors", "--site-url", SITE)
		assert e.rr("remove", *args, "--dry-run") == cli.DONE and LESSON in e.out and e.page(LESSON), e.out
		(e.clone / "note.html").write_text(f'<a href="{LESSON}">see</a>', encoding="utf-8")
		assert e.rr("remove", *args) == cli.FAILED and "inbound reference" in e.out and e.page(LESSON), e.out
		(e.clone / "note.html").unlink()
		assert not e.layout.root.exists()
		assert e.start() == cli.WAITING, e.out
		e.live_status = 500
		assert e.rr("remove", *args) == cli.FAILED and "reverted" in e.out, e.out
		e.live_status = None
		assert e.page(LESSON) and e.layout.root.exists()
		assert e.rr("remove", *args) == cli.DONE, e.out
		assert e.page(LESSON) is None and "transistors" not in e.page("index.html") and not e.layout.root.exists()
		green(e)


# ---------------------------------------------------------------- the command


class _Reply:
	status, headers = 200, {"Content-Type": "text/html"}

	def __init__(self, body):
		self.body = body

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return False

	def read(self, amount=None):
		return self.body

	def geturl(self):
		return "https://a.test/p"


@check("cli.urlaudit-runs-through-rr")
def _():
	out, saved = io.StringIO(), urllib.request.urlopen
	try:
		urllib.request.urlopen = lambda *a, **kw: _Reply(html("A page.").encode())
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
			assert cli.main(["urlaudit", "https://a.test/p"]) == 0
	finally:
		urllib.request.urlopen = saved
	assert "200 OK https://a.test/p" in out.getvalue()


# The publish checks spend their time waiting on git, so they run side by side.
WORKERS = 8


def _run(name):
	# A CI runner has no dprint: every check formats with the stand-in unless it brings its own.
	hub_script.ADDRESS = NO_HUB
	publishing.find_dprint = lambda: "dprint"
	publishing.format_page = lambda _root, _rel, data: stand_in(data)
	publishing.run_python = build_here
	try:
		dict(CHECKS)[name]()
	except Exception as exc:  # noqa: BLE001 - every failure is reported as a FAIL line
		return f"FAIL {name}: {type(exc).__name__}: {exc}"
	return f"PASS {name}"


def main(argv=None):
	ap = argparse.ArgumentParser(prog="rr selfcheck", description=__doc__.splitlines()[0])
	ap.add_argument("--list", action="store_true")
	ap.add_argument("-k", dest="only", default="", help="run the checks whose name holds this")
	args = ap.parse_args(argv)
	shard, shards = map(int, os.environ.get("CHECK_SHARD", "1/1").split("/"))
	rows = [name for name, _fn in CHECKS if args.only in name][shard - 1 :: shards]
	if args.list:
		print("\n".join(rows))
		return 0
	failed = 0
	started = time.monotonic()
	# Spawned workers leave by sys.exit on every platform, so their temp site is removed.
	with ProcessPoolExecutor(min(WORKERS, os.cpu_count() or 1), mp_context=multiprocessing.get_context("spawn"), initializer=_share, initargs=(str(_site_template()),)) as pool:
		# The kill-point checks are the longest: started first, none is left running alone at the end.
		started_as = {name: pool.submit(_run, name) for name in sorted(rows, key=lambda name: "kill" not in name)}
		for name in rows:
			line = started_as[name].result()
			failed += line.startswith("FAIL")
			print(line)
	print(f"\n{len(rows) - failed}/{len(rows)} checks passed in {time.monotonic() - started:.2f}s")
	return 1 if failed or not rows else 0
