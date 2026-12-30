"""The check bar of form.py, form.html and host.ps1: `uv run selfcheck.py [name part]`, after `uv pip install playwright`.

Needs Windows with Edge and PowerShell 7. Forms are made up, and `gh` and `tailscale` are stand-ins, so no account is touched.
"""

import contextlib
import http.client
import io
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import form

HERE = Path(__file__).parent
SKILL = (HERE.parent / "SKILL.md").read_text(encoding="utf-8")
CASES = []


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def stand_in(name, args, body, store):
	"""What `gh` or `tailscale` prints, from files in the folder `store` in place of an account."""
	store = Path(store)
	if name == "tailscale":
		serving = store / "serve.json"
		web = json.loads(serving.read_text(encoding="utf-8")) if serving.exists() else {}
		match args:
			case ["status", "--json"]:
				return json.dumps({"Self": {"DNSName": "localhost." if (store / "real.txt").exists() else "pc.example.ts.net."}})
			case ["serve", "status", "--json"]:
				return json.dumps({"Web": web} if web else {})
			case ["serve", "--bg", https, target]:
				web["localhost:" + https.removeprefix("--https=")] = {"Handlers": {"/": {"Proxy": target}}}
			case ["serve", https, "off"]:
				del web["localhost:" + https.removeprefix("--https=")]
			case _:
				raise SystemExit(f"tailscale stand-in: {args}")
		serving.write_text(json.dumps(web), encoding="utf-8")
		return ""
	if (store / "gh fails").exists():
		raise SystemExit("gh: Bad credentials (HTTP 401)")
	gists = store / "gists"
	gists.mkdir(exist_ok=True)
	match args:
		case ["api", "gists", "--input", "-"]:
			sent = json.loads(body)
			assert sent["public"] is False, "the gist must be secret"
			gist = {"id": f"gist{len(list(gists.iterdir()))}", "files": sent["files"], "updated_at": "v0"}
		case ["api", path, "-X", "PATCH", "--input", "-"]:
			gist = json.loads((gists / Path(path).name).read_text(encoding="utf-8"))
			gist |= {"files": json.loads(body)["files"], "updated_at": f"v{int(gist['updated_at'][1:]) + 1}"}
		case ["api", path]:
			return (gists / Path(path).name).read_text(encoding="utf-8")
		case _:
			raise SystemExit(f"gh stand-in: {args}")
	text = json.dumps(gist)
	(gists / gist["id"]).write_text(text, encoding="utf-8")
	return text


def question(name, *labels, **more):
	options = [{"label": label, "explain": f"Ticks {label}."} for label in labels or ("Yes", "No")]
	return {"id": name, "title": f"About {name}", "text": f"What about {name}?", "explain": "Why it matters.", "options": options} | more


def issue(name, status, **more):
	return {"id": name, "title": f"Issue {name}", "url": f"https://example.com/{name}", "project": "Garden", "parent": None, "status": status, "labels": []} | more


FORM = {"title": "Made-up decisions", "questions": [question("roses", group="Garden"), question("paint", group="House"), question("other")]}
FIBERY = {
	"workspace": "example",
	"read": "just now",
	"projects": [{"name": "Garden", "url": "https://example.com/garden"}, {"name": "Shed", "url": "https://example.com/shed"}],
	"issues": [
		issue("1", "Todo", labels=[{"name": "bug"}]),
		issue("2", "In Review", parent="1"),
		issue("3", "Done"),
		issue("4", "Duplicate"),
		issue("5", "Somewhere new"),
	],
	"labels": [{"name": "bug"}],
	"documents": [{"title": "Shared note", "url": "https://example.com/note", "projects": [{"name": "Garden"}, {"name": "Shed"}]}, {"title": "Loose note", "url": "https://example.com/loose", "projects": []}],
}


def write(folder, asked=FORM, fibery=FIBERY):
	Path(folder, "questions.json").write_text(json.dumps(asked), encoding="utf-8")
	Path(folder, "fibery.json").write_text(json.dumps(fibery), encoding="utf-8")


@contextlib.contextmanager
def form_folder(asked=FORM):
	"""A form folder and the store of its stand-ins, which form.py uses for as long as this lasts."""
	real = form.run
	with tempfile.TemporaryDirectory(prefix="decision check ", ignore_cleanup_errors=True) as root:
		folder, store = Path(root, "form"), Path(root, "store")
		folder.mkdir()
		store.mkdir()
		write(folder, asked)

		def run(name, *args, body=None):
			try:
				return stand_in(name, list(args), body, store)
			except SystemExit as error:
				raise form.Failed(str(error)) from None

		form.run = run
		try:
			yield folder, store
		finally:
			form.run = real


def printed(work, *args):
	with contextlib.redirect_stdout(io.StringIO()) as out:
		work(*args)
	return out.getvalue()


def refusal(work, *args):
	try:
		printed(work, *args)
	except (SystemExit, form.Failed) as error:
		return str(error)
	raise AssertionError(f"{work.__name__} accepted it")


def free_port():
	with socket.socket() as probe:
		probe.bind(("127.0.0.1", 0))
		return probe.getsockname()[1]


def ask(port, method, path, body=None, host=None, origin=None):
	link = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
	headers = {"Host": host or f"127.0.0.1:{port}"} | ({"Origin": origin} if origin else {})
	link.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
	reply = link.getresponse()
	return reply.status, reply.read().decode("utf-8")


def serving(folder):
	"""Serve a folder from this process, on a port of its own, and return the port."""
	port = free_port()
	threading.Thread(target=form.serve, args=(folder, port), daemon=True).start()
	for _ in range(100):
		with contextlib.suppress(OSError):
			ask(port, "GET", "/")
			return port
		time.sleep(0.05)
	raise AssertionError("the server never answered")


def answer(ticked=(), note="", sig=None):
	return {"ticked": list(ticked), "note": note, "sig": sig}


@case
def a_gist_is_made_once_and_only_for_its_folder():
	with form_folder() as (folder, store):
		first = printed(form.prepare, folder)
		assert "ready: 3 questions" in first and "https://gist.github.com/gist0" in first, first
		assert printed(form.prepare, folder) == first and len(list((store / "gists").iterdir())) == 1
		copy = folder.with_name("copy")
		copy.mkdir()
		write(copy)
		record = Path(folder, "gist-id.txt").read_text(encoding="utf-8")
		Path(copy, "gist-id.txt").write_text(record, encoding="utf-8")
		assert "not this folder" in refusal(form.prepare, copy)
		Path(copy, "gist-id.txt").write_text("gist0", encoding="utf-8")
		assert "temp folder" in refusal(form.prepare, copy)
		real = tempfile.gettempdir
		tempfile.gettempdir = lambda: str(copy)[:-1]
		try:
			assert form.gist_id(copy) == "gist0", "a folder whose name starts like the temp folder's is refused"
		finally:
			tempfile.gettempdir = real


@case
def the_server_answers_its_own_page_only():
	with form_folder() as (folder, _):
		printed(form.prepare, folder)
		port = serving(folder)
		mine = f"http://127.0.0.1:{port}"
		assert ask(port, "GET", "/")[0] == 200
		assert ask(port, "GET", "/form.json", host="evil.example")[0] == 404
		assert ask(port, "GET", "/form.json", host=f"pc.example.ts.net:{port}")[0] == 200
		assert ask(port, "GET", "/", host=f"localhost:{port}")[0] == 404
		assert ask(port, "GET", "/questions.json")[0] == 404
		sent = {"roses": answer(["Yes"], sig=form.sigs(FORM)["roses"])}
		for origin in (None, "https://evil.example"):
			assert ask(port, "POST", "/submit", sent, origin=origin)[0] == 403
		assert ask(port, "POST", "/submit", {"roses": {}}, origin=mine)[0] == 400
		assert ask(port, "POST", "/submit", {"roses": answer(["Maybe"], sig=form.sigs(FORM)["roses"])}, origin=mine)[0] == 400
		assert "open: roses paint other" in printed(form.read, folder), "a refused answer was saved"
		status, reply = ask(port, "POST", "/submit", sent | {"else": answer(note="Done.")}, origin=mine)
		assert status == 200 and "1 answered" in reply, reply


@case
def read_prints_what_was_answered_and_what_is_open():
	with form_folder() as (folder, _):
		printed(form.prepare, folder)
		port, marks = serving(folder), form.sigs(FORM)
		sent = {"roses": answer(["No", "Yes"], sig=marks["roses"]), "paint": answer(note="Which colour?", sig=marks["paint"]), "other": answer(), "else": answer(note="शाम")}
		ask(port, "POST", "/submit", sent, origin=f"http://127.0.0.1:{port}")
		out = printed(form.read, folder)
		assert out.splitlines() == ["[roses] About roses", "  ticked: Yes", "  ticked: No", "[paint] About paint", "  note: Which colour?", "[else] Anything else", "  note: शाम", "open: other"], out
		assert json.loads(Path(folder, "answers.json").read_text(encoding="utf-8"))["roses"]["ticked"] == ["Yes", "No"]


@case
def an_answer_to_old_wording_never_counts():
	with form_folder() as (folder, _):
		printed(form.prepare, folder)
		port, old = serving(folder), form.sigs(FORM)
		ask(port, "POST", "/submit", {name: answer(["Yes"], sig=old[name]) for name in ("roses", "paint")}, origin=f"http://127.0.0.1:{port}")
		write(folder, {**FORM, "questions": [{**FORM["questions"][0], "text": "Reworded?"}, *FORM["questions"][1:]]})
		assert "open: roses other" in printed(form.read, folder)
		port = serving(folder)
		saved = json.loads(ask(port, "GET", "/form.json")[1])["saved"]
		assert saved.keys() == {"paint"}, saved
		status, why = ask(port, "POST", "/submit", {"roses": answer(["Yes"], sig=old["roses"])}, origin=f"http://127.0.0.1:{port}")
		assert status == 409 and "Reload" in why, why
		assert "open: roses other" in printed(form.read, folder)


@contextlib.contextmanager
def browser():
	from playwright.sync_api import sync_playwright

	with sync_playwright() as tool:
		edge = tool.chromium.launch(channel="msedge")
		try:
			yield edge.new_context()
		finally:
			edge.close()


def opened(context, port):
	page = context.new_page()
	page.set_default_timeout(15000)
	faults = []
	page.on("pageerror", lambda error: faults.append(str(error)))
	page.goto(f"http://127.0.0.1:{port}/")
	page.wait_for_function("!document.getElementById('send').disabled")
	assert not faults, faults
	return page


def tabs(page):
	return page.eval_on_selector_all("nav button", "all => all.map(tab => tab.textContent)")


def said(page, text):
	page.wait_for_function("text => document.getElementById('status').textContent.includes(text)", arg=text)


@case
def a_submit_saves_and_a_later_visit_shows_it():
	with form_folder() as (folder, _), browser() as context:
		printed(form.prepare, folder)
		port = serving(folder)
		page = opened(context, port)
		page.click("nav button >> text=Garden")
		page.click("#q-roses label >> nth=0")
		page.fill("textarea[aria-label='Anything else']", "All good")
		said(page, "Not sent yet")
		assert "1 of 3 answered" in page.text_content("#count") and "Garden 1/1" in tabs(page)
		assert "open: roses paint other" in printed(form.read, folder), "a tick was saved before Submit"
		page.click("#send")
		said(page, "Saved to gist: 1 answered")
		assert "open: paint other" in printed(form.read, folder)
		page.close()
		page = opened(context, port)
		said(page, "Showing your saved answers")
		assert page.locator("#q-roses input").first.is_checked()


# One program under three names. As uvw it starts the real uvw with the stand-ins first on PATH, since Task Scheduler gives a task the user's PATH.
STUB = r"""
using System; using System.Diagnostics; using System.IO;
class Stub {
	static int Main() {
		string path = Process.GetCurrentProcess().MainModule.FileName, folder = Path.GetDirectoryName(path), line = Environment.CommandLine;
		string tail = line.Substring(line.StartsWith("\"") ? line.IndexOf('"', 1) + 1 : (line + " ").IndexOf(' ')), name = Path.GetFileNameWithoutExtension(path).ToLower();
		string[] real = File.ReadAllLines(Path.Combine(folder, "real.txt"));
		var start = new ProcessStartInfo { UseShellExecute = false, FileName = real[0], Arguments = "\"" + real[1] + "\" --as " + name + " \"" + folder + "\" " + tail };
		if (name == "uvw") { start.FileName = real[2]; start.Arguments = tail; start.EnvironmentVariables["PATH"] = folder + ";" + Environment.GetEnvironmentVariable("PATH"); }
		var child = Process.Start(start); child.WaitForExit(); return child.ExitCode;
	}
}
"""
CERTIFICATE = """
$key = [Security.Cryptography.RSA]::Create(2048)
$request = [Security.Cryptography.X509Certificates.CertificateRequest]::new('CN=localhost', $key, 'SHA256', [Security.Cryptography.RSASignaturePadding]::Pkcs1)
$request.CreateSelfSigned([datetime]::Now.AddDays(-1), [datetime]::Now.AddDays(1)).ExportCertificatePem()
$key.ExportPkcs8PrivateKeyPem()
"""


def powershell(command, env=None):
	with tempfile.TemporaryDirectory() as folder:
		script = Path(folder, "run.ps1")
		script.write_text(command, encoding="utf-8")
		return subprocess.run(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)], capture_output=True, encoding="utf-8", errors="replace", env=env, check=False)


class Tailnet(BaseHTTPRequestHandler):
	"""The https side of `tailscale serve`, on ::1 because the form's own server holds 127.0.0.1."""

	def log_message(self, *args):
		pass

	def do_GET(self):
		port = self.server.server_address[1]
		try:
			status, text = ask(port, "GET", self.path, host=self.headers["Host"])
		except OSError:
			status, text = 502, ""
		self.send_response(status)
		self.end_headers()
		self.wfile.write(text.encode())


class TailnetServer(ThreadingHTTPServer):
	address_family = socket.AF_INET6


@contextlib.contextmanager
def pc():
	"""Run host.ps1 for real, with stand-ins for `gh` and `tailscale`, on a free port."""
	with tempfile.TemporaryDirectory(prefix="decision check ", ignore_cleanup_errors=True) as root:
		folder, store = Path(root, "form folder"), Path(root, "bin")
		folder.mkdir()
		store.mkdir()
		write(folder)
		Path(root, "stub.cs").write_text(STUB, encoding="utf-8")
		found = powershell("(Get-Command uvw -CommandType Application)[0].Source").stdout.strip()
		Path(store, "real.txt").write_text("\n".join((sys.executable, str(Path(__file__).resolve()), found)), encoding="utf-8")
		for name in ("gh", "tailscale", "uvw"):
			compiler = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
			subprocess.run([compiler, "/nologo", f"/target:{'winexe' if name == 'uvw' else 'exe'}", f"/out:{store / name}.exe", str(Path(root, "stub.cs"))], capture_output=True, check=True)
		Path(root, "pair.pem").write_text(powershell(CERTIFICATE).stdout, encoding="utf-8")
		port = free_port()
		context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
		context.load_cert_chain(Path(root, "pair.pem"))
		tailnet = TailnetServer(("::1", port), Tailnet)
		tailnet.socket = context.wrap_socket(tailnet.socket, server_side=True)
		threading.Thread(target=tailnet.serve_forever, daemon=True).start()
		env = {**os.environ, "PATH": f"{store}{os.pathsep}{os.environ['PATH']}"}

		def host(mode, at=folder, port=port):
			skip = "$global:PSDefaultParameterValues = @{ 'Invoke-RestMethod:SkipCertificateCheck' = $true }"
			return powershell(f"{skip}; & '{HERE / 'host.ps1'}' {mode} {f'''-Form '{at}' ''' if mode == 'up' else ''}-Port {port}", env)

		try:
			yield host, folder, store, port
		finally:
			host("down")
			tailnet.shutdown()


def task(port):
	return powershell(f"(Get-ScheduledTask -TaskName 'decision-form-{port}' -ErrorAction SilentlyContinue).State").stdout.strip()


def listening(port):
	with socket.socket() as probe:
		probe.settimeout(2)
		return probe.connect_ex(("127.0.0.1", port)) == 0


@case
def up_serves_the_form_and_down_leaves_nothing():
	with pc() as (host, folder, store, port):
		done = host("up")
		assert done.returncode == 0, done.stdout + done.stderr
		assert "https://gist.github.com/gist0" in done.stdout and f"form: https://localhost:{port}/" in done.stdout, done.stdout
		assert task(port) == "Running" and FORM["title"] in ask(port, "GET", "/form.json")[1]
		action = powershell(f"(Get-ScheduledTask -TaskName 'decision-form-{port}').Actions[0].Execute").stdout.strip()
		assert action.lower().endswith("uvw.exe"), f"{action} opens a console window"
		write(folder, {**FORM, "title": "Second edition"})
		done = host("up")
		assert done.returncode == 0, done.stdout + done.stderr
		assert "Second edition" in ask(port, "GET", "/form.json")[1] and len(list((store / "gists").iterdir())) == 1
		done = host("down")
		assert done.returncode == 0 and f"down: port {port}" in done.stdout, done.stdout + done.stderr
		assert not task(port) and not listening(port) and json.loads((store / "serve.json").read_text(encoding="utf-8")) == {}
		assert (store / "gists" / "gist0").exists() and host("down").returncode == 0


@case
def up_refuses_a_bad_form_before_it_touches_the_running_one():
	with pc() as (host, folder, _, port):
		assert host("up").returncode == 0
		write(folder, {**FORM, "questions": [question("a", "Salt and pepper")]})
		done = host("up")
		assert done.returncode != 0 and "bundles items" in done.stdout + done.stderr, done.stdout + done.stderr
		assert task(port) == "Running" and ask(port, "GET", "/form.json")[0] == 200


@case
def up_refuses_a_port_that_somebody_else_holds():
	with pc() as (host, _, store, port):
		for address in ("127.0.0.1", "0.0.0.0"):
			with socket.create_server((address, port)):
				done = host("up")
				assert done.returncode != 0 and f"port {port} held by" in done.stdout + done.stderr, done.stdout + done.stderr
				assert not task(port)
		(store / "serve.json").write_text(json.dumps({f"localhost:{port}": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:1"}}}}), encoding="utf-8")
		done = host("up")
		assert done.returncode != 0 and "already serves something else" in done.stdout + done.stderr
		(store / "serve.json").unlink()


def verdict(name):
	try:
		dict(CASES)[name]()
		return ""
	except Exception as error:  # noqa: BLE001 - a case fails on any error
		return f"{type(error).__name__}: {str(error)[:2500]}"


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	if sys.argv[1:2] == ["--as"]:
		name, store, *args = sys.argv[2:]
		print(stand_in(name, args, sys.stdin.buffer.read().decode("utf-8") if "--input" in args else None, store))
		raise SystemExit
	shard, shards = map(int, os.environ.get("CHECK_SHARD", "1/1").split("/"))
	chosen = [name for name, _ in CASES if "".join(sys.argv[1:2]) in name][shard - 1 :: shards]
	# Cases swap globals of form.py, so they run side by side in processes, never in threads.
	with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
		failed = [f"{name}: {why}" for name, why in zip(chosen, pool.map(verdict, chosen), strict=True) if why]
	print(*(f"FAIL {line}" for line in failed), f"{len(chosen) - len(failed)} of {len(chosen)} passed", sep="\n")
	raise SystemExit(bool(failed) or not chosen)
