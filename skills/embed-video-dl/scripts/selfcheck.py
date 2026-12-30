"""The check bar of the scripts beside it: `uv run selfcheck.py [name part]`.

Every case serves made-up pages, playlists and segments on 127.0.0.1 and runs the scripts as a user would; the CDN host
in missav-dl.py is swapped for that server. Needs bun, ffmpeg, ffprobe and curl_cffi. Exit 0 only when every case passes.
A case that takes `dl` runs once for each downloader, which holds their two playlist readers to the same behaviour.
"""

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import count
from pathlib import Path
import base64, contextlib, json, os, re, shutil, subprocess, sys, tempfile, threading, time

HERE = Path(__file__).resolve().parent
BUN, FFMPEG, FFPROBE = (shutil.which(tool) or sys.exit(f"selfcheck needs {tool} on PATH") for tool in ("bun", "ffmpeg", "ffprobe"))
TMP = Path(tempfile.mkdtemp(prefix="embed-video-dl-"))
SEGMENTS, HEIGHTS = 5, (180, 360, 540)
ROUTES, HITS, CASES = {}, [], []
CASE = count(1)


class Server(ThreadingHTTPServer):
	daemon_threads = True
	request_queue_size = 128

	def handle_error(self, *_):
		pass


class Handler(BaseHTTPRequestHandler):
	def do_GET(self):
		HITS.append((self.path, self.headers))
		answer = ROUTES.get(self.path, (404, b"<html>\n<p>Not found</p>\n</html>", {}))
		if isinstance(answer, list):
			answer = answer.pop(0) if len(answer) > 1 else answer[0]
		status, body, headers = answer(self.headers) if callable(answer) else answer
		self.send_response(status)
		headers = {"Content-Length": str(len(body))} | headers
		for name, value in headers.items():
			self.send_header(name, value)
		self.end_headers()
		self.wfile.write(body)

	def log_message(self, *_):
		pass


SERVER = Server(("127.0.0.1", 0), Handler)
ORIGIN = f"http://127.0.0.1:{SERVER.server_port}"


class Box:
	"""One case: its own URL prefix and folder."""

	def __init__(self):
		self.root = f"/{next(CASE)}"
		self.dir = TMP / self.root[1:]
		self.dir.mkdir()
		self.out = self.dir / "out"

	def serve(self, path, body, status=200, **headers):
		body = body.encode() if isinstance(body, str) else body
		ROUTES[self.root + path] = (status, body, {k.replace("_", "-"): v for k, v in headers.items()})
		return ORIGIN + self.root + path

	def film(self, heights=(360,), folder="/v", ext=".ts"):
		"""A master with absolute URLs, one media playlist for each height, and their segments."""
		master = ["#EXTM3U"]
		for h in heights:
			names = [self.serve(f"{folder}/{h}/s{i}{ext}", MEDIA[h][i]) for i in range(SEGMENTS)]
			media = self.serve(f"{folder}/{h}/index.m3u8", playlist(names))
			master += [f"#EXT-X-STREAM-INF:BANDWIDTH={h}000,RESOLUTION={h * 16 // 9}x{h}", media]
		return self.serve(f"{folder}/playlist.m3u8", "\n".join(master))

	def hits(self, part):
		return [path for path, _ in HITS if path.startswith(self.root) and part in path]


def playlist(uris, *tags):
	return "\n".join(["#EXTM3U", "#EXT-X-TARGETDURATION:1", *tags, *(f"#EXTINF:1.0,\n{u}" for u in uris), "#EXT-X-ENDLIST"])


def run(cmd, cwd=None, env=None, stdin=subprocess.DEVNULL):
	r = subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
	out = r.stdout.decode("utf-8", "replace")
	assert "Traceback" not in out and "Bun v" not in out, f"crashed: {out[-400:]}"
	return r.returncode, out


def bun(script, *args, **kw):
	return run([BUN, HERE / script, *args], **kw)


MISSAV = "import sys; from pathlib import Path; p = Path(sys.argv.pop(1)); sys.argv[0] = str(p); exec(compile(p.read_text(encoding='utf-8').replace('https://c.surrit.com', sys.argv.pop(1)), str(p), 'exec'), {'__name__': '__main__'})"


def missav(*args, cdn=ORIGIN + "/none", **kw):
	return run([sys.executable, "-c", MISSAV, HERE / "missav-dl.py", cdn, *args], **kw)


def dp_for(url):
	"""The pox and dp of a videplay embed, encrypted as CryptoJS does it."""
	js = """const c = require("crypto"), pass = "secret", salt = Buffer.from("0011223344556677", "hex");
	let d = Buffer.alloc(0), p = d;
	while (d.length < 48) d = Buffer.concat([d, p = c.createHash("md5").update(Buffer.concat([p, Buffer.from(pass), salt])).digest()]);
	const e = c.createCipheriv("aes-256-cbc", d.subarray(0, 32), d.subarray(32, 48));
	const ct = Buffer.concat([e.update(JSON.stringify(process.env.PLAIN)), e.final()]).toString("base64");
	console.log(Buffer.from(JSON.stringify({ ct, iv: d.subarray(32, 48).toString("hex"), s: salt.toString("hex") })).toString("base64"));"""
	out = subprocess.run([BUN, "-e", js], env=os.environ | {"PLAIN": url}, capture_output=True, text=True, check=True)
	return "ab+xsecret+cd", out.stdout.strip()


def b64script(js):
	return f'<script src="data:text/javascript;base64,{base64.b64encode(js.encode()).decode()}"></script>'


class Videplay:
	name = "videplay"
	referer = "/embed"

	def __call__(self, box, manifest, *args, folder=None, **kw):
		pox, dp = dp_for(manifest)
		page = box.serve("/embed", f"<script>let pox = '{pox}'; let dp = '{dp}';</script>")
		return bun("videplay-dl.mjs", page, folder or box.out, *args, **kw)


class Missav:
	name = "missav"
	referer = "/page"

	def __call__(self, box, manifest, *args, folder=None, **kw):
		page = box.serve("/page", f'<script>source = "{manifest}"</script>')
		return missav(page, folder or box.out, *args, **kw)


def case(fn):
	CASES.append((fn.__name__, fn))
	return fn


def both(fn):
	for dl in (Videplay(), Missav()):
		CASES.append((f"{fn.__name__}.{dl.name}", lambda dl=dl: fn(dl, Box())))
	return fn


def frames(file):
	"""Height and number of decoded frames; a segment holds 10."""
	out = subprocess.run([FFPROBE, "-v", "error", "-count_frames", "-select_streams", "v", "-show_entries", "stream=height,nb_read_frames", "-of", "csv=p=0", str(file)], capture_output=True, text=True).stdout
	return tuple(int(n) for n in out.split()[0].strip(",").split(",")) if out.strip() else None


def whole(box, result, height=360, segments=SEGMENTS):
	code, out = result
	assert code == 0, f"exit {code}: {out}"
	got = frames(box.out / "stream.mp4")
	assert got == (height, segments * 10), f"stream.mp4 has (height, frames) {got}: {out}"
	assert (box.out / "stream.ts").read_bytes() == b"".join(MEDIA[height][:segments]), "the segments are not in order"
	assert sorted(p.name for p in box.out.iterdir()) == ["stream.mp4", "stream.ts"], "only the two streams are left"


def refused(box, result, *words):
	code, out = result
	assert code == 1, f"exit {code}: {out}"
	for word in words:
		assert word in out, f"no {word!r} in: {out}"
	left = list(box.out.iterdir()) if box.out.exists() else []
	assert not left, f"left behind: {left}"


# ---------------------------------------------------------------- both downloaders


@both
def takes_the_best_variant(dl, box):
	whole(box, dl(box, box.film((180, 540, 360))), 540)
	box = Box()
	box.film(HEIGHTS)
	tags = "#EXT-X-STREAM-INF:BANDWIDTH={},RESOLUTION=640x360\n{}/index.m3u8"
	whole(box, dl(box, box.serve("/v/playlist.m3u8", "\n".join(["#EXTM3U", tags.format("900.5", 180), tags.format(1000, 540), tags.format("", 360)]))), 540)


@both
def refuses_a_missing_segment(dl, box):
	manifest = box.film()
	box.serve("/v/360/s2.ts", "<html>expired</html>", 403)
	refused(box, dl(box, manifest), "segment 3 of 5", "HTTP 403")


@both
def refuses_an_error_page_that_answers_200(dl, box):
	manifest = box.film()
	box.serve("/v/360/s2.ts", "<html>Go away</html>" * 200)
	refused(box, dl(box, manifest), "segment 3 of 5", "not MPEG-TS")


@both
def stops_at_drm_before_any_segment(dl, box):
	box.film()
	box.film(folder="/clear")
	for key in ('METHOD=SAMPLE-AES,URI="skd://k",KEYFORMAT="com.apple.streamingkeydelivery",KEYFORMATVERSIONS="1"', 'METHOD=SAMPLE-AES,URI="skd://k"', 'METHOD=SAMPLE-AES-CTR,URI="data:text/plain;base64,AA==",KEYFORMAT="urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed"'):
		box.serve("/v/360/index.m3u8", playlist([f"s{i}.ts" for i in range(SEGMENTS)], '#EXT-X-MAP:URI="init.mp4"', f"#EXT-X-KEY:{key}"))
		refused(box, dl(box, f"{ORIGIN}{box.root}/v/playlist.m3u8"), "stopped at DRM")
		refused(box, dl(box, box.serve("/s/playlist.m3u8", f"#EXTM3U\n#EXT-X-SESSION-KEY:{key}\n#EXT-X-STREAM-INF:BANDWIDTH=1\n../clear/360/index.m3u8")), "stopped at DRM")
	assert not box.hits("/360/s"), "no segment was fetched"


@both
def keeps_to_an_empty_folder(dl, box):
	box.out.mkdir()
	(box.out / "seg-00009.ts").write_bytes(b"mine")
	code, out = dl(box, box.film())
	assert code == 2 and "not an empty folder" in out, out
	assert [(p.name, p.read_bytes()) for p in box.out.iterdir()] == [("seg-00009.ts", b"mine")]


@both
def reports_a_failed_remux(dl, box):
	box.film()
	box.serve("/v/360/s0.ts", (b"\x47" + bytes(187)) * 50)
	code, out = dl(box, f"{ORIGIN}{box.root}/v/playlist.m3u8", "1")
	assert code == 1 and "failed at the remux" in out, f"exit {code}: {out}"
	assert [p.name for p in box.out.iterdir()] == ["stream.ts"]


# ---------------------------------------------------------------- videplay


def finds(box, page, manifest):
	code, out = bun("videplay-decrypt.mjs", page)
	assert (code, out.strip()) == (0, manifest), f"exit {code}: {out}"


@case
def decrypts_every_spelling():
	box = Box()
	manifest = "https://c.test/v-master.m3u8/QUJD-_x"
	pox, dp = dp_for(manifest)
	for page in (f"let pox = '{pox}'; let dp = '{dp}';", f'var pox="{pox}",dp="{dp}";'):
		finds(box, box.serve("/embed", page), manifest)
	code, out = bun("m3u8-hunt.mjs", box.serve("/embed", f'var pox="{pox}"'))
	assert code == 0 and "marker> pox" in out, out


@case
def falls_back_to_a_plain_url():
	box = Box()
	manifest = "https://c.test/vod-master.m3u8/QUJD-_x?a=1&b=2"
	for spelling in (manifest, manifest.replace("&", "&amp;"), manifest.replace("/", "\\/")):
		for broken in ("", "let pox = 'noplus'; let dp = 'bm90IGpzb24=';"):
			finds(box, box.serve("/embed", f'<script>{broken} src="{spelling}"; defaultUrl = "/dead/"</script>'), manifest)


@case
def follows_the_click_to_load_player():
	box = Box()
	manifest = box.film()
	pox, dp = dp_for(manifest)
	embed = box.serve("/embed", f"let pox = '{pox}'; let dp = '{dp}';")
	other = b64script("console.log('lazy')")
	for i, page in enumerate((b64script(f'var defaultUrl = "{embed}";'), other + '{"defaultUrl":"/home/"}' + b64script(f"var defaultUrl='{embed[5:]}'"), f'<script>var defaultUrl = "{embed}"</script>')):
		url = box.serve("/film", page)
		finds(box, url, manifest)
		box.out = box.dir / str(i)
		whole(box, bun("videplay-dl.mjs", url, box.out, "1"), segments=1)
		assert dict(HITS)[box.root + "/embed"]["Referer"] == url


# ---------------------------------------------------------------- missav


def packed(payload, base, head):
	"""The packer's own output format: words become numbers in `base`, listed in order of first use."""
	digits = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
	name = lambda n: (name(n // base) if n >= base else "") + digits[n % base]
	words = [f"filler{i}" for i in range(40)] + list(dict.fromkeys(re.findall(r"\w+", payload)))
	body = re.sub(r"\w+", lambda m: name(words.index(m[0])), payload).replace("\\", "\\\\").replace("'", "\\'")
	return f"<script>eval(function(p,a,c,k,e,d){{{head}return p}}('{body}',{base},{len(words)},'{'|'.join(words)}'.split('|'),0,{{}}))</script>"


# ---------------------------------------------------------------- hunt


def hunt(page, status=200, **headers):
	box = Box()
	code, out = bun("m3u8-hunt.mjs", box.serve("/d/page", page, status, **headers))
	return code, [line.replace(ORIGIN, "") for line in out.splitlines()]


@case
def hunt_prints_whole_urls():
	for page, url in {
		'"https://c.test/a.m3u8?t=1&e=2"': "https://c.test/a.m3u8?t=1&e=2",
		'"https://c.test/a.m3u8?t=1&amp;e=2"': "https://c.test/a.m3u8?t=1&e=2",
		r'"https:\/\/c.test\/a.m3u8?t=1\u0026e=2"': "https://c.test/a.m3u8?t=1&e=2",
		'"https://c.test/v-master.m3u8/ab-cd_ef=="': "https://c.test/v-master.m3u8/ab-cd_ef==",
		'"https://c.test/film.mp4/master.m3u8"': "https://c.test/film.mp4/master.m3u8",
		'"https://c.test/,720,480,.mp4.urlset/index-v1.m3u8"': "https://c.test/,720,480,.mp4.urlset/index-v1.m3u8",
		'"HTTPS://c.test/A.M3U8"': "https://c.test/A.M3U8",
		"<p>https://c.test/a.mp4</p>": "https://c.test/a.mp4",
		"See https://c.test/a.mp4.": "https://c.test/a.mp4",
		'"https://c.test/a.m3u8&expires=1"': "https://c.test/a.m3u8&expires=1",
		'"https://c.test/a.m3u8%3Ftoken=1"': "https://c.test/a.m3u8%3Ftoken=1",
		'"https://c.test/a.mp4;x=1"': "https://c.test/a.mp4;x=1",
		'"https://c.test/a.mp4_720"': "https://c.test/a.mp4_720",
		'"https://c.test/a.m3u8/eyJhbGci.eyJz.SflK"': "https://c.test/a.m3u8/eyJhbGci.eyJz.SflK",
		'"https://c.test/dl.php?f=movie.mp4&k=1"': "https://c.test/dl.php?f=movie.mp4&k=1",
		'<base href="https://c.test/x/">"b.m3u8"': "https://c.test/x/b.m3u8",
		'"//c.test/a.mpd"': "http://c.test/a.mpd",
		'"https://p.test/play?file=https%3A%2F%2Fc.test%2Fa.m3u8"': "https://c.test/a.m3u8",
	}.items():
		assert hunt(page) == (0, [url]), f"{page}: {hunt(page)}"
	for between in (",[720p]", ",", ";", "|"):
		code, lines = hunt(f'"[360p]https://c.test/1.mp4{between}https://c.test/2.mp4"')
		assert lines == ["https://c.test/1.mp4", "https://c.test/2.mp4"], lines
	code, lines = hunt('"/hls/a.m3u8" "b.m3u8"')
	assert [re.sub(r"^/\d+", "", line) for line in lines] == ["/hls/a.m3u8", "/d/b.m3u8"], lines


def ffmpeg(*args):
	subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-y", *args], check=True)


def make_media():
	media = {}
	for h in HEIGHTS:
		folder = TMP / f"media{h}"
		folder.mkdir()
		ffmpeg("-f", "lavfi", "-i", f"testsrc=size={h * 16 // 9}x{h}:rate=10", "-f", "lavfi", "-i", "sine", "-t", str(SEGMENTS), "-c:v", "mpeg2video", "-g", "10", "-c:a", "aac", "-f", "segment", "-segment_time", "1", str(folder / "%d.ts"))
		media[h] = [(folder / f"{i}.ts").read_bytes() for i in range(SEGMENTS)]
	audio = TMP / "audio.ts"
	ffmpeg("-f", "lavfi", "-i", "sine", "-t", "1", "-c:a", "aac", str(audio))
	return media, audio.read_bytes()


threading.Thread(target=SERVER.serve_forever, daemon=True).start()
sys.stdout.reconfigure(encoding="utf-8")
MEDIA, AUDIO = make_media()


def verdict(_, fn):
	try:
		fn()
		return ""
	except Exception as e:  # noqa: BLE001 - a case fails on any error
		return f"{type(e).__name__}: {str(e)[:600]}"


chosen = [c for c in CASES if "".join(sys.argv[1:2]) in c[0]]
failed = []
with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
	for (name, _), why in zip(chosen, pool.map(lambda c: verdict(*c), chosen), strict=True):
		print(f"FAIL {name}: {why}" if why else f"PASS {name}")
		if why:
			failed.append(name)
SERVER.shutdown()
with contextlib.suppress(OSError):
	shutil.rmtree(TMP)
print(json.dumps({"passed": len(chosen) - len(failed), "failed": failed}))
raise SystemExit(bool(failed) or not chosen)
