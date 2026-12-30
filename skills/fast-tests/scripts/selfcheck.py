"""The check bar of bench.py and spy.py: `uv run selfcheck.py [name part]`, after `uv pip install pytest pytest-xdist`.

Each case writes a small suite and benchmarks it as the skill does. Exit 0 only when every case passes.
"""

import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BENCH = Path(__file__).with_name("bench.py")
ENV = os.environ | {"PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}
CASES = []


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def bench(files, *argv, rc=0, env=None, start=(str(BENCH),)):
	"""What bench.py prints for a suite of these files (name: text)."""
	with tempfile.TemporaryDirectory(prefix="bench check ", ignore_cleanup_errors=True) as folder:
		for name, text in files.items():
			Path(folder, name).parent.mkdir(parents=True, exist_ok=True)
			Path(folder, name).write_text(text, encoding="utf-8")
		done = subprocess.run([sys.executable, *start, folder, *argv], capture_output=True, env=ENV | (env or {}), check=False)
	out, err = done.stdout.decode("utf-8").replace("\r\n", "\n"), done.stderr.decode("utf-8", "replace")
	assert done.returncode == rc, f"exit {done.returncode}, want {rc}\n{out[-600:]}\n{err[-600:]}"
	return out


def row(out, test):
	"""The slowest-tests row of a test: seconds, setup, child, sleep, spawns."""
	found = re.search(rf"^ *([\d.]+) +([\d.]+) +([\d.]+) +([\d.]+) +(\d+)  \S*::{test}$", out, re.MULTILINE)
	assert found, f"no row for {test}\n{out[-1500:]}"
	return dict(zip(("seconds", "setup", "child", "sleep", "spawns"), map(float, found.groups()), strict=True))


def has(out, *parts):
	for part in parts:
		assert part in out, f"{part!r} not in\n{out[-1500:]}"


SERIAL = "--no-xdist"
HEAD = "import asyncio, os, subprocess, sys, threading, time\nPY = [sys.executable, '-c', 'pass']\nNAP = [sys.executable, '-c', 'import time; time.sleep(1)']\n"


@case
def every_way_to_start_a_child_is_counted_and_timed():
	out = bench(
		{
			"test_ways.py": HEAD
			+ """
def test_run(): subprocess.run(NAP)
def test_call(): subprocess.call(NAP)
def test_check_call(): subprocess.check_call(NAP)
def test_check_output(): subprocess.check_output(NAP)
def test_wait():
	child = subprocess.Popen(NAP)
	child.wait(timeout=9)
def test_with():
	with subprocess.Popen(NAP): pass
def test_system(): os.system(subprocess.list2cmdline(NAP) if os.name == "nt" else "sleep 1")
"""
		},
		SERIAL,
	)
	for test in ("run", "call", "check_call", "check_output", "wait", "with", "system"):
		got = row(out, f"test_{test}")
		assert got["spawns"] == 1 and 0.9 < got["child"] <= got["seconds"] + 0.02 and got["sleep"] == 0, f"{test}: {got}"


@case
def a_failed_run_says_why_and_gives_no_time():
	out = bench({"test_a.py": "import time\ndef test_red(): assert 0, 'the reason'\ndef test_green(): pass\n"}, "--workers", "2", rc=1)
	has(out, "serial run: FAILED, exit 1", "xdist run, -n 2: FAILED", "test_a.py::test_red", "the reason")
	assert "slowest tests" not in out
	has(bench({"test_a.py": "import nothing_here\n"}, SERIAL, rc=1), "collection: FAILED", "ERROR test_a.py")
	has(bench({}, SERIAL, rc=1), "collection: FAILED, exit 5", "no tests")


@case
def a_run_that_does_not_end_is_failed_and_ended():
	with tempfile.TemporaryDirectory(prefix="bench check ", ignore_cleanup_errors=True) as folder:
		beat = Path(folder, "beat")
		suite = {"test_a.py": f"import pathlib, time\ndef test_a():\n\tfor i in range(1200):\n\t\tpathlib.Path({str(beat)!r}).write_text(str(i))\n\t\ttime.sleep(0.25)\n"}
		code = f"import sys; sys.path.insert(0, {str(BENCH.parent)!r}); import bench; bench.RUN_TIMEOUT = 20; sys.exit(bench.main())"
		start = time.monotonic()
		has(bench(suite, SERIAL, rc=1, start=("-c", code)), "serial run: FAILED, no end after 20 s")
		assert time.monotonic() - start < 120, "bench waited for the suite"
		last = beat.read_text()
		time.sleep(1.5)
		assert beat.read_text() == last, "the suite still runs"


@case
def nothing_is_left_in_the_suite():
	with tempfile.TemporaryDirectory(prefix="bench check ", ignore_cleanup_errors=True) as folder:
		Path(folder, "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
		done = subprocess.run([sys.executable, str(BENCH), folder, "--workers", "2"], capture_output=True, env=ENV, check=False)
		assert done.returncode == 0, done.stdout
		same = sorted(p.name for p in Path(folder).iterdir())
		assert same in (["__pycache__", "test_a.py"], ["test_a.py"]), same


def verdict(fn):
	try:
		fn()
		return ""
	except Exception as e:  # noqa: BLE001 - a case fails on any error
		return f"{type(e).__name__}: {str(e)[:2500]}"


sys.stdout.reconfigure(encoding="utf-8")
chosen = [c for c in CASES if "".join(sys.argv[1:2]) in c[0]]
with concurrent.futures.ThreadPoolExecutor(4) as pool:
	verdicts = list(pool.map(verdict, [fn for _, fn in chosen]))
failed = [f"{name}: {why}" for (name, _), why in zip(chosen, verdicts, strict=True) if why]
print(*(f"FAIL {line}" for line in failed), f"{len(chosen) - len(failed)} of {len(chosen)} passed", sep="\n")
raise SystemExit(bool(failed) or not chosen)
