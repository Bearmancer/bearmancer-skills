"""The check bar of dedupe_lyrics.py: `uv run selfcheck.py [name part]`.

Each case runs the script as its skill does, on a UTF-8 file, with a Windows console's code page as the default output
encoding. Exit 0 only when every case passes.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).with_name("dedupe_lyrics.py")
ENV = os.environ | {"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
CASES = []


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def call(*argv, data=None):
	done = subprocess.run([sys.executable, str(SCRIPT), *argv], input=data, capture_output=True, env=ENV, check=False)
	out, err = (b.decode("utf-8").splitlines() for b in (done.stdout, done.stderr))
	assert done.returncode == 0, err[-1:]
	return [line for line in out if line], err


def run(*lines, encoding="utf-8"):
	"""The lines printed, and those on stderr."""
	with tempfile.TemporaryDirectory() as folder:
		song = Path(folder, "गीत song.txt")
		song.write_bytes("\n".join(lines).encode(encoding))
		return call(str(song))


def same(got, want):
	assert got == want, f"got {got!r}, want {want!r}"


def all_kept(*songs):
	"""Each song is a tuple of different lyrics: every line is printed."""
	for song in songs:
		same(run(*song)[0], list(song))


def dropped(*lines):
	"""Each line is dropped, and named on stderr."""
	for line in lines:
		out, err = run("la", line)
		same(out, ["la"])
		assert any(line in note for note in err), f"{line!r} dropped without a note: {err!r}"


@case
def order_and_count():
	out, err = run("b", "", "a", "b", "  a  ", "c")
	same(out, ["b", "a", "c"])
	same(err, ["kept 3, dropped 2 repeats"])


@case
def two_different_marks_are_two_lyrics():
	all_kept(("اِس دل میں", "اُس دل میں"), ("أنتَ", "أنتِ"), ("أن", "إن"))


@case
def letters_that_only_look_marked_are_two_lyrics():
	all_kept(("یہ آم", "یہ ام"), ("й", "и"), ("мой", "мои"), ("か", "が"), ("Te amo", "Te amó"), ("ma", "má", "mà"), ("ano", "año"), ("naïve", "naive"), ("कि", "की"))


@case
def stdin_and_a_byte_order_mark():
	same(run("दिल", "दिल", encoding="utf-8-sig")[0], ["दिल"])
	same(call(data="\ufeffदिल\r\nदिल\r\n".encode())[0], ["दिल"])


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
