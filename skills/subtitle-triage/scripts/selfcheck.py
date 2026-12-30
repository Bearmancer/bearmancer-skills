"""The check bar of fit.py: `uv run selfcheck.py [name part]`. Needs ffmpeg and ffprobe on PATH, and no library.

The videos and subtitles are made up in a temporary folder.
"""

import itertools
import random
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

sys.dont_write_bytecode = True
import fit

WORLD = tempfile.TemporaryDirectory(prefix="fit check é ", ignore_cleanup_errors=True)
ROOT = Path(WORLD.name).resolve()
RUNTIME = 1320
CASES = []


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def new(name):
	return ROOT / f"{len(list(ROOT.iterdir()))} {name}"


def talk(seed, runtime=RUNTIME, on_screen=0.75):
	"""Made-up dialogue as cues: lines of made-up words, with one of a few names in every third line."""
	rng = random.Random(seed)
	vocabulary = ["".join(rng.choices("abdegiklmnoprstu", k=rng.randint(2, 7))) for _ in range(900)]
	cues, at = [], 2.0
	while at < runtime - 6:
		length = rng.uniform(1.2, 3.8)
		line = rng.choices(vocabulary, k=rng.randint(3, 9))
		if rng.random() < 0.35:
			line.insert(rng.randint(1, len(line)), rng.choice(["Bruce", "Selina", "Gotham", "1987"]))
		cues.append((at, at + length, " ".join(line).capitalize() if line[0].islower() and not any(w[0].isupper() for w in line) else " ".join(line)))
		at += length / on_screen * rng.uniform(0.8, 1.2)
	return cues


def moved(cues, by=0.0, speed=1.0, jitter=0.0):
	rng = random.Random(1)
	return [(s * speed + by + rng.uniform(-jitter, jitter), e * speed + by + rng.uniform(-jitter, jitter), t) for s, e, t in cues]


def clock(t):
	ms = round(max(t, 0) * 1000)
	return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def srt(cues, name="sub.srt", encoding="utf-8", newline="\n"):
	path = new(name)
	text = "\n".join(f"{i}\n{clock(s)} --> {clock(e)}\n{t}\n" for i, (s, e, t) in enumerate(cues, 1))
	path.write_bytes(text.replace("\n", newline).encode(encoding))
	return path


def ffmpeg(*args):
	subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True, stdin=subprocess.DEVNULL)


def video(*tracks, audio=(), runtime=RUNTIME):
	"""An MKV of `runtime` seconds. Tracks: (SRT, language, title or None). Audio: (Hz, language, seconds of delay)."""
	path = new("video.mkv")
	inputs = ["-f", "lavfi", "-i", f"color=s=16x16:r=1:d={runtime}"]
	outputs = ["-map", "0:v"]
	for i, (hz, lang, delay) in enumerate(audio):
		inputs += ["-itsoffset", delay, "-f", "lavfi", "-i", f"sine=f={hz}:r=8000:d={runtime - delay}"]
		outputs += ["-map", f"{i + 1}:a", *([f"-metadata:s:a:{i}", f"language={lang}"] if lang else [])]
	for i, (file, lang, title) in enumerate(tracks):
		inputs += ["-i", file]
		outputs += ["-map", f"{i + 1 + len(audio)}:s", *([f"-metadata:s:s:{i}", f"language={lang}"] if lang else []), *([f"-metadata:s:s:{i}", f"title={title}"] if title else [])]
	ffmpeg(*inputs, *outputs, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "pcm_s16le", "-c:s", "srt", path)
	return path


def measured(cues, reference, runtime=RUNTIME, **options):
	found = fit.measure([fit.Cue(*c) for c in sorted(cues)], [fit.Cue(*c) for c in reference], runtime, **options)
	return found, [name for name, held in fit.tests(found).items() if not held], fit.reading(found)


SPOKEN = talk(1)
FOREIGN = [(s, e, " ".join(re.sub(r"^[a-z]+$", lambda m: m[0][::-1] + "x", w) for w in t.split())) for s, e, t in SPOKEN]


@case
def a_fitting_file_is_good():
	found, failed, _ = measured(moved(SPOKEN, 0.2, jitter=0.15), SPOKEN)
	assert not failed and abs(found.drift - 0.2) < 0.1 and found.speed == 1, found


@case
def a_late_file_is_caught_and_its_offset_named():
	for late in (15, 2.5, -8, 70):
		found, failed, story = measured(moved(SPOKEN, late), SPOKEN)
		assert set(failed) == {"cosine", "drift"} | ({"anchors"} if abs(late) > 5 else set()) and abs(found.late - late) < 0.11 and abs(found.drift - late) < 0.2, (late, found)
		assert found.realigned > 0.9 and ("late" if late > 0 else "early") in story, (story, found)
	_, _, story = measured(moved(SPOKEN, 200), SPOKEN)
	assert "200 s late" in story and "--max-offset" in story, story
	assert measured(moved(SPOKEN, 200), SPOKEN, reach=250.0)[0].realigned > 0.9


@case
def a_jump_part_way_is_never_good():
	for share, jump, by in itertools.product((0.3, 0.6, 0.8), (6, 30, -10), (0, 0.3)):
		for spoken, translated in ((SPOKEN, False), (FOREIGN, True)):
			found, failed, story = measured([(s + by + (jump if s > share * RUNTIME else 0), e + by + (jump if s > share * RUNTIME else 0), t) for s, e, t in spoken], SPOKEN, translated=translated)
			assert "drift" in failed and "another cut" in story, (share, jump, story, found)


@case
def another_video_is_not_a_late_one():
	trailer = [c for c in talk(2) if c[1] < 172]
	found, failed, story = measured(trailer, SPOKEN)
	assert failed == ["coverage", "cosine", "anchors", "drift"] and found.coverage < 0.15 and found.anchors < 0.1 and "another video" in story, (found, story)
	found, failed, story = measured(talk(3), SPOKEN)
	assert "coverage" not in failed and {"cosine", "anchors", "drift"} <= set(failed) and "another video" in story, (found, story)


@case
def too_few_anchors_pass_nothing():
	found, failed, story = measured([(s, e, "la la") for s, e, _ in SPOKEN], SPOKEN)
	assert found.anchors is None and found.drift is None and failed == ["anchors", "drift"] and not story, (found, story)


def verdict(fn):
	try:
		fn()
		return ""
	except Exception as error:  # noqa: BLE001 - a case fails on any error
		return f"{type(error).__name__}: {str(error)[:2500]}"


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	chosen = [c for c in CASES if "".join(sys.argv[1:2]) in c[0]]
	failed = [f"{name}: {why}" for name, fn in chosen if (why := verdict(fn))]
	print(*(f"FAIL {line}" for line in failed), f"{len(chosen) - len(failed)} of {len(chosen)} passed", sep="\n")
	raise SystemExit(bool(failed) or not chosen)
