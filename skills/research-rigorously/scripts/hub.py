"""The Hub, the program Key-Rotator that reaches the web-data services: where it listens, and what the codes of its
lines mean to a run.

A Hub line is `[Hub <code>] <sentence>`. The code is the contract with the Hub; the sentence is for people. In the reply
to a tool call the Hub's lines are a last block of their own, and in any other error the last lines of its text. A line
anywhere else is the service's own text, as of a page that quotes the Hub.
"""

import http.client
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
			return json.loads(reply.read())["name"] == "key-rotator"
	except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
		return False


def unanswered():
	"""What a run that stops for want of a Hub says."""
	return f"no Hub answers at {ADDRESS}: the web-mcp-routing skill says how to run it"


def split(blocks):
	"""(the service's own text, the Hub's lines) of the reply to a tool call. A block that holds anything else is the
	service's, however it ends."""
	last = blocks[-1].split("\n") if blocks else []
	hub_said = bool(last) and all(map(LINE.match, last))
	return ("\n".join(blocks[:-1]), last) if hub_said else ("\n".join(blocks), [])


def ending(text):
	"""The Hub's lines at the end of an error that answers no tool call, as when no connection could be opened."""
	lines = text.split("\n")
	own = next((i for i in range(len(lines), 0, -1) if not LINE.match(lines[i - 1])), 0)
	return lines[own:]


def says(codes, lines):
	"""Whether one of the Hub's `lines` has one of `codes`."""
	return any((found := LINE.match(line)) and found[1] in codes for line in lines)
