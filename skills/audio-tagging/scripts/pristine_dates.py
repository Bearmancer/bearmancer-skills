"""Check the DATE of Pristine Classical FLAC files against each album's page, and write approved dates.

pristine_dates.py <music folder> --work <folder> [--new dates.csv] [--only CODE ...]
	Reads only. Saves each page once in <work>/pages and writes <work>/report.csv, one row a track.
pristine_dates.py <music folder> --work <folder> --apply dates.csv
	Writes DATE and nothing else, and saves the old dates in a new <work>/undo-*.csv, which --apply takes back.

A dates file is UTF-8 CSV with the columns code, file and new_date. A blank new_date removes the tag.
"""

import argparse
import csv
import hashlib
import html
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

URL = "https://www.pristineclassical.com/products/{}"
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
TOKEN = re.compile(
	r"(?P<year>\b1[89]\d\d(?:\s*[/-]\s*\d\d?\b(?!\s*[a-z]))?)"
	r"|(?P<month>\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b)"
	r"|(?P<day>\b(?:[12]\d|3[01]|0?[1-9])(?:st|nd|rd|th)?\b)",
	re.I,
)
TRACK = re.compile(r"^(\d{1,3})[.)]?\s+\S.*\(\d+:\d\d(?::\d\d)?\)")
NOISE = re.compile(r"\d+[.:]\d+\s*(?:[ap]\.?m\.?)?|\b\d+\s*[ap]\.?m\b|\bStudio\s+(?:No\.?\s*)?\d+\b|\bMatri[^,\u2219\u00b7]*|\b(?:First issued|Issued|Transfer|Cat\b).*?(?=\brec(?:orded\b|\.)|$)", re.I)
DOTTED = re.compile(r"\b(\d\d?)\.(1[0-2]|0?[1-9])\.(1[89]\d\d)\b")
TITLE = re.compile(r'property="og:title" content="[^"]*\(([^()"]*\d{4}[^()"]*)\)')
JOINS = re.compile(r"\s*(?:,|&|/|-|\u2013|\u2014|and|or|to|of)*\s*(?:and|&|or)?\s*", re.I)


HEADING = re.compile(r"(?!DISC\b|STEREO\b|MONO\b|TOTAL\b)(?:[A-Z]\.? )*[^\W\d_a-z]{4,}(?<![a-z])\b.*[a-z]")
RECORDED = re.compile(r"(?<!\()\brec\b|record|live|broadcast|concert|studio|hall|theat|london|new york|[a-z] \d{4}", re.I)


def read_tags(path):
	with open(path, "rb") as file:
		if file.read(4) != b"fLaC":
			raise ValueError(f"{path} is not a FLAC file")
		last = False
		while not last:
			head = file.read(4)
			last, kind, size = head[0] & 128, head[0] & 127, int.from_bytes(head[1:], "big")
			if kind != 4:
				file.seek(size, 1)
				continue
			block = file.read(size)
			at = 4 + int.from_bytes(block[:4], "little")
			count = int.from_bytes(block[at : at + 4], "little")
			at += 4
			tags = {}
			for _ in range(count):
				length = int.from_bytes(block[at : at + 4], "little")
				key, _, value = block[at + 4 : at + 4 + length].decode().partition("=")
				tags.setdefault(key.upper(), value)
				at += 4 + length
			return tags
	return {}


def fetch(pages, code):
	path = pages / f"{code.lower()}.html"
	if path.exists():
		return path.read_text("utf-8", "replace")
	for wait in (1, 15, 45, 90):
		time.sleep(wait)
		try:
			with urllib.request.urlopen(urllib.request.Request(URL.format(code.lower()), headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as reply:
				data = reply.read()
			path.write_bytes(data)
			return data.decode("utf-8", "replace")
		except urllib.error.HTTPError as error:
			if error.code == 404:
				return None
		except (urllib.error.URLError, TimeoutError):
			pass
	return None


def dates_in(line):
	found = []
	line = DOTTED.sub(lambda date: f"{date[1]} {MONTHS[int(date[2]) - 1]} {date[3]}", line)
	for part in re.split(r"[:;]", NOISE.sub(" ", line)):
		days, pending, end = [], [], 0
		for token in TOKEN.finditer(part):
			kind, text = token.lastgroup, token.group()
			if days and not JOINS.fullmatch(part[end : token.start()]):
				days = []
			end = token.end()
			if kind == "day":
				days.append(int(re.match(r"\d+", text).group()))
			elif kind == "month":
				pending.append((MONTHS.index(text[:3].lower()) + 1, days))
				days = []
			else:
				year = text[:4]
				if pending and days and not pending[-1][1]:
					pending[-1] = (pending[-1][0], days)
				for month, month_days in pending:
					found += [f"{year}-{month:02}-{day:02}" for day in month_days] or [f"{year}-{month:02}"]
				if not pending:
					found.append(year)
					if len(text) > 4:
						tail = re.search(r"\d+$", text).group()
						found.append(year[: 4 - len(tail)] + tail)
				days, pending = [], []
	return [date[:4] for date in found] if re.search(r"\b(?:c|ca|circa)\b\.?\s*(?:\w+\s+)?1[89]\d\d\b", line) else found


def widen(dates):
	low, high = min(dates), max(dates)
	if low == high:
		return low
	if low[:4] != high[:4]:
		return f"{low[:4]}-{high[2:4]}" if low[:2] == high[:2] else f"{low[:4]}-{high[:4]}"
	same_month = len(low) >= 7 and low[:7] == high[:7]
	return low[:7] if same_month else low[:4]


def page_tracks(source):
	source = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", source)
	text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"(?i)<(?:br|/p|/li|/tr|/div|/h\d)[^>]*>", "\n", source)))
	lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
	numbered = [i for i, line in enumerate(lines) if TRACK.match(line)]
	if not numbered:
		return {}, [date for line in lines if len(line) < 220 and re.match(r"(?:live|studio|recorded|broadcast)", line, re.I) for date in dates_in(line)]
	end = next((i for i in range(numbered[-1], len(lines)) if lines[i].startswith("Download Artwork")), numbered[-1] + 15)
	tracks, group, notes, listed = {}, [], [], []
	offset = previous = work = 0
	heading, label = lines[numbered[0] - 1], ""
	heading = heading if HEADING.match(heading) and not re.search(r"\(\d{4}[^)]*\)$", heading) else ""
	for line in lines[numbered[0] : end]:
		if match := TRACK.match(line):
			if notes:
				assign(group, notes)
				group, notes = [], []
			number = int(match.group(1))
			if number <= previous:
				offset += previous
			previous = number
			own = HEADING.match(re.sub(r"^\d+[.)]?\s+", "", line))
			if heading or own or not tracks:
				work += 1
				work_text = line if own else heading or line
			heading = ""
			tracks[offset + number] = entry = {"number": offset + number, "title": line, "work": work, "text": plain(f"{work_text} {line}"), "dates": [], "how": ""}
			group.append(entry)
			continue
		dates = dates_in(line) if len(line) < 220 and not re.search(r"remaster|copyright|artwork|photograph|\u00a9|\u2117", line, re.I) else []
		if dates:
			listed += dates
			section = line.endswith(")") and all(len(date) == 4 for date in dates) and notes
			inline = line.split(":")[0] if ":" in line else ""
			if not section and (any(len(date) > 7 for date in dates) or RECORDED.search(line) or named(inline, group) or numbers(line)):
				notes.append((inline if named(inline, group) else label, line, dates))
		if HEADING.match(line) and all(len(date) == 4 for date in dates):
			heading = line
		label = "" if dates else line
	assign(group, notes)
	if title_years(source) - {date[:4] for entry in tracks.values() for date in entry["dates"]}:
		for entry in tracks.values():
			entry["how"] = "unclear" if entry["how"] == "direct" else entry["how"]
	return tracks, listed


def title_years(source):
	found, years = TITLE.search(source), []
	for text in re.findall(r"\d+(?![\ds])", found.group(1)) if found else []:
		if len(text) == 4 or (len(text) == 2 and years):
			years.append(text if len(text) == 4 else years[-1][:2] + text)
	return {year for year in years if "1880" < year < "1990"}


def plain(text):
	return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower())


def named(text, group):
	names = [plain(name).strip() for name in re.split(r"&|,|/|\band\b", text)]
	found = [[entry for entry in group if name and f" {name} " in f" {entry['text']} "] for name in names]
	return [entry for entries in found for entry in entries] if all(found) else []


def numbers(text):
	found = re.match(r"(?:tracks?\s*)?([\d\s,&\u2013-]+):", text, re.I)
	if not found:
		return set()
	spans = [[int(n) for n in re.findall(r"\d+", part)] for part in re.split(r"[,&]", found.group(1))]
	return {n for span in spans if span for n in range(span[0], span[-1] + 1)}


def assign(group, notes):
	exact_years = {date[:4] for _, _, dates in notes for date in dates if len(date) > 4}
	notes = [note for note in notes if any(len(date) > 4 or date not in exact_years for date in note[2])]
	works = sorted({entry["work"] for entry in group})
	if len({tuple(dates) for _, _, dates in notes}) > 1:
		marked = [numbers(line) or numbers(label) for label, line, _ in notes]
		key = None
		if all(marked) and sum(map(len, marked)) == len(set().union(*marked)):
			covered = set().union(*marked)
			if covered == {entry["number"] for entry in group}:
				key = lambda entry: entry["number"]
			elif covered == set(range(1, len(works) + 1)):
				key = lambda entry: works.index(entry["work"]) + 1
		excepted = [re.match(r"except\s+([^:]+):", line, re.I) for _, line, _ in notes]
		labelled = [named(label, group) for label, _, _ in notes]
		if key:
			chosen = [([e for e in group if key(e) in mark], "numbered") for mark in marked]
		elif len(notes) == 2 and excepted[1] and (others := named(excepted[1].group(1), group)):
			chosen = [([e for e in group if e not in others], "named"), (others, "named")]
		elif all(labelled) and sorted(e["number"] for es in labelled for e in es) == [e["number"] for e in group]:
			chosen = [(entries, "named") for entries in labelled]
		elif len(notes) == len(works):
			chosen = [([e for e in group if e["work"] == work], "in order") for work in works]
		else:
			chosen = [(group, "unclear")] * len(notes)
	else:
		shared = len(works) > 1 and len({date[:4] for _, _, dates in notes for date in dates}) > 1
		chosen = [(group, "unclear" if shared else "direct")] * len(notes)
	for (entries, how), (_, _, dates) in zip(chosen, notes):
		for entry in entries:
			entry["how"] = how
			entry["dates"] += [date for date in dates if date not in entry["dates"]]


def years(value):
	match = re.fullmatch(r"(\d{4})-(\d\d|\d{4})", value)
	if match and (len(match[2]) == 4 or int(match[2]) > 12 or int(match[2]) > int(match[1][2:])):
		return {match[1], match[1][: 4 - len(match[2])] + match[2]}
	return {value[:4]}


def compare(tag, dates, listed):
	if not dates and not listed:
		return "PAGE HAS NO DATE"
	if not tag:
		return "TAG IS BLANK"
	if dates and tag == widen(dates):
		return "MATCH"
	pool = dates or listed
	if tag in pool:
		return "ONE OF SEVERAL"
	if any(d.startswith(tag) for d in pool):
		return "PAGE IS MORE EXACT"
	if any(tag.startswith(d) for d in pool):
		return "TAG IS MORE EXACT"
	if years(tag) & {d[:4] for d in pool}:
		return "SAME YEAR, DIFFERENT DATE"
	return "DIFFERENT YEAR"


def read_dates(path):
	with open(path, encoding="utf-8-sig", newline="") as file:
		return {(row["code"], row["file"]): row["new_date"] for row in csv.DictReader(file)}


def audio_hash(path):
	with open(path, "rb") as file:
		file.seek(4)
		last = False
		while not last:
			head = file.read(4)
			last = head[0] & 128
			file.seek(int.from_bytes(head[1:], "big"), 1)
		return hashlib.file_digest(file, "sha256").hexdigest()


def apply(albums, new, undo):
	paths = {(code, path.name): path for code, files in albums.items() for path in files}
	if missing := [key for key in new if key not in paths]:
		raise SystemExit(f"{len(missing)} files not found, nothing written: {missing[:5]}")
	old = {key: read_tags(paths[key]).get("DATE", "") for key in new}
	changes = [key for key in new if new[key] != old[key]]
	with open(undo, "x", encoding="utf-8", newline="") as file:
		writer = csv.writer(file)
		writer.writerow(["code", "file", "new_date"])
		writer.writerows([*key, old[key]] for key in changes)
	for key in changes:
		path, audio = paths[key], audio_hash(paths[key])
		subprocess.run(["metaflac", "--remove-tag=DATE", *([f"--set-tag=DATE={new[key]}"] if new[key] else []), str(path)], check=True)
		if read_tags(path).get("DATE", "") != new[key] or audio_hash(path) != audio:
			raise SystemExit(f"{path} did not read back as written")
	print(f"{len(changes)} written, {len(new) - len(changes)} already right, old dates in {undo}")


def main():
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("folder", type=Path)
	parser.add_argument("--work", type=Path, required=True)
	parser.add_argument("--new", type=Path)
	parser.add_argument("--only", nargs="*")
	parser.add_argument("--apply", type=Path)
	options = parser.parse_args()
	pages = options.work / "pages"
	pages.mkdir(parents=True, exist_ok=True)
	new = read_dates(options.new) if options.new else {}

	only = {code.upper() for code in options.only or []}
	albums = defaultdict(list)
	for folder in sorted(options.folder.iterdir()):
		code = folder.name.split(" ")[0]
		if re.fullmatch(r"P[A-Z]{3}\d+", code) and (not only or code in only):
			albums[code] += sorted(folder.glob("*.flac"))
	albums = {code: files for code, files in albums.items() if files}

	if options.apply:
		return apply(albums, read_dates(options.apply), options.work / f"undo-{time.strftime('%Y%m%d-%H%M%S')}.csv")

	totals, rows = Counter(), []
	for done, (code, files) in enumerate(albums.items(), 1):
		source = fetch(pages, code)
		tracks, listed = page_tracks(source) if source else ({}, [])
		for path in files:
			tags = read_tags(path)
			number = int(re.match(r"\d+", path.name).group())
			track = tracks.get(number, {"title": "", "dates": [], "how": ""})
			tag = new.get((code, path.name), tags.get("DATE", ""))
			result = compare(tag, track["dates"], listed) if source else "NO PAGE"
			totals[result] += 1
			page = widen(track["dates"]) if track["dates"] else ""
			rows.append([code, path.name, "new" if (code, path.name) in new else "tag", tag, page, " ".join(track["dates"] or listed), track["how"], result, track["title"]])
		if done % 25 == 0:
			print(f"{done} of {len(albums)} albums", flush=True)

	with open(options.work / "report.csv", "w", encoding="utf-8", newline="") as file:
		writer = csv.writer(file)
		writer.writerow(["code", "file", "source", "date", "page_date", "page_dates_listed", "matched", "result", "page_title"])
		writer.writerows(rows)
	print(f"{len(rows)} tracks on {len(albums)} albums")
	for result, count in totals.most_common():
		print(f"{count:5}  {result}")


if __name__ == "__main__":
	main()
