"""The check bar of language.py: `uv run selfcheck.py [name part]`.

Each case runs the script against made-up answers of the three sites, shaped as their docs describe them, and compares what it
prints. No case touches the network. Needs httpx. Exit 0 only when every case passes.
"""

from pathlib import Path
import contextlib, io, re, runpy, sys, unicodedata

import httpx

SCRIPT = Path(__file__).with_name("language.py")
CASES = []


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def same(got, want):
	assert got == want, f"got {got!r}, want {want!r}"


def has(text, *parts):
	for part in parts:
		assert part in text, f"{part!r} not in {text[:700]!r}"


def english(*etymologies):
	heads = ["Etymology"] if len(etymologies) == 1 else [f"Etymology {n}" for n in range(1, len(etymologies) + 1)]
	return "==English==\n\n" + "\n".join(f"==={h}===\n{e}\n\n====Verb====\n# To do.\n" for h, e in zip(heads, etymologies, strict=True)) + "\n==French==\n\n===Etymology===\nFrom Old French.\n"


def html(wikitext):
	"""What MediaWiki makes of plain lines, list items, references and ready-made HTML."""
	notes, out = [], []
	wikitext = re.sub(r"<ref>(.*?)</ref>", lambda m: notes.append(m[1]) or f'<sup class="reference">[{len(notes)}]</sup>', wikitext)
	for line in filter(None, wikitext.splitlines()):
		line = re.sub(r"<ref:.*?>(?=\}\})", "", line)  # an inline modifier, which the template itself consumes
		out.append(line if line.startswith("<div") else f"<ul><li>{line[1:].strip()}</li></ul>" if line[0] == "*" else f"<p>{line}\n</p>")
	return '<div class="mw-content-ltr mw-parser-output" lang="en" dir="ltr">' + "\n".join(out) + '<div class="mw-references-wrap"><ol class="references">' * bool(notes) + "".join(f"<li>{n}</li>" for n in notes) + "</div>"


def wiktionary(pages, moves):
	"""The two calls of its API. `moves` maps a redirect to its target."""

	def answer(request):
		if request.method == "POST":
			return {"parse": {"text": html(dict(httpx.QueryParams(request.content.decode()))["text"])}}
		found, normalized, redirects = {}, [], []
		for asked in request.url.params["titles"].split("|"):
			title = " ".join(unicodedata.normalize("NFC", asked).replace("_", " ").split())
			if title != asked:
				normalized.append({"fromencoded": False, "from": asked, "to": title})
			if title in moves and "redirects" in request.url.params:
				redirects.append({"from": title, "to": moves[title]})
				title = moves[title]
			text = f"#REDIRECT [[{moves[title]}]]" if title in moves else pages.get(title)
			found[title] = {"title": title} | ({"missing": True} if text is None else {"revisions": [{"slots": {"main": {"content": text}}}]} if text else {})
		return {"query": {k: v for k, v in (("normalized", normalized), ("redirects", redirects)) if v} | {"pages": list(found.values())}}

	return answer


def run(*argv, pages=None, moves=None, **sites):
	"""Exit code and output; `sites` overrides the answer of datamuse, wiktionary or openlibrary: a body, a status, or a function of the request."""
	answers = {"datamuse": [], "wiktionary": wiktionary(pages or {}, moves or {}), "openlibrary": 500} | sites

	def handler(request):
		answer = answers[request.url.host.split(".")[-2]]
		answer = answer(request) if callable(answer) else answer
		if isinstance(answer, Exception):
			raise answer
		return httpx.Response(answer, text="<html>") if isinstance(answer, int) else httpx.Response(200, json=answer)

	out, err, code = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n"), io.StringIO(), 0
	client, argv_before = httpx.AsyncClient, sys.argv
	httpx.AsyncClient = lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs)
	sys.argv = [str(SCRIPT), *argv]
	try:
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
			runpy.run_path(str(SCRIPT), run_name="__main__")
	except SystemExit as e:
		code = e.code if isinstance(e.code, int) else int(e.code is not None)
		err.write(e.code if isinstance(e.code, str) else "")
	finally:
		httpx.AsyncClient, sys.argv = client, argv_before
	out.flush()
	return code, out.buffer.getvalue().decode("utf-8") + err.getvalue()


def entry(etymology, word="urge"):
	"""The line of one typed word whose page holds this etymology."""
	return run(f"{word}, zzz", pages={word: etymology if etymology.startswith("=") else english(etymology)})[1].splitlines()[1]


def book(title="A Novel", text="the {{{urge}}} was", year="1851", **fields):
	field = {"identifier": ["novel00"], "meta_title": [title], "meta_year": [year] if year else []} | {k: [v] for k, v in fields.items()}
	return {"fields": field} | ({"highlight": {"text": [text]}} if text else {})


def shelf(*hits, **extra):
	return {"hits": {"total": 900, "hits": list(hits)}} | extra


@case
def a_typed_word_is_followed_by_the_parts_it_is_built_from():
	pages = {"petrichor": english("{{prefix|en|petro|alt1=petr-|ichor|t2=fluid}} {{m|en|not this}}"), "petro-": english("From Greek pétros."), "ichor": english("From Greek ikhṓr."), "podcast": english("{{etymon|en|id=show|:blend|iPod|broadcast<id:send out>|:bor|fr:mot|tree=1}}")}
	code, out = run("petrichor, podcast, zzz", pages=pages)
	same((code, [line.split(" | ")[0] for line in out.splitlines()[1:]]), (0, ["petrichor []", "+ petro-", "+ ichor", "podcast []", "+ iPod", "+ broadcast", "zzz []"]))
	has(out, "+ petro- | From Greek pétros.", "+ ichor | From Greek ikhṓr.")


@case
def one_word_prints_it_and_its_candidates():
	asked = []
	words = [{"word": "Urge", "tags": ["n"]}, {"word": "press", "tags": ["syn", "v", "f:88.1"]}, {"word": "egg on"}]
	code, out = run("urge", pages={"urge": english("From Latin urgeō."), "press": english("From Latin pressāre.")}, datamuse=lambda r: asked.append(dict(r.url.params)) or words)
	same((code, out.splitlines()), (0, ["Source: Wiktionary", "urge [] | From Latin urgeō.", "press ['syn', 'v', 'f:88.1'] | From Latin pressāre.", "egg on [] | no Wiktionary entry"]))
	same(asked, [{"ml": "urge", "max": "40", "md": "pf"}])


@case
def an_unread_page_is_never_no_entry():
	code, out = run("urge, salt", pages={"urge": "", "salt": english("From sealt.")})
	same((code, out.splitlines()[1:]), (1, ["urge [] | READ FAILED (no content)", "salt [] | From sealt."]))
	for answer, tag in ((429, "HTTP 429"), (httpx.ReadTimeout("slow"), "ReadTimeout"), ({"error": {"code": "ratelimited", "info": "wait"}}, "API error ratelimited"), ([], "TypeError")):
		code, out = run("urge, salt", wiktionary=answer)
		same((code, out.splitlines()[1:]), (1, [f"{w} [] | READ FAILED ({tag})" for w in ("urge", "salt")]))


@case
def a_passage_prints_with_its_source():
	asked = []
	hits = shelf(book(text="felt the {{{urge}}}  to\ngo", meta_creator="Doe, J.", meta_languageSorter="English"), *[book()] * 6)
	code, out = run("--attest", "urge", openlibrary=lambda r: asked.append(r.url.params["q"]) or hits)
	same((code, asked, out.count("Work: ")), (0, ['"urge"'], 5))
	has(
		out,
		"Source: https://openlibrary.org/search/inside.json?q=%22urge%22 ",
		"5 of 7 qualifying passages in the first 7 of 900 hits\n\nWork: ",
		"Work: A Novel | Doe, J. | language: English\nDate: 1851 (year of this scanned edition",
		"Link: https://archive.org/details/novel00?q=urge\nPassage (OCR): felt the urge to go\n",
	)


@case
def an_unread_search_is_never_no_passage():
	for answer, tag in ((503, "HTTP 503"), ({"error": {"type": "x"}}, "API error unnamed"), (shelf(timed_out=True), "API error partial search"), (shelf(_shards={"failed": 1}), "API error partial search"), ([], "TypeError")):
		code, out = run("--attest", "urge", openlibrary=answer)
		same((code, out.strip()), (1, f"READ FAILED ({tag}): Open Library full-text search was not read"))


def verdict(fn):
	try:
		fn()
		return ""
	except Exception as e:  # noqa: BLE001 - a case fails on any error
		return f"{type(e).__name__}: {str(e)[:900]}"


sys.stdout.reconfigure(encoding="utf-8")
chosen = [c for c in CASES if "".join(sys.argv[1:2]) in c[0]]
failed = [f"{name}: {reason}" for name, fn in chosen if (reason := verdict(fn))]
print(*(f"FAIL {line}" for line in failed), f"{len(chosen) - len(failed)} of {len(chosen)} passed", sep="\n")
raise SystemExit(bool(failed) or not chosen)
