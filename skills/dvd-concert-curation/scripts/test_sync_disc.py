"""Check that sync-disc.py puts back what it overwrote.

Runs with: uv run test_sync_disc.py
"""

import json
import tempfile
from pathlib import Path

from testkit import expect, finish, run

with tempfile.TemporaryDirectory() as tmp:
	library, journal = Path(tmp) / "Classical", Path(tmp) / "journal.jsonl"
	(library / "1970 - New").mkdir(parents=True)
	tags = library / "1970 - New" / "tags.json"
	tags.write_bytes(b'{"disc":"Old","titles":[]}')
	run("sync-disc.py", "apply", library, journal)
	expect("sync-disc writes the new folder", json.loads(tags.read_text(encoding="utf-8")) == {"disc": "1970 - New", "titles": []})
	run("sync-disc.py", "undo", library, journal)
	expect("sync-disc undo restores the bytes", tags.read_bytes() == b'{"disc":"Old","titles":[]}')
finish()
