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
	return {
		...rig,
		install,
		shown: () => read(shown).split("\n").filter(Boolean),
		/** Holds the Hub off as `web-data-hub stop` did this long ago. */
		held(ago: number) {
			const folder = join(rig.home, ".rigor", "hub");
			mkdirSync(folder, { recursive: true });
			writeFileSync(join(folder, "keeper.hold"), "");
			const at = (Date.now() - ago) / 1000;
			utimesSync(join(folder, "keeper.hold"), at, at);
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
	const { install, installed, start, launch, shown } = launcherRig();
	await start();
	const breakIt = () => writeFileSync(join(installed, "says.ts"), "export const broken = ;\n");
	breakIt();

	expect(await launch(1)).toBe(1);
	expect(shown()).toEqual([]);
	await launch(2);
	expect(shown()).toHaveLength(1);
	expect(shown()[0]).toContain("cannot run");
	expect(shown()[0]).toContain("installed\\ and read");
	await launch(3);
	expect(shown()).toHaveLength(1);

	install();
	expect(await launch(4)).toBe(0);
	breakIt();
	await launch(5);
	expect(shown()).toHaveLength(1);
}, 30_000);

test("a keeper that runs and fails has told of it itself, and the launcher adds nothing", async () => {
	const { installed, launch, shown } = launcherRig();
	rmSync(join(installed, "hub.ts"));

	expect(await launch(0)).toBe(2);
	expect(await launch(1)).toBe(2);

	expect(shown()).toEqual([]);
});
