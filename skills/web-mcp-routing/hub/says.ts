// What the Hub and its keeper say. A line of the Hub stands after the service's own text and starts with its code. The
// code is the contract, which programs read: a sentence may be reworded. The keeper's are its notifications, which only
// people read, so they have no code.
import type { Doubt, Kind, Shortage } from "./verdict";

const reasons: Record<Doubt, string> = {
	limit: "a limit is reached although credit shows",
	hidden: "no credit shows and a balance read is hidden",
};

export const CODES = [
	"key-invalid",
	"may-have-run",
	"in-doubt",
	"no-usable-key",
	"browser-ended",
	"keys-file",
	"job-key",
	"not-listed",
] as const;
const line = (code: (typeof CODES)[number], sentence: string) => `[Hub ${code}] ${sentence}`;

const keysUnread = (service: string, file: string) => `${service} is stopped: cannot read ${file}.`;

export const says = {
	invalid: (service: string, label: string) => line("key-invalid", `${service} key ${label} is invalid. Replace it.`),
	/** `next` is the label of the key now in use; none when no other key has more. */
	mayHaveRun: (service: string, label: string, kind: Shortage, next?: string) =>
		line(
			"may-have-run",
			`${service} key ${label} is ${kind}; ${next ? `now on ${next}` : "no other key has more"}. `
				+ "This call may already have run: repeat it only if that is safe.",
		),
	/** `next` is the label of the key now in use; none when there is no other to move to. */
	inDoubt: (service: string, label: string, doubt: Doubt, next?: string) =>
		line(
			"in-doubt",
			`${service} key ${label} is in doubt: ${reasons[doubt]}. `
				+ `${next ? `Now on ${next}` : "No other key has more"}. Retry once if that is safe.`,
		),
	/** `label` is the key the browser tools last ran on. */
	browserEnded: (service: string, label: string) =>
		line("browser-ended", `the ${service} browser session ended with key ${label}. Open a new one.`),
	/** `state` is why the key cannot serve it. */
	jobKey: (service: string, label: string, state: string) =>
		line("job-key", `this ${service} job belongs to key ${label}, which is ${state}.`),
	unlisted: (service: string) => line("not-listed", `${service} tools cannot be listed: no key could be checked.`),
	keysFault: (service: string, file: string) => line("keys-file", keysUnread(service, file)),
	noUsableKey: (service: string, keys: { label: string; kind: Kind; until: number }[]) => {
		const each = keys.map(({ label, kind, until }) =>
			kind === "invalid"
				? `${label} invalid`
				: `${label} ${kind}, tried again ${new Date(until).toISOString()}`
		);
		// Every key that was tried may have left the file, or be unmarked, before the next one could be.
		return line("no-usable-key", `no usable ${service} key: ${each.join("; ") || "none is left to try"}.`);
	},
};

export const notices = {
	keysUnread,
	keepsCrashing: (times: number, logFile: string) =>
		`The Hub keeps crashing: ${times} times within ten minutes. See ${logFile}.`,
	portHeld: (port: number, program: string | undefined, pid: number) =>
		`Port ${port} is held by another program: ${program ?? "one that cannot be named"} (process ${pid}). `
		+ "The Hub cannot start until that program lets it go.",
	checkFails: (why: string, logFile: string) => `The check of the Hub keeps failing: ${why}. See ${logFile}.`,
	unsaved: (logFile: string) =>
		`The Hub's keeper cannot write its state, so a frozen Hub would not be replaced. See ${logFile}.`,
	unstoppable: (pid: number) =>
		`The Hub (process ${pid}) cannot be stopped: Windows refuses it, as for one started from an administrator `
		+ "terminal. End it by hand: the keeper then starts a new one.",
	frozenUnproven: (pid: number) =>
		`The Hub (process ${pid}) is frozen, and it cannot be proven that the keeper started it. `
		+ "End it by hand: the keeper then starts a new one.",
};
