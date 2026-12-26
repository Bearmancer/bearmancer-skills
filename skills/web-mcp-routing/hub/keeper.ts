// The keeper: one short check, which the scheduled task (task.ps1) runs at log on and every minute, by launch.js. It
// ends with one of its own exit codes. Bun ends with 1 when it cannot run the keeper, and so does the keeper when it
// takes too long: launch.js then tells the owner.
//
// It and the Hub run from the installed files, the folder it is in, which an update replaces while they run. The Hub is
// restarted on files that differ from its own once they are the same at two checks in a row and no call runs.
import { Worker } from "node:worker_threads";
import { type Answer, ask, forget, installedVersion, noteStartTime, start, stillThere, stop } from "./keeper-hub";
import {
	APART_MS,
	type HubRecord,
	NOTICE_GAP_MS,
	save,
	state,
	tell,
	tellOfUnsaved,
	untold,
	within,
} from "./keeper-state";
import { log, logFile } from "./log";
import { notices } from "./says";
import { config } from "./settings";
import { holderOf, listenerOn, loggedOnAt, processOf } from "./windows";

/** The keeper's own exit codes, which launch.js knows too: it has done its check to the end and shown every notification,
 *  or it has not, and has told of that itself as far as it could. */
const DONE = 0;
const FAILED = 2;

/** Two checks without an answer count as two in a row only when less than this apart. */
const MISS_MS = 3 * 60_000;
/** Three crashes within ten minutes are worth a notification, at most one an hour. */
const CRASHES = 3;
const CRASH_SPAN_MS = 10 * 60_000;

const recentCrashes = (now: number) => (state.crashes ?? []).filter((at) => within(at, CRASH_SPAN_MS, now));

/** The logon time only tells one end from another: a reading that fails must not leave the Hub down. */
function logonTime() {
	try {
		return loggedOnAt();
	} catch (error) {
		log(`keeper: the logon time could not be read: ${(error as Error).message.split(/\r?\n/)[0]}`);
		return undefined;
	}
}

/** The Hub ended by itself or was replaced. That is a crash only when the installed files are still those it was started
 *  from: else it may have been started from an install that was half written. */
function died({ version }: HubRecord, now: number) {
	if (version === installedVersion()) state.crashes = [...recentCrashes(now), now];
}

/** The Hub on record is gone, and the keeper did not stop it. */
function ended(hub: HubRecord, now: number) {
	const { pid, at, blind } = hub;
	// Logging off and restarting the PC end it too, and are no crash.
	const logonAt = logonTime();
	// A logon after now, by a clock that has since been set back, tells nothing.
	if (logonAt !== undefined && logonAt <= now && at < logonAt) {
		log(`keeper: the Hub, process ${pid}, ended with an earlier logon`);
	} else {
		log(`keeper: the Hub, process ${pid}, ended`);
		// One started blind that never answered may only have found the port taken.
		if (!blind) died(hub, now);
	}
	forget();
}

async function replace(hub: HubRecord, now: number) {
	const { pid } = hub;
	if (!(await stop(pid))) return;
	log(`keeper: replaced the Hub, process ${pid}, which gave no answer at two checks in a row`);
	died(hub, now);
	forget();
	start(now);
}

async function tellOfCrashes(now: number) {
	const { length } = recentCrashes(now);
	if (length < CRASHES || within(state.crashNoticeAt, NOTICE_GAP_MS, now)) return;
	await tell(notices.keepsCrashing(length, logFile), () => (state.crashNoticeAt = now));
}

function logOnce(line: string) {
	if (state.logged === line) return;
	log(line);
	state.logged = line;
	save();
}

/** The keeper can do nothing about this process: the owner is told once of its number. */
async function tellOfProcess(pid: number, line: string, notice: string) {
	if (state.toldOf === pid) return;
	logOnce(line);
	await tell(notice, () => (state.toldOf = pid));
}

/** Another program has the port: it is named once, and left alone. */
async function tellOfForeign(pid: number) {
	const program = processOf(pid)?.name;
	const notice = notices.portHeld(config.port, program, pid);
	if (!program) {
		const line = `keeper: port ${config.port} is held by process ${pid}, which cannot be named`;
		// One that has ended since the port was read cannot be named either, so the first check only logs it.
		if (state.logged !== line) return logOnce(line);
		return tellOfProcess(pid, line, notice);
	}
	if (program === state.named) return;
	logOnce(`keeper: port ${config.port} is held by another program: ${program} (process ${pid})`);
	await tell(notice, () => (state.named = program));
}

/** By all the keeper knows this is its Hub, frozen, but it cannot prove it: only the owner can end it. */
const tellOfStuck = (pid: number) =>
	tellOfProcess(
		pid,
		`keeper: process ${pid} cannot be proven to be the Hub, and is left as it is`,
		notices.frozenUnproven(pid),
	);

/** A fault is told once, when two checks in a row have seen it: one check alone may catch a file half saved. */
async function tellOfFaults(faults: Answer["faults"]) {
	const known = state.faults ?? {};
	state.faults = Object.fromEntries(faults.map(({ file }) => [file, known[file] ?? "seen"]));
	save();
	for (const { service, file } of faults) {
		if (known[file] !== "seen") continue;
		await tell(notices.keysUnread(service, file), () => (state.faults![file] = "told"));
	}
}

/** A check without an answer breaks the row: only what was already told is still known. */
function forgetSeenFaults() {
	state.faults = Object.fromEntries(Object.entries(state.faults ?? {}).filter(([, known]) => known === "told"));
	save();
}

/** A Hub that answers and is not on record, as when the keeper's state was lost, is taken on record, so that it is
 *  replaced when it freezes. The name in its answer is only a claim, and what is on record may be stopped: the process
 *  on the port must also run this bun, as every Hub that a keeper starts does. */
function takeOnRecord(version: string, now: number) {
	const found = listenerOn(config.port);
	if (!found?.started || !found.sameProgram) return;
	const { pid, started } = found;
	log(`keeper: the Hub that answers, process ${pid}, is now on record`);
	state.hub = { pid, at: now, version, started };
	save();
}

async function answered({ version, faults }: Answer, now: number) {
	delete state.missedAt;
	delete state.named;
	delete state.toldOf;
	delete state.logged;
	// Saved before any notification, so that one that fails does not undo what this check saw.
	save();
	const { hub } = state;
	if (hub) {
		// Another Hub may be the one that answered, even one that has got the number on record.
		if (!stillThere(hub)) ended(hub, now);
		else {
			delete hub.blind;
			if (!hub.started && holderOf(config.port) === hub.pid) noteStartTime(hub);
		}
	}
	if (!state.hub) takeOnRecord(version, now);
	// The look at the Hub is over, and each notification that does show may take its time.
	looked();
	await tellOfFaults(faults);
}

/** The check of the Hub on the port, which starts or replaces it. Returns the answer when there was one. */
async function check(now: number): Promise<Answer | undefined> {
	const answer = await ask();
	if (answer) {
		await answered(answer, now);
		return answer;
	}
	forgetSeenFaults();
	if (state.hub && !stillThere(state.hub)) ended(state.hub, now);
	let holder: number | undefined;
	try {
		holder = holderOf(config.port);
	} catch (error) {
		// A Hub that finds the port taken ends itself, so none is kept down by what only netstat would tell. Such an end
		// is not counted, and two processes a minute would be of no use.
		if (!state.hub && !within(state.blindAt, APART_MS, now)) {
			state.blindAt = now;
			start(now);
			state.hub!.blind = true;
			save();
		}
		throw error;
	}
	if (holder && holder !== state.hub?.pid) {
		await tellOfForeign(holder);
		return;
	}
	if (!holder && (state.named || state.logged)) {
		delete state.named;
		delete state.logged;
		save();
	}
	// Nothing listens, so a Hub without a start time on record is taken to have gone: what has its number is left alone.
	if (!holder && state.hub && !state.hub.started) ended(state.hub, now);
	if (!state.hub) {
		start(now);
		return;
	}
	const { hub } = state;
	const { pid, started } = hub;
	// The PC may have slept between two checks, so a miss long ago does not count. One seconds ago is the same miss.
	const missed = within(state.missedAt, MISS_MS, now);
	const second = missed && now - state.missedAt! >= APART_MS;
	// Without its start time a process cannot be proven to be the Hub, so it is never stopped.
	if (second && started) {
		await replace(hub, now);
		return;
	}
	if (missed && !second) return;
	if (!second) log(`keeper: the Hub, process ${pid}, gave no answer`);
	state.missedAt = now;
	save();
	if (second) await tellOfStuck(pid);
}

/** Restarts the Hub that has answered on the installed files, once these have differed from its own, and been the same,
 *  at two checks in a row. */
async function update({ version: running }: Answer, now: number) {
	const version = installedVersion();
	if (!version) {
		// Said once: the Hub goes on, and nothing else would tell why no update comes.
		if (!state.unreadable) log("keeper: the installed files cannot be read, so no update comes from them");
		state.unreadable = true;
		delete state.seen;
		return;
	}
	delete state.unreadable;
	if (version === running) {
		delete state.seen;
		return;
	}
	// A half-finished install differs from one check to the next. After the clock is set back, it is seen anew.
	if (state.seen?.version !== version || now < state.seen.at) {
		state.seen = { version, at: now };
		return;
	}
	if (now - state.seen.at < APART_MS) return;
	const { hub } = state;
	// What listens must be the Hub on record, and proven to be it.
	if (!hub?.started || !stillThere(hub) || holderOf(config.port) !== hub.pid) return;
	// While the state cannot be written, the new Hub could not be put on record.
	if (!save()) return;
	// Asked last, so that the stop follows its answer at once.
	if ((await ask())?.calls !== 0 || !(await stop(hub.pid))) return;
	log(`keeper: restarting the Hub on version ${version}`);
	delete state.seen;
	forget();
	start(now);
}

/** A failure is logged once, however many checks in a row it lasts. */
function noteFailure({ message }: Error) {
	if (state.failed === message) return;
	log(`keeper: failed: ${message}`);
	state.failed = message;
	state.failedAt = config.now;
	delete state.toldFailed;
}

/** A check that cannot be done to the end would say so only in the log. Told once, when it has failed so for 30 s. */
async function tellOfFailedCheck() {
	const { failed, failedAt, toldFailedAt } = state;
	if (state.toldFailed === failed || within(failedAt, APART_MS, config.now)) return;
	if (within(toldFailedAt, NOTICE_GAP_MS, config.now)) return;
	await tell(notices.checkFails(failed!.split(/\r?\n/)[0]!, logFile), () => {
		state.toldFailed = failed;
		state.toldFailedAt = config.now;
	});
}

/** A keeper that hangs would keep the next check from running: after this long it ends itself with 1. The timer has a
 *  thread of its own, which runs also while this one is busy. Returns what calls it off. */
function endAfter(ms: number): () => void {
	try {
		const timer = new Worker(`setTimeout(() => process.kill(process.pid), ${ms})`, { eval: true });
		timer.unref();
		return () => void timer.terminate();
	} catch (error) {
		log(`keeper: no time limit can be set: ${(error as Error).message}`);
		return () => {};
	}
}

const looked = endAfter(config.checkLimitMs);
endAfter(config.limitMs);

try {
	const answer = await check(config.now);
	looked();
	// After the check, so that a new Hub does not wait for the notification.
	await tellOfCrashes(config.now);
	if (answer) await update(answer, config.now);
	await tellOfUnsaved();
	if (untold) noteFailure(untold);
	else delete state.failed;
	save();
	process.exit(untold ? FAILED : DONE);
} catch (error) {
	// The task's window is hidden: without this line a keeper that always fails would say nothing.
	noteFailure(error as Error);
	await tellOfFailedCheck();
	await tellOfUnsaved();
	save();
	process.exit(FAILED);
}
