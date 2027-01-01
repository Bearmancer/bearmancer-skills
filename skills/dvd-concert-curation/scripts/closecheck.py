"""Check that the files and folders a ticket names are on disk, as it and the run logs record them. Reads only.

uv run closecheck.py <path>[=<bytes>] [<path>[=<bytes>] ...]

A file has to be there, with the size given. A folder also needs a `proven` row in a run log below <records> that names a
file in it, and every file that such a row keeps has to be there, as the run's manifest or plan describes it: the chapters
of a work, and the length of a disc title that is one file. A file with neither on record has to have the row's size.
This proves that the files are there, not that they hold the whole disc: that proof is the run log's.
Exit 0 = everything is there and matches, 1 = something is missing or different or a folder has no row, 2 = no path given.
"""

import hashlib
import json
import sys
from pathlib import Path

import mkv as M
import proof as P
from firstcurate import short

RECORDS = Path.home() / "dvd-curation"


def described(log, key):
	"""What the manifest or plan with this key says of each output, by file name. Nothing when it has changed since."""
	path, found = log.with_name(log.name.replace("-runlog.jsonl", ".json")), {}
	if not path.is_file() or hashlib.sha256(raw := path.read_bytes()).hexdigest() != key:
		return found
	m = P.parse(raw)
	for o in m.get("outputs") or []:
		found[o["name"]] = {"chapters": o["chapterNames"] if "chapterNames" in o else [s["chapterName"] for s in o["sources"]]}
	renamed = {b["file"]: b["name"] for b in m.get("bonuses") or []}
	for t in m.get("discTitles") or []:
		# The length of a title in several files, or of one that is short, says nothing about a single file.
		if len(files := t.get("files") or []) == 1 and not t.get("short"):
			found.setdefault(renamed.get(files[0], Path(files[0]).name), {})["seconds"] = t["seconds"]
	return found


def proven():
	"""The files that each proof keeps and the places it is about, and what is on record of each file. A later proof adds to an earlier one."""
	runs, record = [], {}
	found = [(r, log) for log in RECORDS.rglob("*-runlog.jsonl") for r in P.rows(log) if r.get("rowType") == "proven"]
	for row, log in sorted(found, key=lambda x: x[0]["timestamp"]):
		about, kept = described(log, row["key"]), {Path(k["path"]).resolve(): k["size"] for k in row["kept"]}
		for path, size in kept.items():
			record[path] = {**record.get(path, {}), "size": size, **about.get(path.name, {})}
		runs.append(list(kept))
	return runs, record


def differs(path, want):
	"""What is wrong with a file that a proof keeps, or an empty text."""
	if not path.is_file():
		return "MISSING"
	# Its flags are written by hand after the run.
	if path.name == "tags.json":
		return ""
	if "chapters" not in want and "seconds" not in want:
		return "" if path.stat().st_size == want["size"] else f"SIZE {path.stat().st_size}, not {want['size']}"
	try:
		about = json.loads(M.read(["ffprobe", "-v", "error", "-show_entries", "format=duration:chapter_tags=title", "-of", "json", path], tries=3))
	except RuntimeError as e:
		return f"UNREADABLE {e}"
	names, length = [c.get("tags", {}).get("title", "") for c in about["chapters"]], float(about["format"].get("duration", 0))
	if names != want.get("chapters", names):
		return f"CHAPTERS {len(names)} {names}, not {len(want['chapters'])} {want['chapters']}"
	if "seconds" in want and abs(length - want["seconds"]) > short(want["seconds"]) + 1:
		return f"LENGTH {length:.1f} s, not {want['seconds']}"
	return ""


def folder_rows(folder, runs, record):
	"""(state, path) for each file that the proofs about a folder keep."""
	folder = folder.resolve()
	names = dict.fromkeys(p for kept in runs if any(folder in p.parents for p in kept) for p in kept)
	return [(differs(p, record[p]) or "ok", p) for p in names] or [("NO ROW", folder)]


def main(argv):
	if not argv:
		print(__doc__)
		return 2
	bad, proofs = 0, None
	for arg in argv:
		head, _, tail = arg.rpartition("=")
		path, size = (Path(head), int(tail)) if head and tail.isdigit() else (Path(arg), None)
		if path.is_dir():
			proofs = proofs or proven()
			found = folder_rows(path, *proofs)
		else:
			found = [("MISSING" if not path.exists() else "SIZE" if size is not None and path.stat().st_size != size else "ok", path)]
		for state, file in found:
			bad += state != "ok"
			print(f"{state}\t{file}")
	return int(bool(bad))


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	sys.exit(main(sys.argv[1:]))
