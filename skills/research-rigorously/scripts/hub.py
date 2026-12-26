"""The Hub of the `web-mcp-routing` skill: where it listens, and what the codes of its lines mean to a run.

A Hub line is `[Hub <code>] <sentence>`. The code is the contract with the Hub; the sentence is for people. A line
stands after the service's own text: as a last block of its own, or as the last lines of a failure that is a single text.
A line anywhere else is the service's own text, as of a page that quotes the Hub.
"""

import json
import re
import urllib.request

ADDRESS = "http://127.0.0.1:8787"
LINE = re.compile(r"\[Hub ([^\]\s]+)\] ")


class NoRedirect(urllib.request.HTTPRedirectHandler):
	def redirect_request(self, *args, **kw):
		return None


# The Hub is on this PC: no proxy stands between it and a caller.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)

# The call may be made once more: a read costs a little again and changes nothing.
RETRY = {"may-have-run", "in-doubt"}
# The service cannot be called again in this run.
STOPPED = {"no-usable-key", "keys-file"}


def answers(address):
	"""Whether a Hub answers at `address`."""
	try:
		with OPENER.open(f"{address}/check", timeout=10) as reply:
			return json.loads(reply.read())["name"] == "web-data-hub"
	except (OSError, ValueError, KeyError, TypeError):
		return False


def unanswered():
	"""What a run that stops for want of a Hub says."""
	return f"no Hub answers at {ADDRESS}: the web-mcp-routing skill says how to run it"


def split(failed, blocks):
	"""(the service's own text, the Hub's lines) of a tool reply."""
	if len(blocks) > 1:
		return ("\n".join(blocks[:-1]), blocks[-1].split("\n")) if LINE.match(blocks[-1]) else ("\n".join(blocks), [])
	own, lines = "\n".join(blocks).split("\n"), []
	while failed and own and LINE.match(own[-1]):
		lines.insert(0, own.pop())
	return "\n".join(own), lines


def says(codes, lines):
	"""Whether one of the Hub's `lines` has one of `codes`."""
	return any((found := LINE.match(line)) and found[1] in codes for line in lines)
