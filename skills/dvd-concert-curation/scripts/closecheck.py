"""Check that the files and folders a ticket names are on disk, as it and the run logs record them. Reads only.

uv run closecheck.py <file>[=<bytes>] | <folder> ...

A file has to be there, with the size given. A folder is checked against the `proven` rows of the run logs below <records>:

- Every file that a row with a file in the folder keeps has to be there, unless a later row lists it as one that goes.
- It has to have the chapter names and the length that the latest row's manifest or plan gives it.
- Without a length there, or when that manifest is gone or changed since, it has to have the size in the row.
- The length is where its last picture lies, and may differ by what a run lets pass.
- Of tags.json only the presence counts, because its flags are written later.
- Every film in the folder or below it has to be one that a row keeps. Folders that filings.py skips are left out.

So these are findings too: the works of a merge without --delete-sources, which writes no such row, a file renamed since its
run, and a folder closed before the logs held such rows. That the files hold the whole disc is the run log's proof, not this one's.
Exit 0 = everything is there and matches, 1 = a finding, 2 = no path given, or a size given for a folder.
"""

import json
import sys
from pathlib import Path

import filings as F
import mkv as M
import proof as P
from firstcurate import short

RECORDS = Path.home() / "dvd-curation"


def described(m):
	"""The chapters and the length that a manifest or plan gives its files, by the path where its run leaves each."""
	folder, facts, moved = Path(m.get("folder", "")), {}, {b["file"]: Path(b["to"]) / b["name"] for b in m.get("bonuses") or []}
	for o in m.get("outputs") or []:
		moved[o["name"]] = Path(o.get("to") or m.get("publishTo") or m.get("workIn") or folder) / o["name"]
		facts[moved[o["name"]].resolve()] = {"chapters": o["chapterNames"] if "chapterNames" in o else [s["chapterName"] for s in o["sources"]]}
	for t in m.get("discTitles") or []:
		# The length of a title in several files, or of one that is short, says nothing about a single file.
		if len(files := t.get("files") or []) == 1 and not t.get("short"):
			facts.setdefault(moved.get(files[0], folder / files[0]).resolve(), {})["seconds"] = t["seconds"]
	return facts


def proven():
	"""For each proof the files that it keeps and no later one lets go, and what the latest proof says of each such file."""
	runs, record = [], {}
	proofs = [(row, log) for log in RECORDS.rglob(f"*{P.LOG}") for row in P.rows(log) if row.get("rowType") == "proven"]
	for row, log in sorted(proofs, key=lambda x: x[0]["timestamp"]):
		for g in row["goes"]:
			for file in g["files"]:
				record.pop((Path(g["path"]) / file).resolve(), None)
		facts, kept = described(P.manifest_of(log, row["key"])), {Path(k["path"]).resolve(): k["size"] for k in row["kept"]}
		record |= {path: {"size": size, **facts.get(path, {})} for path, size in kept.items()}
		runs.append(kept)
	return [[path for path in kept if path in record] for kept in runs], record


def differs(path, want):
	"""What is wrong with a file that a proof keeps, or an empty text."""
	if not path.is_file():
		return "MISSING"
	if path.name == "tags.json":
		return ""
	try:
		if "chapters" in want:
			found = json.loads(M.read(["ffprobe", "-v", "error", "-show_entries", "chapter_tags=title", "-of", "json", path], tries=3))
			names = [c.get("tags", {}).get("title", "") for c in found["chapters"]]
			if names != want["chapters"]:
				return f"CHAPTERS {len(names)} {names}, not {len(want['chapters'])} {want['chapters']}"
		if "seconds" in want:
			# The header of a file that was cut off still states the whole length, so the last pictures are read.
			tail = ["-select_streams", "V:0", "-read_intervals", f"{max(0, want['seconds'] - 60)}%", "-show_entries", "packet=pts_time"]
			found = json.loads(M.read(["ffprobe", "-v", "error", *tail, "-of", "json", path], tries=3))
			length = max((float(p.get("pts_time", 0)) for p in found["packets"]), default=0)
			# A run lets the manifest differ from the disc by this much, and the file from the disc again.
			if abs(length - want["seconds"]) > 2 * short(want["seconds"]) + 1:
				return f"LENGTH {length:.1f} s, not {want['seconds']}"
		elif path.stat().st_size != want["size"]:
			return f"SIZE {path.stat().st_size}, not {want['size']}"
	except RuntimeError as e:
		return f"UNREADABLE {e}"
	return ""


def folder_rows(folder, runs, record):
	"""(state, path) for each file that the proofs about a folder keep, and for each film in it that none keeps."""
	folder = folder.resolve()
	expected = dict.fromkeys(path for kept in runs if any(folder in p.parents for p in kept) for path in kept)
	films = [p for p in sorted(folder.rglob("*")) if p.suffix.lower() in F.MEDIA and p.is_file() and not F.SKIP & set(p.relative_to(folder).parts)]
	checked = [(differs(p, record[p]) or "ok", p) for p in expected]
	return checked + [("NO ROW", p) for p in films if p.resolve() not in record] or [("NO ROW", folder)]


def main(argv):
	if not argv:
		print(__doc__)
		return 2
	asked, bad, proofs = [], 0, None
	for arg in argv:
		head, _, tail = arg.rpartition("=")
		asked.append((Path(head), int(tail)) if head and tail.isdigit() else (Path(arg), None))
	if sized := [path for path, size in asked if size is not None and path.is_dir()]:
		print(f"nothing checked: {sized[0]} is a folder, and only a file takes =<bytes>")
		return 2
	for path, size in asked:
		if path.is_dir():
			proofs = proofs or proven()
			results = folder_rows(path, *proofs)
		else:
			results = [("MISSING" if not path.exists() else "SIZE" if size is not None and path.stat().st_size != size else "ok", path)]
		for state, file in results:
			bad += state != "ok"
			print(f"{state}\t{file}")
	return int(bool(bad))


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	sys.exit(main(sys.argv[1:]))
