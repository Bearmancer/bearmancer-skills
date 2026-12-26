#!/usr/bin/env bun
// The command `key-rotator`, by which the owner, or a program of the owner's that updates bun or this one, runs the
// Hub, holds it off for a while or takes it away. task.ps1 does what concerns the scheduled task.
import { rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { folder } from "./log";
import { config } from "./settings";
import { listenerOn, runScript } from "./windows";

const usage = `Usage: key-rotator <command>

  start   register the scheduled task that keeps the Hub running, and wait until the Hub answers
  stop    stop the Hub, cutting off the calls that run, and hold it off until the next start, for 90 minutes at most
  remove  remove the scheduled task; a running Hub is left alone`;

/** launch.js runs no keeper while this file is there and younger than its HOLD_MS. */
const hold = join(folder, "keeper.hold");

/** Not waited for in one piece, as `spawnSync` would: `stop` must hear of Ctrl+C meanwhile. */
function task(...args: string[]): Promise<number> {
	const script = runScript(join(import.meta.dir, "task.ps1"), ...args);
	return Bun.spawn(script, { stdio: ["ignore", "inherit", "inherit"] }).exited;
}

/** The process on the port, unless it is another program's. One that cannot be looked into may be a Hub that runs
 *  elevated. */
function hubOnPort(): number | undefined {
	const found = listenerOn(config.port);
	return found && (found.sameProgram || !found.started) ? found.pid : undefined;
}

/** Stops the Hub on record as the keeper does, once no keeper runs that would start another. False when one goes on. */
async function stopHub(): Promise<boolean> {
	console.log("Waiting until no check of the Hub runs");
	if (await task("-Wait")) return false; // it has said why
	// Loaded only now, as it reads the record of the last check when it loads.
	const { forget, stillThere, stop } = await import("./keeper-hub");
	const { state } = await import("./keeper-state");
	const { hub } = state;
	// Without a start time on record the process with its number may be any program: it is not touched.
	const left = hub?.started && stillThere(hub) && !(await stop(hub.pid)) ? hub.pid : hubOnPort();
	if (left) {
		console.error(`The Hub goes on: process ${left} cannot be proven to be the keeper's, or may not be stopped.`);
		return false;
	}
	forget(); // so that the next check takes its end for no crash
	return true;
}

/** What ends a command from outside: Ctrl+C, Ctrl+Break and a terminal that is closed. */
const interrupts = ["SIGINT", "SIGBREAK", "SIGHUP"] as const;

const commands = new Map<string, () => number | Promise<number>>([
	["start", () => {
		rmSync(hold, { force: true });
		return task();
	}],
	["stop", async () => {
		// A Hub that goes on needs its keeper.
		const letGo = () => rmSync(hold, { force: true });
		for (const interrupt of interrupts) {
			process.on(interrupt, () => {
				letGo();
				console.error("Interrupted: the Hub is not held off.");
				process.exit(1);
			});
		}
		// Never empty: writing nothing over an old one might leave its old time.
		writeFileSync(hold, new Date().toISOString());
		let stopped = false;
		try {
			stopped = await stopHub();
		} finally {
			if (!stopped) letGo();
		}
		return stopped ? 0 : 1;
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
