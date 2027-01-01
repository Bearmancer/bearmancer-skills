"""Date the tracks of Pristine Classical FLAC files from each album's page, and write approved dates.

pristine_dates.py <music folder> --work <folder> [--only CODE ...]
	Reads only. Saves each page once in <work>/pages, and writes <work>/report.csv, one row a track,
	and <work>/changes.csv, the tracks whose DATE the page improves or contradicts.
pristine_dates.py <music folder> --work <folder> --apply <work>/changes.csv
	Writes DATE and nothing else, and saves the old dates in a new <work>/undo-*.csv, which --apply takes back.

metaflac cannot open a path over 259 characters, so each album is reached through a short temporary junction (Windows only).

A dates file is UTF-8 CSV with the columns code, file and new_date. A blank new_date removes the tag.
Every rule here reads a way of writing that many pages share. None names an album, a work or a person.
"""

import _winapi
import argparse
import ast
import csv
import hashlib
import html
import re
import subprocess
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from html.parser import HTMLParser
from pathlib import Path

URL = "https://www.pristineclassical.com/products/{}"
LOOSE = {"one of", "album"}
KEPT = {"MATCH", "TAG IS MORE EXACT", "ONE OF SEVERAL", "PAGE HAS NO DATE", "NO PAGE"}
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
DAY = r"(?:[12]\d|3[01]|0?[1-9])(?:st|nd|rd|th)?"
JOIN = r"\s*(?:,|&|/|\+|-|\u2013|\u2014|\band\b|\bor\b|\bto\b)+\s*(?:&|\band\b|\bor\b)?\s*"
DAYS = rf"{DAY}(?:{JOIN}{DAY})*"
MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
YEAR = r"(?:1[89]|20)\d\d"
DATE = re.compile(
	rf"(?P<numeric>\b(?:\d\d?(?:[./]\d\d?)?\s*(?:&|and|,)\s*)*\d\d?[./]\d\d?[./](?:{YEAR}|\d\d)\b)"
	rf"|(?P<text>\b(?:(?P<before>{DAYS})\s*)?\b(?P<month>{MONTH})\.?,?(?:\s*(?P<after>{DAYS})\b(?!\s*{MONTH}))?(?:[\s,/]*(?P<year>{YEAR})\b)?)"
	rf"|(?P<years>\b{YEAR}(?:\s*[/\u2013-]\s*(?:{YEAR}|\d\d?))?\b)",
	re.I,
)
STARRED_DAY = re.compile(rf"({DAYS})(\s*(?:&|and|,)\s*\*+\s*{DAYS}\s+)({MONTH})", re.I)
LENGTH = re.compile(r"[(\[]\s*(?:(\d+):)?(\d+):(\d\d)\s*(?:[)\]]|$)")
NUMBERED_PLACE = re.compile(r"\b(?:studios?|no|nos|room)\b\.?\s*(?:no\.?\s*)?\d+(?:\s*&\s*\d+)?\b|\b\d+[.:]\d\d\s*[ap]\.?m\b\.?|\b\d+\s*[ap]\.?m\b\.?", re.I)
PLAYED = re.compile(r"\brec\b|record|(?<!re)(?<!re-)broadcast|\blive\b|concert|perform|session", re.I)
OTHER = re.compile(r"(?<!un)issued|(?<!un)releas|(?<!un)publ|transfer|remaster|restor|photograph|re-?broadcast|edition|compos|premi", re.I)
CIRCA = re.compile(r"\b(?:c|ca|poss|possibly)\b\.?\s*$", re.I)
TRACKS = re.compile(r"\btracks?\b\s*((?:\d+|\s|,|&|-|\u2013|\band\b)+)|^((?:\d+|\s|,|&|/|-|\u2013)+):", re.I)
TALK = re.compile(r"\bradio\b|introduct|announce|applause|commentary|\bclosing\b|conclusion|\btalk\b", re.I)
STUDIO = re.compile(r"\bstudios?\b\.?\s*(?:no\.?\s*)?\d+", re.I)
UNKNOWN = re.compile(r"\bdates?\b.*\bunknown\b", re.I)
ORDINALS = re.compile(r"((?:\d+(?:st|nd|rd|th)[\s,&]*(?:and\s*)?)+)(?:mvts?|movements?)\b", re.I)
ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7}
DISC = re.compile(r"\b(?:disc|cd)\s*(\d|one|two|three|four|five|six)\b", re.I)
ORDER = ["one", "two", "three", "four", "five", "six"]
TITLE = re.compile(r'"og:title" content="[^"]*\(([^()"]*\d{4}[^()"]*)\)')
MOVEMENT = re.compile(r"^(?:\[?\d+[.)\]]*\s+)?(?:\d+(?:st|nd|rd|th)\b|[ivx]+[.:]\s|[ivx]+ [-\u2013\u2014]|finale\b|mvt|movement|var(?:iation|\.)|act\b|scene\b|part\b)|^\[?\d+[.)\]]*\s+\d+\.\s", re.I)
OWN_WORK = re.compile(r"\b[^\W\d_a-z]{4,}\b")
PLACE = re.compile(r"symphony (?:orchestra|hall)|orchest\w*", re.I)


def read_flac(path):
	with open(path, "rb") as file:
		if file.read(4) != b"fLaC":
			raise ValueError(f"{path} is not a FLAC file")
		tags, seconds, last = {}, 0, False
		while not last:
			head = file.read(4)
			last, kind, size = head[0] & 128, head[0] & 127, int.from_bytes(head[1:], "big")
			if kind not in (0, 4):
				file.seek(size, 1)
				continue
			block = file.read(size)
			if kind == 0:
				packed = int.from_bytes(block[10:18], "big")
				seconds = (packed & ((1 << 36) - 1)) / (packed >> 44)
				continue
			at = 4 + int.from_bytes(block[:4], "little")
			count = int.from_bytes(block[at : at + 4], "little")
			at += 4
			for _ in range(count):
				length = int.from_bytes(block[at : at + 4], "little")
				key, _, value = block[at + 4 : at + 4 + length].decode().partition("=")
				tags.setdefault(key.upper(), value)
				at += 4 + length
		return tags, seconds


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


class Listing(HTMLParser):
	BLOCKS = {"p", "div", "li", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6"}

	def __init__(self, section):
		super().__init__()
		self.section, self.depth, self.text, self.paragraphs = section, 0, "", []

	def handle_starttag(self, tag, attrs):
		if tag in {"div", "main"} and (self.depth or dict(attrs).get("id") == self.section):
			self.depth += 1
		if tag in self.BLOCKS:
			self.end_paragraph()
		if tag == "br":
			self.text += "\n"

	def handle_endtag(self, tag):
		if tag in self.BLOCKS:
			self.end_paragraph()
		if tag in {"div", "main"} and self.depth:
			self.depth -= 1

	def handle_data(self, data):
		if self.depth:
			self.text += data.replace("\n", " ").replace("\r", " ")

	def end_paragraph(self):
		lines = [re.sub(r"(\d) (st|nd|rd|th)\b", r"\1\2", " ".join(line.split())) for line in self.text.split("\n")]
		joined = []
		for line in filter(None, lines):
			if joined and re.match(r"(?:and|&)\s", line):
				joined[-1] += " " + line
			else:
				joined.append(line)
		if joined:
			self.paragraphs.append(joined)
		self.text = ""


def plain(text):
	return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).lower())


def words(text):
	return {word for word in plain(text).split() if len(word) > 2 or word.isdigit()} - {"the", "and", "major", "minor", "mvt", "for", "from"}


def spelled(match):
	if match["numeric"]:
		*others, last = re.split(r"\s*(?:&|and|,)\s*", match["numeric"])
		day, month, year = re.split(r"[./]", last)
		pairs = [(re.split(r"[./]", other) + [month])[:2] for other in others] + [[day, month]]
		if any(not (1 <= int(m) <= 12 and 1 <= int(d) <= 31) for d, m in pairs):
			return None
		return [f"-{int(m):02}-{int(d):02}" for d, m in pairs], year if len(year) == 4 else f"19{year}"
	if match["years"]:
		first, *rest = re.findall(r"\d+", match["years"])
		return [""], [first] + [first[: 4 - len(last)] + last for last in rest]
	month = MONTHS.index(match["month"][:3].lower()) + 1
	days = [int(day) for day in re.findall(r"\d+", f"{match['before'] or ''} {match['after'] or ''}")]
	return [f"-{month:02}-{day:02}" for day in days] or [f"-{month:02}"], match["year"]


def mentions(line):
	line = LENGTH.sub(lambda found: " " * len(found[0]), line)
	line = NUMBERED_PLACE.sub(lambda found: " " * len(found[0]), line)
	found, year = [], None
	for match in reversed(list(DATE.finditer(line))):
		read = spelled(match)
		if not read:
			continue
		parts, year_here = read
		before = line[: match.start()]
		played = max((m.end() for m in PLAYED.finditer(before)), default=-1)
		other = max((m.end() for m in OTHER.finditer(before)), default=-1)
		if isinstance(year_here, list):
			year = year_here[0]
			if played <= other:
				continue
			dates = year_here
		else:
			year = year_here or year
			if not year or other > played:
				continue
			dates = [year + part for part in parts]
		if CIRCA.search(before):
			dates = [date[:4] for date in dates]
		found.insert(0, [match.start(), match.end(), dates])
	kept = []
	for start, end, dates in found:
		loose = kept and all(len(date) == 4 for date in dates) and not re.fullmatch(JOIN + r"\**", line[kept[-1][1] : start], re.I) and not TRACKS.search(line[kept[-1][1] : start])
		if not loose:
			kept.append([start, end, dates])
	return kept


def statements(line, opening, context):
	line = STARRED_DAY.sub(r"\1 \3\2\3", line)
	found = mentions(line)
	if not found:
		return [{"dates": [], "star": "", "label": line}] if UNKNOWN.search(line) else []
	pieces = []
	for i, (start, end, dates) in enumerate(found):
		gap = line[end : found[i + 1][0] if i + 1 < len(found) else len(line)]
		lead = line[found[i - 1][1] if i else 0 : start]
		star = re.search(r"(\*+)\s*$", lead)
		item = re.search(r"\(([\d\s/,&-]+)\)\s*$", lead)
		note = re.match(r"\s*\(([^)]*)\)", gap)
		pieces.append({"dates": dates, "star": star[1] if star else "", "note": note[1] if note else "", "item": f"{item[1]}:" if item else "", "lead": lead})
	if numbers(pieces[0]["lead"]) and sum(bool(numbers(piece["lead"])) for piece in pieces) > 1:
		return [piece | {"label": piece["lead"]} for piece in pieces]
	if len(pieces) > 1 and (any(p["note"] for p in pieces) or any(p["star"] or p["item"] for p in pieces) or ";" in line):
		for piece in pieces:
			piece["label"] = piece["item"] or piece["note"] or (piece["lead"].split(";")[-1] if ";" in line else "")
		return pieces
	dates = [date for piece in pieces for date in piece["dates"]]
	text = line[: found[0][0]] + " " + line[found[-1][1] :]
	return [{"dates": dates, "star": "", "label": text, "nearest": " ".join(context[-1:]), "above": " ".join([opening, *context[-3:]])}]


def numbers(text):
	found = TRACKS.search(text)
	spans = [[int(n) for n in re.findall(r"\d+", part)] for part in re.split(r",|&|/|\band\b", found[1] or found[2] or "")] if found else []
	return {n for span in spans if span for n in range(span[0], span[-1] + 1)}


def disc_number(found):
	return int(found[1]) if found[1].isdigit() else ORDER.index(found[1].lower()) + 1


def covers(wide, narrow):
	return any(date.startswith(wide) for date in narrow)


def distinct(notes, everything):
	kept = []
	for note in notes:
		others = {date for other in everything if other is not note for date in other["dates"]}
		summary = others and all(covers(date, others) for date in note["dates"]) and (len(set(note["dates"])) > 1 or any(date not in others for date in note["dates"]))
		if not summary or not note["dates"]:
			kept.append(note)
	return kept or notes


def give(tracks, notes, how):
	how = how if any(note["dates"] for note in notes) else "unknown"
	if len({track["work"] for track in tracks}) > 1 and len({date[:4] for note in notes for date in note["dates"]}) > 1:
		how = "one of"
	for track in tracks:
		if notes and not track["dates"] and track["how"] != "unknown":
			track["dates"], track["how"] = [date for note in notes for date in note["dates"]], how


def settle(tracks, notes, everything, dated=()):
	tracks = [track for track in tracks if not track["dates"]]
	notes = distinct(notes, everything)
	if not tracks or not notes:
		return
	works = []
	for track in tracks:
		if not works or works[-1][0]["work"] != track["work"]:
			works.append([])
		works[-1].append(track)
	left, loose = list(tracks), []
	for note in notes:
		label = note["label"] + " " + note.get("above", "")
		marked = numbers(note["label"]) or numbers(note.get("above", ""))
		disc = DISC.search(label)
		if disc and any(t["disc"] == disc_number(disc) for t in tracks):
			give([t for t in tracks if t["disc"] == disc_number(disc)], [note], "disc")
		elif marked:
			chosen = [t for t in tracks if t["number"] in marked]
			if len(notes) > 1 and max(marked) <= len(works) and not re.search(r"\btrack", label, re.I):
				chosen = [t for n in marked for t in works[n - 1]]
			same = [other for other in notes if (numbers(other["label"]) or numbers(other.get("above", ""))) == marked]
			give(chosen, same, "numbered" if len(same) == 1 else "one of")
		elif len(notes) > 1 and (found := ORDINALS.search(label)) and any(t["movement"] in {int(n) for n in re.findall(r"\d+", found[1])} for t in tracks):
			give([t for t in tracks if t["movement"] in {int(n) for n in re.findall(r"\d+", found[1])}], [note], "numbered")
		elif note["star"] and any(starred(t, note["star"]) for t in tracks):
			give([t for t in tracks if starred(t, note["star"])], [note], "starred")
		else:
			loose.append(note)
	for track in tracks:
		stated = set(re.findall(r"\((1[89]\d\d)\)", track["title"]))
		matching = [note for note in loose if stated & {date[:4] for date in note["dates"]}]
		if len(loose) > 1 and len(matching) == 1:
			give([track], matching, "named")
	left = [t for t in tracks if not t["dates"]]
	if not left or not loose:
		return
	if len({tuple(note["dates"]) for note in loose}) == 1:
		name = plain(loose[0].get("nearest") or "").strip()
		alone = name and sum(name == plain(note.get("nearest") or "").strip() for note in everything) == 1
		claimed = [t for t in dated if alone and name in plain(t["heading"]) and t["how"] == "shared" and t["dates"] != loose[0]["dates"]]
		if not claimed or any(name in plain(t["heading"]) for t in left):
			return give(left, loose[:1], "shared")
		both = [*loose[:1], {"dates": claimed[0]["dates"]}]
		for track in claimed:
			track["dates"] = []
		return give([*left, *claimed], both, "one of")
	choices = []
	for source in ("label", "nearest", "above"):
		named = [pointed(note.get(source) or "", left) for note in loose]
		rest = [note for note, scores in zip(loose, named) if not scores]
		if len(rest) > (source == "label"):
			continue
		if not rest:
			named = [pointed(note.get(source) or "", left, False) for note in loose]
		owners = []
		for track in left:
			best = max(scores.get(track["id"], (0, 0)) for scores in named)
			owners.append([note for note, scores in zip(loose, named) if scores.get(track["id"]) == best] or rest or loose)
		choices.append(owners)
	if choices:
		for track, notes in zip(left, min(choices, key=lambda owners: sum(len(notes) for notes in owners))):
			give([track], notes, "named" if len(notes) == 1 else "one of")
		return
	blocks = [work for work in works if any(not t["dates"] for t in work) and not all(TALK.search(t["title"]) for t in work)]
	if len(blocks) == len(loose):
		for work, note in zip(blocks, loose):
			give(work, [note], "in order")
		return
	give(left, loose, "one of")


def pointed(label, tracks, best_only=True):
	common = set.intersection(*(t["words"] for t in tracks))
	chosen = {}
	for part in re.split(r",|;|&|\band\b", PLACE.sub(" ", STUDIO.sub(" ", label))):
		want = words(part) - common
		names = {word for word in want if not word.isdigit()}
		scores = [(len(names & t["words"]), len(want & t["words"])) for t in tracks]
		if max(scores)[0]:
			for track, score in zip(tracks, scores):
				if score == max(scores) or (score[0] and not best_only):
					chosen[track["id"]] = max(score, chosen.get(track["id"], score))
	return chosen


def starred(track, star):
	return re.search(rf"(?<!\*){re.escape(star)}(?!\*)", track["title"] + " " + track["heading"]) or any(name <= words(track["title"]) for name in track["stars"].get(star, []))


def read_page(source):
	found = re.search(r'"og:title" content="([^"]*)"', source)
	title = words(html.unescape(found[1])) if found else set()
	said = []
	for section in ("tab2", "MainContent"):
		listing = Listing(section)
		listing.feed(source)
		listing.end_paragraph()
		tracks, found = read_listing(listing.paragraphs, title)
		said = said or found
		if tracks:
			break
	found = TITLE.search(source)
	years = [{"dates": [date for match in DATE.finditer(found[1]) if match["years"] for date in spelled(match)[1]]}] if found else []
	return tracks, distinct(said, said) if said else years


def is_track(line):
	return LENGTH.search(line) and not re.match(r"(?:total\b|duration\b|disc\b|cd ?\d)", line, re.I)


def read_listing(paragraphs, title):
	tracks, waiting, notes, ahead, everything = [], [], [], [], []
	work, disc, carried = 0, 0, ""
	heading, single, context = "", False, []
	stars = {}
	for line in (line for lines in paragraphs for line in lines if not is_track(line)):
		if (found := re.match(r"(\*+)[^*]+$|[^*]+?(\*+)$", line)) and words(line):
			stars.setdefault(found[1] or found[2], []).append(words(line))
	for lines in paragraphs:
		for line in lines:
			if (found := DISC.match(line)) and not mentions(line):
				disc = disc_number(found)
		places = [i for i, line in enumerate(lines) if is_track(line)]
		said = {}
		lead = ""
		for i, line in enumerate(lines):
			if i not in places:
				said[i] = statements(line, lead, context)
				if not said[i] and numbers(line) and (line.endswith(":") or re.search(r"\btracks?\b", line, re.I)):
					lead = line
			context = [] if i in places or said[i] else context + [line]
		everything += [note for found in said.values() for note in found]
		if not places:
			dated = [note for found in said.values() for note in found]
			if not dated:
				if not DISC.match(lines[-1]) and not (lines is paragraphs[0] and words(lines[-1]) <= title):
					carried = f"{carried} {lines[-1]}"
				continue
			if lines[max(i for i, found in said.items() if found)].endswith(":") or not waiting:
				if any(len(date) > 4 for note in dated for date in note["dates"]):
					settle(waiting, notes, everything, [t for t in tracks if t["dates"]])
					waiting, notes, ahead = [], [], dated
				continue
			notes += dated
			continue
		if notes:
			settle(waiting, notes, everything, [t for t in tracks if t["dates"]])
			waiting, notes = [], []
		above = " ".join(line for line in lines[: places[0]] if not DISC.match(line)) or carried
		named, carried = bool(above) or single, ""
		if above or not (single or MOVEMENT.match(lines[places[0]])):
			heading = above
			work += 1
		first = [note for i in range(places[0]) for note in said[i] if any(len(date) > 4 for date in note["dates"]) or re.search(r"\brec", lines[i], re.I)]
		if first and lines[places[0] - 1].endswith(":"):
			ahead = first
		batch = []
		for i, line in enumerate(lines):
			if i in places:
				if batch and any(said[j] for j in range(places[0], i) if j not in places):
					under(batch, waiting, [note for j in range(places[0], i) if j not in places and j > last for note in said[j]], everything)
					if all(track["dates"] for track in batch):
						batch = []
				if not named and batch and not MOVEMENT.match(line):
					work += 1
				last = i
				number = re.match(r"\[?(\d{1,3})\b(?!st|nd|rd|th)", line)
				length = LENGTH.search(line)
				hours, minutes, seconds = (int(part or 0) for part in length.groups())
				own = [date for _, _, dates in mentions(line) for date in dates if len(date) > 4]
				several = re.match(r"(\d+)\s*[-\u2013]\s*(\d+)[.:\s]", line)
				name = re.sub(r"^\[?\d+[.)\]]*\s", "", line[: length.start()])
				step = re.match(r"(\d+)(?:st|nd|rd|th)\b|(I{1,3}|IV|VI{0,2})\b", name)
				own_work = MOVEMENT.match(lines[places[0]]) and not MOVEMENT.match(line) and OWN_WORK.search(line)
				for member in range(int(several[1]), int(several[2]) + 1) if several else [int(number[1]) if number else 0]:
					track = {"id": len(tracks), "number": member, "title": line, "heading": "" if own_work else heading, "work": work, "disc": disc, "seconds": 0 if several else hours * 3600 + minutes * 60 + seconds, "dates": own, "how": "track" if own else "", "ahead": first or ahead, "words": words(name if own_work and not TALK.search(line) else heading + " " + name), "movement": (int(step[1]) if step[1] else ROMAN[step[2]]) if step else 0, "stars": stars}
					tracks.append(track)
					batch.append(track)
			elif i > places[0] and not said[i] and i + 1 in places:
				heading, named = line, True
				work += 1
		single = named and len(places) == 1
		coming = [note for j in range(last + 1, len(lines)) if j == len(lines) - 1 and lines[j].endswith(":") for note in said[j]]
		under(batch, waiting, [note for j in range(last + 1, len(lines)) for note in said[j] if note not in coming], everything)
		ahead = coming or ahead
		waiting += [track for track in batch if not track["dates"]]
	settle(waiting, notes, everything, [t for t in tracks if t["dates"]])
	for track in tracks:
		if not track["dates"] and track["ahead"]:
			give([track], track["ahead"], "above")
	for track in tracks:
		if not track["dates"] and track["how"] != "unknown":
			siblings = [other for other in tracks if other["work"] == track["work"] and other["how"] not in ("", "same work") and other["dates"]]
			give([track], [{"dates": sorted({date for other in siblings for date in other["dates"]})}] if siblings else [], "same work")
	return tracks, everything


def under(batch, waiting, notes, everything):
	if not notes:
		return
	same = [track for track in waiting if track["work"] == batch[0]["work"]]
	settle(same + batch, notes, everything)
	waiting[:] = [track for track in waiting if not track["dates"]]


def resolve(files, tracks, said):
	paired = pair(files, tracks)
	rows = [dict(paired[f]) if f in paired else {"dates": [], "how": "", "title": ""} for f in range(len(files))]
	used = {date for track in tracks for date in track["dates"]}
	given = [row["dates"] for row in rows]
	stated = [date for note in said for date in note["dates"]]
	for f, row in enumerate(rows):
		if row["dates"] or row["how"] == "unknown":
			continue
		before = next((given[g] for g in range(f - 1, -1, -1) if given[g]), [])
		after = next((given[g] for g in range(f + 1, len(rows)) if given[g]), [])
		near = before + after if TALK.search(files[f][0]) else []
		row["dates"] = near or [date for date in stated if date not in used] or stated
		row["how"] = "near" if near else "album" if row["dates"] else ""
	return rows


def pair(files, tracks):
	scores = []
	for f, (name, seconds) in enumerate(files):
		mine, number = words(name), int(re.match(r"\d+", name)[0])
		for t, track in enumerate(tracks):
			apart = abs(seconds - track["seconds"])
			same = len(mine & track["words"]) / max(1, min(len(mine), len(track["words"])))
			score = (1 if apart <= 2 else 0.6 if apart <= 8 else 0) + same + (0.3 if number == track["id"] + 1 else 0)
			if score >= 0.9:
				scores.append((score, -abs(f - t), f, t))
	paired, taken = {}, set()
	for _, _, f, t in sorted(scores, reverse=True):
		if f not in paired and t not in taken:
			paired[f] = tracks[t]
			taken.add(t)
	for f, (name, _) in enumerate(files):
		t = int(re.match(r"\d+", name)[0]) - 1
		if f not in paired and t < len(tracks) and t not in taken:
			paired[f] = tracks[t]
			taken.add(t)
	return paired


def widen(dates):
	low, high = min(dates), max(dates)
	if low == high:
		return low
	if low[:4] != high[:4]:
		return f"{low[:4]}-{high[2:4]}" if low[:2] == high[:2] else f"{low[:4]}-{high[:4]}"
	same_month = len(low) >= 7 and low[:7] == high[:7]
	return low[:7] if same_month else low[:4]


def years(value):
	match = re.fullmatch(r"(\d{4})-(\d\d|\d{4})", value)
	if match and (len(match[2]) == 4 or int(match[2]) > 12 or int(match[2]) > int(match[1][2:])):
		return {match[1], match[1][: 4 - len(match[2])] + match[2]}
	return {value[:4]}


def compare(tag, page, dates, how):
	if not page:
		return "PAGE HAS NO DATE"
	if tag == page:
		return "MATCH"
	if not tag:
		return "TAG IS BLANK"
	if tag.startswith(page) and years(tag) == years(page):
		return "TAG IS MORE EXACT"
	same_year = years(tag) & {date[:4] for date in dates}
	if same_year and how in LOOSE:
		return "ONE OF SEVERAL"
	if page.startswith(tag):
		return "PAGE IS MORE EXACT"
	return "SAME YEAR, DIFFERENT DATE" if same_year else "DIFFERENT YEAR"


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
	old = {key: read_flac(paths[key])[0].get("DATE", "") for key in new}
	changes = [key for key in new if new[key] != old[key]]
	with open(undo, "x", encoding="utf-8", newline="") as file:
		writer = csv.writer(file)
		writer.writerow(["code", "file", "new_date"])
		writer.writerows([*key, old[key]] for key in changes)
	for key in changes:
		path, audio = paths[key], audio_hash(paths[key])
		with tempfile.TemporaryDirectory() as short:
			album = Path(short, "a")
			_winapi.CreateJunction(str(path.parent), str(album))
			try:
				subprocess.run(["metaflac", "--remove-tag=DATE", *([f"--set-tag=DATE={new[key]}"] if new[key] else []), str(album / path.name)], check=True)
			finally:
				album.rmdir()
		if read_flac(path)[0].get("DATE", "") != new[key] or audio_hash(path) != audio:
			raise SystemExit(f"{path} did not read back as written")
	print(f"{len(changes)} written, {len(new) - len(changes)} already right, old dates in {undo}")


def rare_rules(sources):
	rules = set()
	for call in ast.walk(ast.parse(Path(__file__).read_text("utf-8"))):
		if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute) and getattr(call.func.value, "id", "") == "re" and call.args:
			for part in ast.walk(call.args[0]):
				if isinstance(part, ast.Constant) and isinstance(part.value, str):
					rules |= set(re.findall(r"[a-z]{4,}", re.sub(r"\\.|\?P<\w+>", " ", part.value)))
	return sorted(rule for rule in rules if sum(rule in source for source in sources) < 3)


def main():
	parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
	parser.add_argument("folder", type=Path)
	parser.add_argument("--work", type=Path, required=True)
	parser.add_argument("--only", nargs="*")
	parser.add_argument("--apply", type=Path)
	options = parser.parse_args()
	pages = options.work / "pages"
	pages.mkdir(parents=True, exist_ok=True)
	only = {code.upper() for code in options.only or []}
	albums = defaultdict(list)
	for folder in sorted(options.folder.iterdir()):
		code = folder.name.split(" ")[0]
		if re.fullmatch(r"P[A-Z]{3}\d+", code) and (not only or code in only):
			albums[code] += sorted(folder.glob("*.flac"))
	albums = {code: files for code, files in albums.items() if files}

	if options.apply:
		return apply(albums, read_dates(options.apply), options.work / f"undo-{time.strftime('%Y%m%d-%H%M%S')}.csv")

	totals, rows, changes, sources = Counter(), [], [], []
	for done, (code, files) in enumerate(albums.items(), 1):
		source = fetch(pages, code)
		if source:
			sources.append(re.sub(r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", source))
		read = [read_flac(path) for path in files]
		found = resolve([(path.name, seconds) for path, (_, seconds) in zip(files, read)], *read_page(source or ""))
		for path, (tags, _), track in zip(files, read, found):
			tag, page = tags.get("DATE", ""), widen(track["dates"]) if track["dates"] else ""
			result = compare(tag, page, track["dates"], track["how"]) if source else "NO PAGE"
			totals[result] += 1
			rows.append([code, path.name, tag, page, track["how"], result, track["title"], " ".join(track["dates"])])
			if result not in KEPT:
				changes.append([code, path.name, page, tag, track["how"], result])
		if done % 25 == 0:
			print(f"{done} of {len(albums)} albums", flush=True)

	for name, columns, lines in (
		("report.csv", ["code", "file", "date", "page_date", "matched", "result", "page_title", "page_dates"], rows),
		("changes.csv", ["code", "file", "new_date", "old_date", "matched", "result"], changes),
	):
		with open(options.work / name, "w", encoding="utf-8", newline="") as file:
			writer = csv.writer(file)
			writer.writerow(columns)
			writer.writerows(lines)
	print(f"{len(rows)} tracks on {len(albums)} albums, {len(changes)} to change")
	for result, count in totals.most_common():
		print(f"{count:5}  {result}")
	if len(sources) >= 100 and (rare := rare_rules(sources)):
		raise SystemExit(f"Rule words that fewer than 3 pages hold as an ordinary word, delete them: {', '.join(rare)}")


if __name__ == "__main__":
	main()
