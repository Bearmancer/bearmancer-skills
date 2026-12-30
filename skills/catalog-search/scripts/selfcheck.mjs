// The check bar of fetch-resumable.mjs and cups.mjs: `bun selfcheck.mjs [name part]`. Needs no network.
// Both scripts run whole. A preload gives them made-up pages, worded like the real ones, and a clock that only counts.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const HERE = import.meta.dir;
const ROOT = fs.mkdtempSync(path.join(os.tmpdir(), "cups check é "));
const PRELOAD = path.join(ROOT, "preload.mjs");
fs.writeFileSync(
	PRELOAD,
	`import fs from "node:fs";
const world = JSON.parse(fs.readFileSync(process.env.WORLD, "utf8")), log = (x) => fs.appendFileSync(process.env.LOG, JSON.stringify(x) + "\\n");
const real = setTimeout, now = Date.now.bind(Date);
let ahead = 0;
Date.now = () => now() + ahead;
globalThis.setTimeout = (fn, ms, ...rest) => { log({ sleep: ms }); ahead += ms; return real(fn, 0, ...rest); };
const asked = {};
globalThis.fetch = async (url) => {
	const answers = world[url] ?? world["*"] ?? [{ status: 404 }];
	const a = answers[Math.min(asked[url] = (asked[url] ?? -1) + 1, answers.length - 1)];
	log({ url, ahead });
	if (a.crash) process.exit(9);
	if (a.error) throw new Error(a.error);
	const r = new Response(a.html ?? "", { status: a.status ?? 200, headers: a.headers });
	Object.defineProperty(r, "url", { value: a.page ?? url });
	return r;
};
`,
);

// Every run gets the preload, so that a guard that breaks can never reach the real sites.
const NOWHERE = path.join(ROOT, "nowhere.json");
fs.writeFileSync(NOWHERE, "{}");

const CASES = [];
const test = (name, fn) => CASES.push([name, fn]);
const same = (got, want, what = "") => {
	const [g, w] = [got, want].map((v) => JSON.stringify(v));
	if (g !== w) throw new Error(`${what} got ${g}, want ${w}`);
};
let count = 0;
const folder = () => {
	const dir = path.join(ROOT, `${++count} run`);
	fs.mkdirSync(dir);
	return dir;
};
const run = (script, args, env = {}) => {
	const r = Bun.spawnSync([
		process.execPath,
		"--preload",
		PRELOAD,
		path.join(HERE, script),
		...args,
	], {
		env: { ...process.env, CONC: "", DELAY: "", LIMIT: "", WORLD: NOWHERE, LOG: `${NOWHERE}.log`, ...env },
	});
	return { code: r.exitCode, out: r.stdout.toString(), err: r.stderr.toString() };
};
const FO = (slug) => `https://www.freeones.com/${slug}/bio/`, BP = (slug) => `https://www.babepedia.com/babe/${slug}`;
/** A bio page in each site's markup. `rows` are [label, value HTML]; the rest is text that must not be read as one. */
const freeones = (name, ...rows) => ({
	html: `<html><head><title>${name} bio | Read the full profile at FreeOnes</title>
<script>var x = {"a":"Boobs natural","b":"<dt>Cup</dt><dd>ZZ</dd>"}</script></head><body><h1>${name}</h1><dl>${
		rows.map(([k, v]) => `<div><dt class="l"> ${k} </dt> <dd class="v">${v}</dd></div>`).join("\n")
	}</dl><p>Watch Boobs natural 4, Cup A</p></body></html>`,
});
const babepedia = (name, ...rows) => ({
	html: `<title>${name} - Free pics, galleries &amp; more at Babepedia</title>${
		rows.map(([k, v]) =>
			`<div class="info-item">\n<span class="label">${k}:</span> <span class="value">${v}</span>\n</div>`
		).join("\n")
	}<p>Big Boobs: Fake or not</p>`,
});
/** Runs the fetcher in `dir` against `world`; `names` is the roster. */
function fetchAll(site, names, world, { dir = folder(), env = {} } = {}) {
	const files = {
		roster: path.join(dir, "roster.json"),
		world: path.join(dir, "world.json"),
		log: path.join(dir, "log.txt"),
	};
	fs.writeFileSync(files.roster, JSON.stringify(names.map((name) => ({ name }))));
	fs.writeFileSync(files.world, JSON.stringify(world));
	fs.writeFileSync(files.log, "");
	const out = path.join(dir, "deep", "out");
	const r = run("fetch-resumable.mjs", [site, files.roster, out], { WORLD: files.world, LOG: files.log, ...env });
	const file = path.join(out, `${site}.json`);
	const log = fs.readFileSync(files.log, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l));
	return {
		...r,
		dir,
		out,
		file,
		rows: fs.existsSync(file) ? JSON.parse(fs.readFileSync(file, "utf8")) : null,
		asked: log.filter((l) => l.url).map((l) => l.url),
		sleeps: log.filter((l) => "sleep" in l).map((l) => l.sleep),
		summary: r.out.trim() ? JSON.parse(r.out) : null,
	};
}

test("freeones: the url form and the fields", () => {
	const world = {
		[FO("aj-applegate")]: [freeones(
			"AJ Applegate",
			["Boobs", "<a>fake</a>"],
			["Bra", "<b>34C</b>"],
			["Cup", "<a>DDDD</a>"],
			["Bust", "<a>86 cm</a>"],
			["Bust", "<a>34 in</a>"],
			["Height", "<a>157 cm</a>"],
		)],
		[FO("zoe-oneil-st-clair")]: [
			freeones("Zoé O'Neil St-Clair", ["Boobs", "natural"], ["Cup", "N/A"], ["Bra", "N/A"]),
		],
	};
	const r = fetchAll("freeones", ["A.J. Applegate", "Zoé  O'Neil St-Clair", "No Body"], world);
	same(r.code, 0);
	const [a, z, n] = r.rows;
	same([a.boobs, a.cup, a.bra, a.bustCm, a.heightCm, a.found], ["fake", "DDDD", "34C", "86", "157", true]);
	same([z.boobs, z.cup, z.bra], ["natural", null, null], "N/A is no size:");
	same([n.ok, n.found, n.boobs, n.url], [true, false, null, FO("no-body")]);
	same([r.summary.roster, r.summary.answered, r.summary.missing, r.summary.found, r.summary.withFlag], [
		3,
		3,
		0,
		2,
		2,
	]);
});

test("babepedia: the url form, an alias, a note and the search page", () => {
	const world = {
		[BP("A.J._Applegate")]: [{
			...babepedia(
				"AJ Applegate",
				["Bra/cup size", "34C <a>show conversions</a>"],
				["Boobs", "<a>Fake/Enhanced</a>"],
			),
			page: BP("AJ_Applegate"),
		}],
		[BP("Lisa_Ann")]: [
			babepedia("Lisa Ann", ["Bra/cup size", "36DDD show"], ["Boobs", "<a>Real</a> (Removed implants)"]),
		],
		[BP("De_Lite")]: [babepedia("De Lite", ["Bra/cup size", "B"], ["Boobs", "Real/Natural"])],
		[BP("Unsized")]: [babepedia("Unsized", ["Bra/cup size", "N/A"])],
		[BP("Was_Fake")]: [babepedia("Was Fake", ["Boobs", "<a>Fake/Enhanced</a> (Removed implants)"])],
		[BP("No_Brackets")]: [babepedia("No Brackets", ["Boobs", "<a>Fake/Enhanced</a> - removed 2019"])],
		[BP("No_Body")]: [{
			html:
				"<title>Babepedia - Search results for 'No Body'</title><span class=\"label\">Boobs:</span> <span class=\"value\">Real</span>",
			page: "https://www.babepedia.com/search/No%20Body",
		}],
	};
	const names = ["A.J. Applegate", "Lisa Ann", "de Lite", "No Body", "Unsized", "Was Fake", "No Brackets"];
	const r = fetchAll("babepedia", names, world);
	same(r.code, 0);
	same(r.rows.map((x) => [x.found, x.boobs, x.boobsNote ?? null, x.bra]), [
		[true, "fake", null, "34C"],
		[true, "real", "Removed implants", "36DDD"],
		[true, "real", null, "B"],
		[false, null, null, null],
		[true, null, null, null],
		[true, "fake", "Removed implants", null],
		[true, "fake", "removed 2019", null],
	]);
	same(r.rows[0].page, BP("AJ_Applegate"));
});

test("a wall or an empty page that answers 200 is a failure, not an empty bio", () => {
	for (const site of ["freeones", "babepedia"]) {
		for (const html of ["<title>Just a moment...</title>", ""]) {
			const r = fetchAll(site, ["Ann Lee"], { "*": [{ html }] });
			same([r.code, r.rows.map((x) => x.ok), r.summary.missing], [1, [false], 1], `${site} "${html}"`);
			same(r.summary.failed["Ann Lee"], `no bio page: "${html ? "Just a moment..." : ""}"`);
		}
	}
});

test("three failures in a row stop the run", () => {
	const r = fetchAll("freeones", ["A A", "B B", "C C", "D D", "E E"], { "*": [{ status: 403 }] });
	same([r.code, r.asked.length, r.summary.missing], [1, 3, 5]);
	if (!r.err.includes("stopped")) throw new Error(r.err);
});

test("one page at a time, 1.5 s apart, by default", () => {
	const r = fetchAll("freeones", ["A A", "B B"], {
		[FO("a-a")]: [freeones("A A")],
		[FO("b-b")]: [freeones("B B")],
	});
	same(r.sleeps, [1500, 1500]);
});

test("a second run fetches only what is missing, and keeps the rest of the file", () => {
	const world = { "*": [freeones("Any", ["Boobs", "natural"])] };
	const one = fetchAll("freeones", ["A A", "B B"], world);
	const old = [
		{
			name: "Old Url",
			url: "https://www.freeones.com/Old_Url/bio",
			page: "x",
			ok: true,
			found: false,
			boobs: null,
		},
		{ name: "No Page", url: FO("no-page"), ok: true, found: false, boobs: null },
		{ name: "Off Roster", url: "x", ok: true, found: true, boobs: "fake" },
	];
	fs.writeFileSync(one.file, `\uFEFF${JSON.stringify([...one.rows, ...old])}`);
	const two = fetchAll("freeones", ["A A", "B B", "Old Url", "No Page", "C C"], world, { dir: one.dir });
	same(two.asked, [FO("old-url"), FO("no-page"), FO("c-c")]);
	same(two.rows.map((r) => [r.name, r.boobs]), [["A A", "natural"], ["B B", "natural"], ["Old Url", "natural"], [
		"No Page",
		"natural",
	], [
		"Off Roster",
		"fake",
	], ["C C", "natural"]]);
	same([two.summary.answered, two.summary.missing], [5, 0], "only the roster counts:");
	const three = fetchAll("freeones", ["A A", "B B"], world, { dir: one.dir });
	same([three.code, three.asked], [0, []]);
	fs.utimesSync(one.file, 1000, 1000);
	fetchAll("freeones", ["A A", "B B"], world, { dir: one.dir });
	same(fs.statSync(one.file).mtimeMs, 1_000_000, "a run with nothing to fetch keeps the modified time:");
	if (fs.readdirSync(one.out).join() !== "freeones.json") throw new Error(fs.readdirSync(one.out).join());
});

test("rows are saved on the way, not only at the end", () => {
	const names = [..."ABCDEFGHIJKL"].map((c) => `${c} X`), world = { "*": [freeones("Any", ["Boobs", "fake"])] };
	const r = fetchAll("freeones", names, { ...world, [FO("l-x")]: [{ crash: true }] });
	same([r.code, r.rows.length], [9, 10]);
});

/** Runs cups.mjs over rows given as { name: [freeones fields, babepedia fields] }; null is no page. */
function cross(world, { roster = Object.keys(world), drop = {} } = {}) {
	const dir = folder();
	fs.writeFileSync(path.join(dir, "roster.json"), JSON.stringify(roster.map((name) => ({ name }))));
	for (const [i, site] of ["freeones", "babepedia"].entries()) {
		const rows = Object.entries(world).filter(([name]) => drop[site] !== name)
			.map(([name, sides]) => ({
				name,
				url: `https://${site}/${encodeURIComponent(name)}`,
				page: `https://${site}/${encodeURIComponent(name)}`,
				ok: true,
				found: Boolean(sides[i]),
				...sides[i],
			}));
		fs.writeFileSync(path.join(dir, `${site}.json`), JSON.stringify(rows));
	}
	const r = run("cups.mjs", [path.join(dir, "roster.json"), dir]);
	const read = (f) => (fs.existsSync(path.join(dir, f)) ? fs.readFileSync(path.join(dir, f), "utf8") : "");
	const [head, ...lines] = read("cups.csv").trimEnd().split("\n").map((l) => l.split(","));
	return {
		...r,
		dir,
		csv: read("cups.csv"),
		report: read("cups-report.md"),
		rows: lines.map((l) => Object.fromEntries(l.map((v, i) => [head[i], v]))),
	};
}
const section = (report, title) =>
	report.split(`## ${title}`)[1].split("\n## ")[0].split("\n").slice(1).filter(Boolean);

test("cups: agree, single, conflict, unknown and noted", () => {
	const r = cross({
		Agree: [{ boobs: "natural", cup: "D" }, { boobs: "real", bra: "34D" }],
		Single: [{ boobs: "fake", cup: null }, null],
		Conflict: [{ boobs: "fake", cup: "D" }, { boobs: "real", bra: "34DD" }],
		Unknown: [null, null],
		Noted: [{ boobs: "fake", cup: "D" }, { boobs: "real", boobsNote: "Removed implants", bra: "36D" }],
		NotedOnly: [null, { boobs: "fake", boobsNote: "x", bra: null }],
		Enhanced: [null, { boobs: "enhanced", bra: null }],
	});
	same(r.code, 0);
	same(r.rows.map((x) => [x.name, x.cup_status, x.final_cup, x.boobs_status, x.final_boobs]), [
		["Agree", "agree", "D", "agree", "natural"],
		["Single", "unknown", "", "single", "fake"],
		["Conflict", "conflict", "", "conflict", ""],
		["Unknown", "unknown", "", "unknown", ""],
		["Noted", "agree", "D", "noted", ""],
		["NotedOnly", "unknown", "", "noted", ""],
		["Enhanced", "unknown", "", "single", "fake"],
	]);
	same(section(r.report, "Conflicts"), ["- Conflict: cup D/DD, flag fake/natural"]);
	same(section(r.report, "Flag with a note").length, 2);
	same(section(r.report, "Unknown on both"), ["- Unknown"]);
	same(section(r.report, "Not fetched"), ["none"]);
});

const wanted = process.argv[2]?.toLowerCase() ?? "";
const chosen = CASES.filter(([name]) => name.toLowerCase().includes(wanted));
let bad = 0;
for (const [name, fn] of chosen) {
	try {
		fn();
		console.log(`ok    ${name}`);
	} catch (e) {
		bad++;
		console.log(`FAIL  ${name}\n      ${e.message}`);
	}
}
fs.rmSync(ROOT, { recursive: true, force: true, maxRetries: 5 });
console.log(`${chosen.length - bad} of ${chosen.length} passed`);
process.exitCode = bad || !chosen.length ? 1 : 0;
