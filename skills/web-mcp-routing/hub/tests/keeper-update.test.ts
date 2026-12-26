// The keeper moves the Hub to what is installed, with the real Hub in a throwaway home folder and a stand-in service.
import { expect, onTestFinished, test } from "bun:test";
import { readdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { versionOf } from "../version";
import { hubEnded, kept, MINUTE, setState, T, updateRig } from "./keeper-harness";
import { standIn } from "./stand-in";

/** A service whose tool calls wait until the test lets them go, and whose listening stream stays open. */
function heldService() {
	const held = Promise.withResolvers<void>();
	const server = Bun.serve({
		hostname: "127.0.0.1",
		port: 0,
		idleTimeout: 0,
		async fetch(req) {
			if (req.method === "GET") {
				const open = new ReadableStream({
					start: (out) => out.enqueue(new TextEncoder().encode(": open\n\n")),
				});
				return new Response(open, { headers: { "content-type": "text/event-stream" } });
			}
			await held.promise;
			return Response.json({ jsonrpc: "2.0", id: 7, result: { content: [{ type: "text", text: "done" }] } });
		},
	});
	onTestFinished(() => server.stop(true));
	return { url: `http://127.0.0.1:${server.port}`, release: held.resolve };
}

const search = (port: number) =>
	fetch(`http://127.0.0.1:${port}/tavily`, {
		method: "POST",
		body: JSON.stringify({ jsonrpc: "2.0", id: 7, method: "tools/call", params: { name: "tavily_search" } }),
	});

test("the Hub runs from the installed files, and once started it needs none of them", async () => {
	const stand = standIn();
	onTestFinished(() => stand.stop());
	stand.accounts.set("tvly-made-up-update", { name: "first" });
	const { start, installed, install, launch, tick, pid, home, port, log, notices } = updateRig(stand.url);
	expect((await start()).version).toBe(versionOf(installed));
	const first = pid();

	rmSync(installed, { recursive: true }); // as an update that removes the folder before it writes the new one
	expect(await (await search(port)).text()).toContain("answer from first");
	expect((await fetch(`http://127.0.0.1:${port}/check`, { method: "POST" })).status).toBe(200);
	await launch(1); // there is no keeper to run
	install();
	await tick(2);

	expect(pid()).toBe(first!);
	expect(log().match(/started/g)).toHaveLength(1);
	expect(notices()).toEqual([]);
	// Nothing of the program is copied: the Hub's own folder holds its state and its log.
	const own = readdirSync(join(home, ".rigor", "hub"), { withFileTypes: true });
	expect(own.filter((entry) => !entry.isFile() || !/\.(json|log)$/.test(entry.name))).toEqual([]);
});

test("what Bun notes in the installed folder at every commit is no update", async () => {
	const { start, installed, tick, pid, log } = updateRig();
	writeFileSync(join(installed, ".bun-tag"), "1111111111111111111111111111111111111111");
	await start();
	const first = pid();

	writeFileSync(join(installed, ".bun-tag"), "2222222222222222222222222222222222222222");
	for (const minute of [1, 2, 3]) await tick(minute);

	expect(pid()).toBe(first!);
	expect(log()).not.toContain("restarting");
});

test("an update takes over once the files are the same at two checks in a row", async () => {
	const { start, tick, change, hub, notices } = updateRig();
	const { version: old } = await start();

	change("says.ts");
	await tick(1);
	const next = change("plain.ts"); // the install had not finished
	await tick(2);
	expect((await hub()).version).toBe(old);
	await tick(3);

	expect((await hub()).version).toBe(next);
	expect(notices()).toEqual([]);
});

test("a restart for an update is no crash", async () => {
	const { start, tick, change, hub, home, notices } = updateRig();
	await start();
	const crashes = [T + MINUTE, T + 2 * MINUTE]; // one more would show the notification
	setState(home, (state) => (state.crashes = crashes));

	const next = change("says.ts");
	for (const minute of [3, 4, 5]) await tick(minute);

	expect((await hub()).version).toBe(next);
	expect(kept(home).crashes).toEqual(crashes);
	expect(notices()).toEqual([]);
});

test("a Hub whose files are replaced while it loads is restarted on the new ones", async () => {
	const { start, installed, tick, change, hub } = updateRig();
	// It has read its files by the time it runs this line, which changes them once.
	change("fatal.ts", (text) =>
		`import { writeFileSync } from "node:fs";
		writeFileSync(import.meta.dir + "/late.txt", "");
		${text}`);
	expect((await start()).version).not.toBe(versionOf(installed));

	await tick(1);
	await tick(2);

	expect((await hub()).version).toBe(versionOf(installed));
});

test("an installed folder without its Hub, as in the middle of an install, is left alone", async () => {
	const { start, installed, install, tick, change, pid, hub, log, notices } = updateRig();
	await start();
	const first = pid();
	rmSync(join(installed, "hub.ts"));

	await tick(1);
	await tick(2);
	expect(pid()).toBe(first!);
	expect(log()).not.toContain("failed");
	expect(log().match(/the installed files cannot be read/g)).toHaveLength(1);
	expect(notices()).toEqual([]);
	install();
	const next = change("says.ts");
	await tick(3);
	await tick(4);

	expect((await hub()).version).toBe(next);
});

test("a keeper that lacks one of its files at one check leaves the Hub alone, and the next check goes on", async () => {
	const { start, installed, install, launch, tick, pid, log, notices } = updateRig();
	await start();
	const first = pid();

	rmSync(join(installed, "notify.ts"));
	expect(await launch(1)).not.toBe(0);
	install();
	await tick(2);

	expect(pid()).toBe(first!);
	expect(log()).not.toContain("ended");
	expect(notices()).toEqual([]);
});

test("a Hub that ends while an install is half written is no crash, and the next check starts the new one", async () => {
	const rig = updateRig();
	const { start, crash, tick, change, hub, home } = rig;
	await start();

	change("forward.ts", () => "this is half a file (\n");
	await crash();
	await tick(1);
	await hubEnded(rig);
	const next = change("forward.ts", () => "export const forward = () => new Response();\n");
	await tick(2);

	expect((await hub()).version).toBe(next);
	expect(kept(home).crashes ?? []).toEqual([]);
});

test("while there is no Hub to start, the check fails, and the next one goes on", async () => {
	const { start, crash, installed, install, launch, tick, hub, home, log, notices } = updateRig();
	await start();
	await crash();
	rmSync(join(installed, "hub.ts"));

	expect(await launch(1)).toBe(2);
	// Windows may give the folder's short name to the test and its long one to the keeper.
	expect(log()).toMatch(/failed: there is no Hub in \S+installed/);
	install();
	await tick(2);

	expect((await hub()).version).toBe(versionOf(installed));
	expect(kept(home).crashes ?? []).toEqual([]);
	expect(notices()).toEqual([]);
});

test("an update waits until no call is running", async () => {
	const service = heldService();
	const { start, tick, change, hub, port } = updateRig(service.url);
	const { version: old } = await start();
	const call = search(port);
	while ((await hub()).calls !== 1) await Bun.sleep(20);

	const next = change("says.ts");
	await tick(1);
	await tick(2);
	expect((await hub()).version).toBe(old);
	service.release();
	expect(await (await call).text()).toContain("done");
	await tick(3);

	expect((await hub()).version).toBe(next);
});

test("an app's open listening stream does not hold up an update", async () => {
	const service = heldService();
	const { start, tick, change, hub, port } = updateRig(service.url);
	await start();
	const stream = await fetch(`http://127.0.0.1:${port}/tavily`, { headers: { accept: "text/event-stream" } });
	expect(stream.status).toBe(200);

	const next = change("says.ts");
	await tick(1);
	await tick(2);

	expect((await hub()).version).toBe(next);
	await stream.body!.cancel().catch(() => {}); // it went with the old Hub
});

test("files seen again within 30 seconds, or after the clock was set back, are not yet seen twice", async () => {
	const { start, tick, change, hub } = updateRig();
	const { version: old } = await start();
	const next = change("says.ts");

	await tick(60);
	await tick(1);
	await tick(1.45);
	expect((await hub()).version).toBe(old);
	await tick(1.5);

	expect((await hub()).version).toBe(next);
});

test("a new version that never answers ends in the notification that the Hub keeps crashing", async () => {
	const { start, tick, change, log, logFile, notices } = updateRig();
	await start();

	change("hub.ts", () => "setInterval(() => {}, 1000);\n");
	// Two checks move the Hub to it, and each two after that find it silent and replace it.
	for (const minute of [1, 2, 3, 4, 5, 6, 7]) await tick(minute);
	expect(notices()).toEqual([]);
	await tick(8);

	expect(notices()).toEqual([`The Hub keeps crashing: 3 times within ten minutes. See ${logFile}.`]);
	expect(log().match(/replaced the Hub/g)).toHaveLength(3);
}, 30_000);

test("a new version that keeps crashing ends in the notification, stays, and gives way to a fix", async () => {
	const rig = updateRig();
	const { start, tick, change, hub, logFile, notices } = rig;
	await start();
	const good = change("says.ts");

	change("hub.ts", (text) => `process.exit(1);\n${text}`);
	await tick(1);
	for (const minute of [2, 3, 4]) {
		await tick(minute);
		await hubEnded(rig);
	}
	expect(notices()).toEqual([]);
	await tick(5);
	await hubEnded(rig);
	expect(notices()).toEqual([`The Hub keeps crashing: 3 times within ten minutes. See ${logFile}.`]);
	expect(change("hub.ts", (text) => text.replace("process.exit(1);\n", ""))).toBe(good);
	await tick(6);

	expect((await hub()).version).toBe(good);
	expect(notices()).toHaveLength(1);
}, 30_000);
