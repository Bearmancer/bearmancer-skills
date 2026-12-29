"""An MCP client with only what a page read needs: initialize and one tools/call at a time, at an address of the Hub."""

import contextlib
import http.client
import json
import urllib.error
import urllib.request

from . import hub


class McpError(Exception):
	"""The server did not answer, or refused the connection."""


class Client:
	"""A server at an address, spoken to in Streamable HTTP."""

	def __init__(self, url, start_timeout=90.0):
		self.url, self.last, self.headers = url, 0, {}
		reply = self._request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "research-rigorously", "version": "1"}}, start_timeout)
		if "error" in reply:
			raise McpError(str(reply["error"].get("message", "error")))
		version = (reply.get("result") or {}).get("protocolVersion")
		if version:
			self.headers["MCP-Protocol-Version"] = version
		with self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, start_timeout):
			pass

	def call(self, tool, arguments, timeout=180.0):
		"""(the call failed, the text of each block)."""
		message = self._request("tools/call", {"name": tool, "arguments": arguments}, timeout)
		if "error" in message:
			return True, [str(message["error"].get("message", "error"))]
		result = message.get("result") or {}
		return bool(result.get("isError")), [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]

	def _post(self, message, timeout):
		headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream", **self.headers}
		request = urllib.request.Request(self.url, data=json.dumps(message).encode("utf-8"), headers=headers, method="POST")
		try:
			return hub.OPENER.open(request, timeout=timeout)
		except urllib.error.HTTPError as exc:
			return exc
		except (OSError, http.client.HTTPException) as exc:
			raise McpError(f"no answer to {message['method']}: {getattr(exc, 'reason', exc)}") from exc

	def _request(self, method, params, timeout):
		self.last += 1
		try:
			with self._post({"jsonrpc": "2.0", "id": self.last, "method": method, "params": params}, timeout) as reply:
				if session := reply.headers.get("Mcp-Session-Id"):
					self.headers["Mcp-Session-Id"] = session
				for message in _messages(reply):
					if isinstance(message, dict) and message.get("id") == self.last and "method" not in message:
						return message
				raise McpError(f"no answer to {method} (HTTP {reply.status})")
		except (OSError, http.client.HTTPException) as exc:
			raise McpError(f"no answer to {method}: {exc}") from exc


def _messages(reply):
	"""The JSON messages of a reply: its whole body, or each event of a stream as it comes."""
	if "text/event-stream" not in reply.headers.get("Content-Type", ""):
		with contextlib.suppress(ValueError):
			yield json.loads(reply.read())
		return
	data = []
	for raw in reply:
		line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
		if line.startswith("data:"):
			data.append(line[5:].removeprefix(" "))
		elif not line and data:
			with contextlib.suppress(ValueError):
				yield json.loads("\n".join(data))
			data = []
