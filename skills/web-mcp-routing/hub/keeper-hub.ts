// What the keeper does with the Hub: says which version is installed, asks the check address, starts the Hub's process,
// proves that a process is it, and stops it.
import { existsSync } from "node:fs";
import { join } from "node:path";
import { type HubRecord, save, state, tell } from "./keeper-state";
import { folder, log } from "./log";
import { notices } from "./says";
import { config } from "./settings";
import { versionOf } from "./version";
import { isRunning, processOf, reach } from "./windows";

/** What the check address says. */
export type Answer = { name: string; version: string; calls?: number; faults: { service: string; file: string }[] };

/** What the check address answers, or nothing when the answer is no Hub's or none comes in time. */
export async function ask(): Promise<Answer | undefined> {
	try {
		const r = await fetch(`http://127.0.0.1:${config.port}/check`, {
			signal: AbortSignal.timeout(config.checkMs),
			// Bun sends even a loopback address to a proxy named in the environment. Its types leave `false` out.
			proxy: false,
		} as object);
		const answer = (await r.json()) as Answer;
		return answer.name === "web-data-hub" && Array.isArray(answer.faults) ? answer : undefined;
	} catch {
		return undefined;
	}
}

const hubFile = join(import.meta.dir, "hub.ts");

/** The version of the installed files; nothing while there is no Hub among them, or one cannot be read, as in the middle
 *  of an install. */
export function installedVersion(): string | undefined {
	try {
		return existsSync(hubFile) ? versionOf(import.meta.dir) : undefined;
	} catch {
		return undefined;
	}
}

/** Throws while there is no Hub to start, as in the middle of an install: the next check tries again. */
export function start(now: number) {
	if (!existsSync(hubFile)) throw new Error(`there is no Hub in ${import.meta.dir}`);
	const version = installedVersion();
	// Detached, so that it outlives this check; no window, and no hold on the installed folder, which an update replaces.
	const child = Bun.spawn([process.execPath, config.script ?? hubFile], {
		cwd: folder,
		// Bun lets 256 requests of a process be under way at once, and each app's listening stream is one: tool calls
		// would wait behind them while the check address still answers.
		// https://bun.com/docs/runtime/networking/fetch
		// The version is read before the Hub loads: files replaced in between then only cost it one more restart, while a
		// Hub that read it itself could take the new files' version for that of the old ones it has loaded.
		env: { ...process.env, BUN_CONFIG_MAX_HTTP_REQUESTS: "2000", HUB_VERSION: version },
		detached: true,
		stdio: ["ignore", "ignore", "ignore"],
		windowsHide: true,
	});
	child.unref();
	log(`keeper: started the Hub, process ${child.pid}`);
	state.hub = { pid: child.pid, at: now, version };
	save(); // at once: a Hub that is not on record could never be replaced
	noteStartTime(state.hub);
}

/** The start time, with the number, is what proves later that a process is this Hub. */
export function noteStartTime(hub: HubRecord) {
	hub.started = processOf(hub.pid)?.started;
	save();
}

/** Whether the Hub on record may still be running. Without a start time, any process with its number passes that this
 *  one may signal. */
export function stillThere({ pid, started }: HubRecord): boolean {
	const kill = reach(pid);
	if (kill === "gone") return false;
	if (kill === "open" && !started) return true;
	const found = processOf(pid);
	if (found && !found.started) {
		// Neither to be signalled nor asked its start time: another user's, which has got the number, as after a restart
		// of the PC. A Hub that runs elevated tells its start time.
		if (kill === "refused") return false;
		// Taken for ended, a frozen Hub would be off the record and never replaced: look again at the next check.
		throw new Error(`the start time of process ${pid} could not be read`);
	}
	return !!found && (!started || found.started === started);
}

/** Forget the Hub on record, so that the next step, or the next check, starts one. */
export function forget() {
	delete state.hub;
	delete state.missedAt;
	save();
}

/** Stops a process that is proven to be the Hub. False when Windows refuses, as for one that runs elevated: the owner is
 *  then told, once of each, as every check would find it again. */
export async function stop(pid: number): Promise<boolean> {
	try {
		process.kill(pid);
	} catch (error) {
		const { code } = error as { code?: string };
		if (code === "ESRCH") return true; // it has just ended by itself
		if (code !== "EPERM") throw error;
		if (state.unstoppable !== pid) {
			log(`keeper: the Hub, process ${pid}, may not be stopped, and is left as it is`);
			await tell(notices.unstoppable(pid), () => (state.unstoppable = pid));
		}
		return false;
	}
	// Its port is free only once it has gone.
	for (let i = 0; i < 100 && isRunning(pid); i++) await Bun.sleep(50);
	if (isRunning(pid)) throw new Error(`the Hub, process ${pid}, could not be stopped`);
	return true;
}
