"""The check bar of mb_release.py: `uv run selfcheck.py [name part]`.

A made-up MusicBrainz on this machine answers the script, in the shape of the real one. No case touches the network.
Exit 0 only when every case passes.
"""

import contextlib
import csv
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True
import mb_release as script

CASES = []
MBID, OTHER = "1a1a1a1a-1111-4111-8111-11111111111a", "2b2b2b2b-2222-4222-8222-22222222222b"
SEEN, ANSWERS, WAITS = [], [], []


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def same(got, want):
	assert got == want, f"got {got!r}, want {want!r}"


def at(begin, end="", place="Kingsway Hall", kind="recorded at"):
	dates = {"begin": begin or None, "end": end or None}
	target = {"recorded at": "place", "recorded in": "area", "performance": "work"}.get(kind, "artist")
	return {"type": kind, "target-type": target, target: {"name": place}, **dates}


def release(*discs, mbid=MBID, title="Box", labels=(("Decca", "485 1717"),)):
	"""Each disc is a list of (recording name, relations)."""
	media = [{"position": d, "format": "CD", "tracks": [{"position": t, "title": name, "recording": {"id": name, "title": name, "relations": relations}} for t, (name, relations) in enumerate(disc, 1)]} for d, disc in enumerate(discs, 1)]
	return {"id": mbid, "title": title, "date": "2021-10-29", "label-info": [{"label": {"name": name} if name else None, "catalog-number": number} for name, number in labels], "media": media}


class MusicBrainz(http.server.BaseHTTPRequestHandler):
	def do_GET(self):
		url = urllib.parse.urlsplit(self.path)
		SEEN.append((url.path, dict(urllib.parse.parse_qsl(url.query)), self.headers["User-Agent"]))
		answer = ANSWERS.pop(0)
		status, headers = 200, {}
		if isinstance(answer, tuple):
			status, headers, answer = answer
		cut = headers.pop("cut", 0)
		body = answer.encode() if isinstance(answer, str) else json.dumps(answer).encode()
		self.send_response(status)
		for name, value in {"Content-Length": str(len(body) + cut), **headers}.items():
			self.send_header(name, value)
		self.end_headers()
		self.wfile.write(body)

	def log_message(self, *_):
		pass


def run(*args, answers=()):
	"""Exit code, rows and stderr of one run against these answers, in order."""
	SEEN.clear(), WAITS.clear()
	ANSWERS[:] = answers
	out, err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO()
	with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
		try:
			code = script.main([str(a) for a in args])
		except SystemExit as stop:
			code = stop.code
	out.seek(0)
	run.printed = out.read()
	assert not ANSWERS, f"{len(ANSWERS)} answers were never asked for"
	return code, list(csv.DictReader(io.StringIO(run.printed))), err.getvalue()


def dates(row):
	return tuple(row[k] for k in ("recording", "begin", "end", "place", "date_from"))


@case
def one_row_for_each_recording():
	code, rows, said = run(MBID, answers=[release([("a", [at("1954-04-21", "1954-04-22")])], [("b", [at("1955")])])])
	same((code, said), (0, ""))
	same(rows[0], dict(zip(script.COLUMNS, ("Box", MBID, "2021-10-29", "Decca/485 1717", "1", "1", "a", "1954-04-21", "1954-04-22", "Kingsway Hall", "recorded at"), strict=True)))
	same((rows[1]["disc"], *dates(rows[1])), ("2", "b", "1955", "", "Kingsway Hall", "recorded at"))


@case
def two_sessions_never_mix():
	_, rows, _ = run(MBID, answers=[release([("a", [at("1955-04-22"), at("1960-01-01", "1960-01-03", "Sofiensaal")])])])
	same([dates(r)[1:4] for r in rows], [("1955-04-22", "", "Kingsway Hall"), ("1960-01-01", "1960-01-03", "Sofiensaal")])


@case
def an_undated_place_is_never_lost():
	_, rows, _ = run(MBID, answers=[release([("a", [at("1955"), at("", place="Sofiensaal")]), ("b", [at("", place="Musikverein")])])])
	same([dates(r) for r in rows], [("a", "", "", "Sofiensaal", ""), ("a", "1955", "", "Kingsway Hall", "recorded at"), ("b", "", "", "Musikverein", "")])


@case
def a_producer_dates_nothing():
	_, rows, _ = run(MBID, answers=[release([("a", [at("1984", kind="producer"), at("1984", kind="phonographic copyright")])])])
	same([dates(r) for r in rows], [("a", "", "", "", "")])


@case
def busy_to_the_end_is_no_zero():
	code, rows, said = run("barcode:1", answers=[(503, {}, "")] * script.TRIES)
	assert code == 1 and not rows and "not a zero" in said, (code, rows, said)


@case
def requests_are_spaced_and_named():
	script.last = 0.0
	run(MBID, OTHER, answers=[release([("a", [at("1954")])]), release([("b", [at("1954")])], mbid=OTHER)])
	same({agent for *_, agent in SEEN}, {"music-lookup-artists/1.0"})
	assert WAITS[-1] > script.GAP - 0.5, WAITS
	same(set(SEEN[0][1]["inc"].split()), {"recordings", "artist-credits", "labels", "recording-level-rels", "artist-rels", "place-rels", "area-rels", "work-rels"})


def verdict(fn):
	try:
		fn()
		return ""
	except Exception as error:  # noqa: BLE001 - a case fails on any error
		return f"{type(error).__name__}: {str(error)[:1500]}"


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	os.environ["no_proxy"] = "127.0.0.1"
	server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MusicBrainz)
	threading.Thread(target=server.serve_forever, daemon=True).start()
	script.BASE = f"http://127.0.0.1:{server.server_port}/ws/2"
	script.time.sleep = WAITS.append
	chosen = [c for c in CASES if "".join(sys.argv[1:2]) in c[0]]
	failed = [f"{name}: {why}" for name, fn in chosen if (why := verdict(fn))]
	print(*(f"FAIL {line}" for line in failed), f"{len(chosen) - len(failed)} of {len(chosen)} passed", sep="\n")
	raise SystemExit(bool(failed) or not chosen)
