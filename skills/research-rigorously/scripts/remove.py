"""`rr remove`: a topic's pages leave the site by pull request, and its run state goes once they are gone."""

import re
import secrets
import shutil
import time
from pathlib import Path

from . import cli, site, workspace
from .publish import GitPublisher, PublishError, default_live_fetch, topic_lock

HREF = re.compile(r'href="([^"]*)"')


def resolve_footprint(site_root, topic):
	"""The topic's published files: single pages, verify cards, the course's files."""
	found = []
	for mode in site.SINGLE_MODES:
		path = site.single_path(site_root, mode, topic)
		if path.is_file():
			found.append(path)
	answers = site_root / "answers"
	if answers.is_dir():
		pattern = re.compile(rf"verify-{re.escape(topic)}-\d{{4}}-\d{{2}}-\d{{2}}\.html")
		found.extend(p for p in sorted(answers.iterdir()) if p.is_file() and pattern.fullmatch(p.name))
	course = site_root / topic
	if course.is_dir():
		found.extend(sorted(p for p in course.rglob("*") if p.is_file()))
	return found


def _link_tokens(topic):
	return [
		f"answer-{topic}.html",
		f"rules-{topic}.html",
		f"recommend-{topic}.html",
		f"verify-{topic}-",
		f"{topic}/",
	]


def find_references(site_root, topic, removal, skip_root=None):
	tokens = _link_tokens(topic)
	hits = []
	for path in sorted(site_root.rglob("*.html")):
		if path.relative_to(site_root).as_posix() == "index.html":
			continue
		if skip_root is not None and (path == skip_root or skip_root in path.parents):
			continue
		if path in removal:
			continue
		try:
			text = path.read_text(encoding="utf-8", errors="replace")
		except OSError:
			continue
		rel = path.relative_to(site_root).as_posix()
		for match in HREF.finditer(text):
			href = match.group(1)
			if any(token in href for token in tokens):
				hits.append(f"{rel}: {href}")
	return hits


def main(
	site_root,
	topic,
	*,
	site_url,
	dry_run=False,
	force=False,
	state_root=None,
	fetch=None,
	sleep=time.sleep,
):
	layout = workspace.Layout(state_root, topic)
	with topic_lock(layout):
		return _remove(Path(site_root), layout, site_url, dry_run, force, fetch, sleep)


def _remove(site_root, layout, site_url, dry_run, force, fetch, sleep):
	topic, marker, again = layout.topic, layout.removing, "the same rr remove command again"

	def footprint(root):
		return [p.relative_to(root).as_posix() for p in resolve_footprint(root, topic)]

	try:
		publisher = GitPublisher(site_root, layout.state_root)
		branch = workspace.read_json(marker, {}).get("branch")
		if branch and not dry_run:
			state, sha = publisher.follow(branch, fetch or default_live_fetch, site_url.rstrip("/"), sleep, again)
			if state == "live":
				print("removed:")
				for rel in publisher.changed(sha)[1]:
					print(f"  {rel}")
				shutil.rmtree(layout.root, ignore_errors=True)
				marker.unlink()
				return cli.DONE
			if state in ("closed", "undone"):
				marker.unlink()
			if state != "none":
				return cli.WAITING if state == "open" else cli.FAILED
		with publisher.tree() as root:
			if why := site.reserved(root, topic):
				raise PublishError(why)
			rels = footprint(root)
			hits = find_references(root, topic, [root / rel for rel in rels], skip_root=root / topic)
		if not rels:
			raise PublishError(f"no published footprint for topic {topic!r}; nothing to remove")
		if dry_run:
			print(f"would remove {len(rels)} path(s) for topic {topic}:")
			for rel in rels:
				print(f"  {rel}")
			if layout.root.exists():
				print(f"  {layout.root} (run state)")
		if hits:
			print(f"{len(hits)} inbound reference(s) to {topic}{'' if force else ' block removal without --force'}:")
			for hit in hits:
				print(f"  {hit}")
		if dry_run:
			print("dry run: nothing changed")
			return cli.DONE
		if hits and not force:
			return cli.FAILED
		branch = branch or f"rr/remove-{topic}-{secrets.token_hex(3)}"
		workspace.write_json(marker, {"branch": branch})
		url = publisher.propose(branch, f"Remove {topic}", "After the merge, `rr remove` run again tests that the pages are gone.", lambda root: dict.fromkeys(footprint(root)))
	except (PublishError, OSError) as exc:
		print(f"error: remove failed: {exc}")
		return cli.FAILED
	print(f"nothing is removed yet. The owner reads and merges {url}\nThen run: {again}")
	return cli.WAITING
