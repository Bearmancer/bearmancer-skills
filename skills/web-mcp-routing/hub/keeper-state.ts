// What the keeper keeps from one check for the next, in keeper.json, and the notifications, which are noted there.
import {
	existsSync,
	mkdirSync,
	readFileSync,
	renameSync,
	rmdirSync,
	rmSync,
	statSync,
	utimesSync,
	writeFileSync,
} from "node:fs";
import { join } from "node:path";
import { folder, log, logFile } from "./log";
import { notify } from "./notify";
import { notices } from "./says";
import { config } from "./settings";

/** The Hub on record, which the keeper started or has taken on record: `at` when, by the keeper's clock, and `started`
 *  its start time as Windows knows the process. `version` is that of the files it was started from. `blind` marks one
 *  started while the port could not be read, until it has answered. */
export type HubRecord = { pid: number; at: number; version?: string; started?: string; blind?: boolean };

/** What one check keeps for the next. */
export type State = {
	/** No other process is ever stopped. */
	hub?: HubRecord;
	/** The process of the Hub that the keeper may not stop, once the owner has been told. */
	unstoppable?: number;
	/** When a check last got no answer from it. */
	missedAt?: number;
	/** The other program on the port that the owner has been told of. */
	named?: string;
	/** The process of which the owner has been told, once, that the keeper can do nothing about it. */
	toldOf?: number;
	/** When the Hub ended by itself or was replaced; what is older than ten minutes is dropped at the next time. */
	crashes?: number[];
	/** When the owner was last told that it keeps crashing. */
	crashNoticeAt?: number;
	/** The keys files at fault at the last check, and whether the owner has been told of each. */
	faults?: Record<string, "seen" | "told">;
	/** The last line logged about the port or an unprovable Hub, and the last failure: each is written once, also while
	 *  the notification about it cannot be shown. */
	logged?: string;
	failed?: string;
	/** The installed files that differ from those of the Hub that answers, and when a check first saw them so. */
	seen?: { version: string; at: number };
	/** The installed files could not be read at the last check that looked at them, and the log says so. */
	unreadable?: boolean;
	/** When the failure in `failed` was first seen, and the one that the owner has been told of. */
	failedAt?: number;
	toldFailed?: string;
	/** When the owner was last told that the check fails, and, from when the state could be written again, that it
	 *  could not be. */
	toldFailedAt?: number;
	toldUnsavedAt?: number;
	/** When a Hub was last started while the port could not be read. */
	blindAt?: number;
};

const record = (value: unknown): value is Record<string, unknown> =>
	typeof value === "object" && value !== null && !Array.isArray(value);
const number = (value: unknown) => typeof value === "number";
const text = (value: unknown) => typeof value === "string";
const listOf = (fits: (value: unknown) => boolean) => (value: unknown) => Array.isArray(value) && value.every(fits);

/** Whether a value has the shape of the field: what a file holds may be damaged, or written by another version. */
const shapes: Record<keyof State, (value: unknown) => boolean> = {
	// The process number goes into a command, and that process may be stopped.
	hub: (value) =>
		record(value) && Number.isInteger(value.pid) && (value.pid as number) > 0 && number(value.at)
		&& [value.started, value.version].every((v) => v === undefined || text(v)),
	unstoppable: number,
	missedAt: number,
	named: text,
	toldOf: number,
	crashes: listOf(number),
	crashNoticeAt: number,
	faults: (value) => record(value) && Object.values(value).every((v) => v === "seen" || v === "told"),
	logged: text,
	failed: text,
	seen: (value) => record(value) && text(value.version) && number(value.at),
	unreadable: (value) => typeof value === "boolean",
	failedAt: number,
	toldFailed: text,
	toldFailedAt: number,
	toldUnsavedAt: number,
	blindAt: number,
};

const stateFile = join(folder, "keeper.json");
export const state: State = load();
/** Field by field: one that does not fit must not cost the rest, or what two checks must see would never last. */
function load(): State {
	try {
		const saved: unknown = JSON.parse(readFileSync(stateFile, "utf8"));
		if (!record(saved)) throw new Error("not a state");
		return Object.fromEntries(
			Object.entries(saved).filter(([field, value]) => {
				const fits = Object.hasOwn(shapes, field) && shapes[field as keyof State](value);
				if (!fits) log(`keeper: its state's ${field} could not be read, dropped`);
				return fits;
			}),
		);
	} catch (error) {
		if ((error as { code?: string }).code !== "ENOENT") log("keeper: its state could not be read, started over");
		return {};
	}
}

let unsaved = false;
/** A state that cannot be written, as on a full disk, must not keep the Hub down: the check goes on, so a missing Hub
 *  is still started. What needs the check before it, as replacing a frozen Hub does, waits until the state can be
 *  written again. False when it was not written. */
export function save(): boolean {
	try {
		writeFileSync(`${stateFile}.tmp`, JSON.stringify(state));
		renameSync(`${stateFile}.tmp`, stateFile);
		return true;
	} catch (error) {
		if (!unsaved) log(`keeper: cannot write its state: ${(error as Error).message}`);
		unsaved = true;
		return false;
	}
}

/** Why a notification of this check could not be shown, when one could not. */
export let untold: Error | undefined;

/** Shows a notification, and only then notes the owner as told. What cannot be noted would show again at every check,
 *  so it waits until the state can be written. It shows again only if writing fails right after it was shown. One that
 *  cannot be shown does not end the check; the rest then wait for the next check, or each could take 30 s. */
export async function tell(notice: string, note: () => void) {
	if (untold || !save()) return;
	try {
		await notify(notice);
	} catch (error) {
		untold = error as Error;
		return;
	}
	note();
	save();
}

const mark = join(folder, "keeper.unsaved");
/** While the state cannot be written, a frozen Hub is not replaced and `tell` shows nothing, so this is told with marks
 *  of its own: folders, which take next to no room on a full disk. Once may be a passing hold on the file: told at the
 *  second check in a row, once. */
export async function tellOfUnsaved() {
	const told = join(mark, "told");
	if (save()) {
		// Noted only now that it can be, for the once an hour.
		if (existsSync(told)) state.toldUnsavedAt = config.now;
		return rmSync(mark, { recursive: true, force: true });
	}
	if (untold || within(state.toldUnsavedAt, NOTICE_GAP_MS, config.now)) return;
	try {
		// The mark bears the keeper's time. One made seconds ago is of the same hold.
		if (!existsSync(mark)) {
			mkdirSync(mark);
			return utimesSync(mark, config.now / 1000, config.now / 1000);
		}
		if (within(statSync(mark).mtimeMs, APART_MS, config.now)) return;
		mkdirSync(told);
	} catch {
		return; // told already, or no mark can be made: without one it would show at every check
	}
	try {
		await notify(notices.unsaved(logFile));
	} catch (error) {
		untold = error as Error;
		rmdirSync(told);
	}
}

/** What can come and go, as a crash or a failing check, is told at most once in this time. */
export const NOTICE_GAP_MS = 60 * 60_000;

/** Two things seen at two checks count as two only this far apart: a check that the owner starts runs seconds after the
 *  last. */
export const APART_MS = 30_000;

/** Whether `at` lies less than `span` before now. A time after now, from before the clock was set back, does not. */
export const within = (at: number | undefined, span: number, now: number) =>
	at !== undefined && at <= now && now - at < span;
