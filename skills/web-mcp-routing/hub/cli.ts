#!/usr/bin/env bun
// The command `web-data-hub`, by which the owner, or a program of the owner's that updates bun or this one, runs the
// Hub, holds it off for a while or takes it away. task.ps1 does what concerns the scheduled task.
import { rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { folder } from "./log";
import { powershell } from "./windows";

const usage = `Usage: web-data-hub <command>

  start   register the scheduled task that keeps the Hub running, and wait until the Hub answers
  stop    stop the Hub and hold it off until the next start, for 90 minutes at most
  remove  remove the scheduled task; a running Hub is left alone`;

/** launch.js runs no keeper while this file is there and not yet 90 minutes old. */
const hold = join(folder, "keeper.hold");

function task(...args: string[]): number {
	const script = [...powershell, "-ExecutionPolicy", "Bypass", "-File", join(import.meta.dir, "task.ps1"), ...args];
	const { exitCode } = Bun.spawnSync(script, { stdio: ["ignore", "inherit", "inherit"] });
	return exitCode ?? 1; // no code of its own: it was ended from outside
}

/** Stops the Hub on record as the keeper does, once no keeper runs that would start another. */
async function stopHub(): Promise<number> {
	const code = task("-Wait");
	if (code) return code;
	// Loaded only now, as it reads the record of the last check when it loads.
	const { ask, forget, stillThere, stop } = await import("./keeper-hub");
	const { state } = await import("./keeper-state");
	if (state.hub && stillThere(state.hub) && await stop(state.hub.pid)) forget();
	if (!(await ask())) return 0;
	console.error("The Hub still answers: the keeper cannot prove it to be its own, or may not stop it.");
	return 1;
}

const commands = new Map<string, () => number | Promise<number>>([
	["start", () => {
		rmSync(hold, { force: true });
		return task();
	}],
	["stop", async () => {
		writeFileSync(hold, "");
		let code = 1;
		try {
			code = await stopHub();
		} finally {
			// A Hub that goes on needs its keeper.
			if (code) rmSync(hold, { force: true });
		}
		return code;
	}],
	["remove", () => task("-Remove")],
]);
const [name = "", ...rest] = process.argv.slice(2);
const command = commands.get(name);
if (!command || rest.length) {
	console.error(usage);
	process.exit(1);
}
process.exit(await command());
