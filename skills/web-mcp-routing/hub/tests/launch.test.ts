// What the launcher does besides running the keeper: it stays out of the way while the Hub is held off, and it tells the
// owner when the keeper cannot run at all, which nothing else could.
import { expect, test } from "bun:test";
import { mkdirSync, rmSync, utimesSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { listening, MINUTE, read, updateRig } from "./keeper-harness";

/** A launcher whose notifications go to a file. A line of the file is one notification. */
function launcherRig() {
	const rig = updateRig();
	const shown = join(rig.home, "shown");
	rig.env.SHOWN = shown;
	const install = () => {
		rig.install();
		rig.change("toast.ps1", () => "param($Text)\n[IO.File]::AppendAllText($env:SHOWN, $Text + [char]10)\n");
	};
	install();
	const folder = join(rig.home, ".rigor", "hub");
	const age = (name: string, ago: number) => {
		const at = (Date.now() - ago) / 1000;
		utimesSync(join(folder, name), at, at);
	};
	return {
		...rig,
		install,
		breakIt: () => writeFileSync(join(rig.installed, "says.ts"), "export const broken = ;\n"),
		/** Has the last failure that the launcher noted lie this long ago. */
		failedAgo: (ago: number) => age("keeper.failed", ago),
		/** A check whose keeper hangs, and whose launcher the task ends once it has noted this count. */
		async killed(count: string) {
			writeFileSync(join(rig.installed, "keeper.ts"), "await Bun.sleep(3_000);\n");
			const launcher = Bun.spawn(rig.launcher, { env: rig.env, stdout: "ignore" });
			for (let i = 0; read(join(folder, "keeper.failed")) !== count; i++) {
				if (i === 200) throw new Error(`the launcher never noted ${count}`);
				await Bun.sleep(20);
			}
			launcher.kill();
			await launcher.exited;
		},
		shown: () => read(shown).split("\n").filter(Boolean),
		/** Holds the Hub off as `web-data-hub stop` did this long ago. */
		held(ago: number) {
			mkdirSync(folder, { recursive: true });
			writeFileSync(join(folder, "keeper.hold"), "");
			age("keeper.hold", ago);
		},
	};
}

test("while the Hub is held off, no keeper runs", async () => {
	const { held, launch, port, log } = launcherRig();
	held(89 * MINUTE);

	expect(await launch(0)).toBe(0);

	expect(log()).toBe("");
	expect(await listening(port)).toBe(false);
});

for (const [when, ago] of [["90 minutes old", 90 * MINUTE], ["from after now", -10 * MINUTE]] as const) {
	test(`a hold ${when} holds nothing off`, async () => {
		const { held, launch, hub } = launcherRig();
		held(ago);

		expect(await launch(0)).toBe(0);

		expect((await hub()).name).toBe("web-data-hub");
	});
}

test("a keeper that cannot run at two checks in a row is told of once, until it has run again", async () => {
	const { install, breakIt, start, launch, failedAgo, shown } = launcherRig();
	await start();
	breakIt();

	expect(await launch(1)).toBe(1);
	expect(shown()).toEqual([]);
	failedAgo(MINUTE);
	await launch(2);
	expect(shown()).toHaveLength(1);
	expect(shown()[0]).toContain("cannot run");
	expect(shown()[0]).toContain("installed\\ to see why");
	await launch(3);
	expect(shown()).toHaveLength(1);

	install();
	expect(await launch(4)).toBe(0);
	breakIt();
	await launch(5);
	expect(shown()).toHaveLength(1);
}, 30_000);

test("two checks that did not end, four minutes apart, are two in a row", async () => {
	const { breakIt, start, launch, failedAgo, shown } = launcherRig();
	await start();
	breakIt();

	await launch(1);
	failedAgo(4 * MINUTE);
	await launch(5);

	expect(shown()).toHaveLength(1);
}, 30_000);

test("a keeper that hangs until the task ends its launcher, twice in a row, is told of at the next check", async () => {
	const { start, launch, killed, failedAgo, shown } = launcherRig();
	await start();

	await killed("1");
	failedAgo(6 * MINUTE);
	await killed("2");
	expect(shown()).toEqual([]);
	failedAgo(6 * MINUTE);
	await launch(12);

	expect(shown()).toHaveLength(1);
}, 30_000);

for (const [when, ago] of [["seconds ago", 5_000], ["long ago", 10 * MINUTE]] as const) {
	test(`a failure ${when} and one now are not two checks in a row`, async () => {
		const { breakIt, start, launch, failedAgo, shown } = launcherRig();
		await start();
		breakIt();

		await launch(1);
		failedAgo(ago);
		await launch(2);

		expect(shown()).toEqual([]);
	}, 30_000);
}

test("a keeper that runs and fails has told of it itself, and the launcher adds nothing", async () => {
	const { installed, launch, shown } = launcherRig();
	rmSync(join(installed, "hub.ts"));

	expect(await launch(0)).toBe(2);
	expect(await launch(1)).toBe(2);

	expect(shown()).toEqual([]);
});
