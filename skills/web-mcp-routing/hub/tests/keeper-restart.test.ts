// The moment of the restart for an update: when the keeper stops the Hub, and when it leaves it.
import { expect, onTestFinished, test } from "bun:test";
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { holderOf, isRunning, processOf } from "../windows";
import { refusing, setState, stateOf, T, updateRig } from "./keeper-harness";

test("while the state cannot be written, the Hub is not restarted", async () => {
	const { start, change, tick, hub, home, log } = updateRig();
	const { version: old } = await start();
	change("says.ts");
	await tick(1);
	mkdirSync(`${stateOf(home)}.tmp`);

	await tick(2);
	await tick(3);

	expect((await hub()).version).toBe(old);
	expect(log()).not.toContain("restarting");
});

test("only no such process says that a process has ended", () => {
	expect(isRunning(4)).toBe(true); // Windows itself, which no program may open
	expect(isRunning(Bun.spawnSync([process.execPath, "-e", ""]).pid)).toBe(false);
});

test("a Hub that listens and seems to have ended is not restarted", async () => {
	const { start, change, tick, checkBy, hub, port, log } = updateRig();
	const { version: old } = await start();
	change("says.ts");
	await tick(1);
	// Running at the check's first look, and gone at the restart's.
	await checkBy(
		2,
		`
		const kill = process.kill.bind(process);
		let looks = 0;
		process.kill = (pid, signal) => {
			if (pid === ${holderOf(port)} && signal === 0 && ++looks > 1) {
				throw Object.assign(new Error("gone"), { code: "ESRCH" });
			}
			return kill(pid, signal);
		};
	`,
	);

	expect((await hub()).version).toBe(old);
	expect(log()).not.toContain("restarting");
});

test("the Hub is stopped right after it has said that no call runs", async () => {
	const { start, change, tick, checkBy, hub, home, port } = updateRig();
	await start();
	const next = change("says.ts");
	await tick(1);
	const events = join(home, "events");

	await checkBy(
		2,
		`
		import { writeFileSync } from "node:fs";
		const events = [];
		const kill = process.kill.bind(process);
		process.kill = (pid, signal) => {
			if (pid === ${holderOf(port)}) events.push(signal === 0 ? "looked" : "stopped");
			return kill(pid, signal);
		};
		const ask = globalThis.fetch;
		globalThis.fetch = (...args) => (events.push("asked"), ask(...args));
		process.on("exit", () => writeFileSync(${JSON.stringify(events)}, events.join()));
	`,
	);

	expect(readFileSync(events, "utf8")).toContain("asked,stopped");
	expect((await hub()).version).toBe(next);
});

test("the Hub is not restarted while another process than the one on record listens", async () => {
	const { start, change, tick, crash, home, port, log } = updateRig();
	await start();
	await crash();
	// It says what the Hub would, with no call running.
	const answer = { name: "web-data-hub", version: "000000000000", calls: 0, faults: [] };
	const other = Bun.serve({ hostname: "127.0.0.1", port, fetch: () => Response.json(answer) });
	onTestFinished(() => other.stop(true));
	// The process on record, which does not listen.
	const bystander = Bun.spawn([process.execPath, "-e", "setTimeout(() => {}, 30_000)"]);
	onTestFinished(async () => {
		bystander.kill();
		await bystander.exited;
	});
	setState(home, (state) => (state.hub = { pid: bystander.pid, at: T, started: processOf(bystander.pid)!.started }));
	change("says.ts");

	await tick(1);
	await tick(2);

	expect(isRunning(bystander.pid)).toBe(true);
	expect(log()).not.toContain("restarting");
});

test("a Hub that may not be stopped is not restarted, and the owner is told once", async () => {
	const { start, change, tick, checkBy, hub, port, log, notices } = updateRig();
	const { version: old } = await start();
	change("says.ts");
	await tick(1);
	const pid = holderOf(port)!;

	await checkBy(2, refusing(pid));
	await checkBy(3, refusing(pid));

	expect((await hub()).version).toBe(old);
	expect(notices()).toEqual([expect.stringContaining(`(process ${pid}) cannot be stopped`)]);
	expect(log()).not.toContain("restarting");
});
