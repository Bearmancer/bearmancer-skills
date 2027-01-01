"""Shorten file names whose full path is over 259 characters, the limit of most Windows programs.

Usage: shorten_names.py <folder> <list.csv> [--apply]

Without --apply nothing is renamed. The CSV (folder, old, new) lists every rename and is the record for undoing it.
A name is cut at a word, drops a bracket left open, and keeps its start and extension. A name already taken stops the run.
"""

import argparse
import csv
from pathlib import Path

LIMIT = 259


def shorten(path: Path) -> Path:
	room = LIMIT - len(str(path.parent)) - 1 - len(path.suffix)
	if room < 20:
		raise SystemExit(f"Folder path too long, shorten the folder first: {path.parent}")
	stem = path.stem[:room]
	if path.stem[room] != " " and " " in stem[room // 2 :]:
		stem = stem.rsplit(" ", 1)[0]
	for left, right in ("()", "[]"):
		opened = stem.rfind(left)
		if opened > max(room // 2, stem.rfind(right)):
			stem = stem[:opened]
	return path.with_name(stem.rstrip(" -—–.,;_&") + path.suffix)


def main() -> None:
	parser = argparse.ArgumentParser()
	parser.add_argument("folder", type=Path)
	parser.add_argument("list", type=Path)
	parser.add_argument("--apply", action="store_true")
	options = parser.parse_args()

	renames = [(path, shorten(path)) for path in options.folder.resolve().rglob("*") if len(str(path)) > LIMIT and path.is_file()]
	targets = [str(new).lower() for _, new in renames]
	clashes = [str(new) for _, new in renames if new.exists() or targets.count(str(new).lower()) > 1]
	if clashes:
		raise SystemExit("Name already taken, nothing renamed:\n" + "\n".join(clashes))
	if not renames:
		print("No path is too long")
		return
	with options.list.open("x", encoding="utf-8", newline="") as file:
		csv.writer(file).writerows([("folder", "old", "new"), *((old.parent, old.name, new.name) for old, new in renames)])
	if options.apply:
		for old, new in renames:
			old.rename(new)
	print(f"{len(renames)} {'renamed' if options.apply else 'to rename'}, list in {options.list}")


if __name__ == "__main__":
	main()
