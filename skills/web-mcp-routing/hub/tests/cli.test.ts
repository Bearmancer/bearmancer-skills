// The command `web-data-hub` and the script behind it, task.ps1. Neither reaches the Task Scheduler: the command runs a
// stand-in for the script, and the script gets stand-ins for the commands of the scheduler.
import { expect, onTestFinished, test } from "bun:test";
import { copyFileSync, existsSync, mkdirSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { filesOf } from "../version";
import { isRunning, powershell } from "../windows";
import { sandbox, throwawayHome } from "./harness";
import { forgetStartTime, listening, refusing, setState, stateOf, updateRig } from "./keeper-harness";

const SOURCE = join(import.meta.dir, "..");

async function run(command: string[], env: Record<string, string>) {
	const proc = Bun.spawn(command, { env, stdin: "ignore", stdout: "pipe", stderr: "pipe" });
	const [stdout, stderr] = await Promise.all([proc.stdout, proc.stderr].map((stream) => new Response(stream).text()));
	return { code: await proc.exited, stdout: stdout!, stderr: stderr! };
}

/** Runs the command from a copy of the program whose task.ps1 only says how it was called, and fails with 3. */
function command(...args: string[]) {
	const home = throwawayHome();
	const installed = join(home, "installed");
	mkdirSync(installed);
	for (const name of filesOf(SOURCE)) copyFileSync(join(SOURCE, name), join(installed, name));
	writeFileSync(join(installed, "task.ps1"), "param([switch]$Remove)\n\"removes: $Remove\"\nexit 3\n");
	return run([process.execPath, join(installed, "cli.ts"), ...args], sandbox(home));
}

for (const [name, removes] of [["start", "False"], ["remove", "True"]] as const) {
	test(`the command ${name} runs task.ps1, shows what it says and passes its failure on`, async () => {
		const { code, stdout } = await command(name);

		expect(stdout).toContain(`removes: ${removes}`);
		expect(code).toBe(3);
	}, 30_000); // PowerShell alone can take seconds to start
}

for (const args of [[], ["halt"], ["toString"], ["start", "now"]]) {
	test(`the command with "${args.join(" ")}" says how it is used, and fails`, async () => {
		const { code, stdout, stderr } = await command(...args);

		expect(stderr).toContain("Usage: web-data-hub <command>");
		expect(stdout).toBe("");
		expect(code).toBe(1);
	});
}

/** An installed Hub that the keeper has started, with a task.ps1 that does nothing. */
async function running() {
	const rig = updateRig();
	rig.change("task.ps1", () => "param([switch]$Remove, [switch]$Wait)\n");
	await rig.start();
	return {
		...rig,
		hold: join(rig.home, ".rigor", "hub", "keeper.hold"),
		command: (name: string) => run([process.execPath, join(rig.installed, "cli.ts"), name], rig.env),
	};
}

test("stop ends the Hub and holds it off, and start lets it run again", async () => {
	const { command, tick, hub, gone, port, notices } = await running();

	expect((await command("stop")).code).toBe(0);
	await gone();
	await tick(1);
	await tick(2);
	expect(await listening(port)).toBe(false);

	expect((await command("start")).code).toBe(0);
	await tick(3);
	expect((await hub()).name).toBe("web-data-hub");
	expect(notices()).toEqual([]);
}, 30_000);

test("stop holds the Hub off also when none runs", async () => {
	const { command, crash, hold } = await running();
	await crash();

	expect((await command("stop")).code).toBe(0);

	expect(existsSync(hold)).toBe(true);
}, 30_000);

/** What leaves the keeper unable to prove, or to stop, the Hub that runs. */
const unproven = {
	"is not on record": ({ home }: { home: string }) => rmSync(stateOf(home)),
	"has no start time on record": ({ home }: { home: string }) => forgetStartTime(home),
};
for (const [why, leave] of Object.entries(unproven)) {
	test(`stop leaves a Hub that ${why}, fails and holds nothing off`, async () => {
		const rig = await running();
		const before = rig.pid();
		leave(rig);

		const { code, stderr } = await rig.command("stop");

		expect(code).toBe(1);
		expect(stderr).toContain("The Hub goes on");
		expect(rig.pid()).toBe(before);
		expect(existsSync(rig.hold)).toBe(false);
	}, 30_000);
}

test("stop leaves a Hub that Windows does not let it end, fails and holds nothing off", async () => {
	const { home, env, installed, pid, hold } = await running();
	const before = pid()!;
	const preload = join(home, "preload.ts");
	writeFileSync(preload, refusing(before));

	const { code, stderr } = await run(
		[process.execPath, "--preload", preload, join(installed, "cli.ts"), "stop"],
		env,
	);

	expect(code).toBe(1);
	expect(stderr).toContain(`The Hub goes on: process ${before}`);
	expect(pid()).toBe(before);
	expect(existsSync(hold)).toBe(false);
}, 30_000);

test("stop never touches a process that only has the Hub's number", async () => {
	const { command, crash, home } = await running();
	await crash();
	const other = Bun.spawn([process.execPath, "-e", "setTimeout(() => {}, 60_000)"], { stdout: "ignore" });
	onTestFinished(() => other.kill());
	setState(home, (state) => (state.hub = { pid: other.pid, at: 0 }));

	expect((await command("stop")).code).toBe(0);

	expect(isRunning(other.pid)).toBe(true);
}, 30_000);

test("a second stop holds the Hub off anew", async () => {
	const { command, hold } = await running();
	await command("stop");
	const hourAgo = Date.now() / 1000 - 3600;
	utimesSync(hold, hourAgo, hourAgo);

	await command("stop");

	expect(Date.now() - statSync(hold).mtimeMs).toBeLessThan(60_000);
}, 30_000);

/** Each command of the scheduler that task.ps1 uses, and the one that clears the registry, only prints its call. */
const standIns = `
	foreach ($name in 'Get-ScheduledTask', 'Stop-ScheduledTask', 'New-ScheduledTaskAction', 'New-ScheduledTaskTrigger',
		'New-ScheduledTaskPrincipal', 'New-ScheduledTaskSettingsSet', 'Register-ScheduledTask', 'Start-ScheduledTask',
		'Unregister-ScheduledTask', 'Remove-Item') {
		Set-Item "function:global:$name" { [Console]::Out.WriteLine("$($MyInvocation.MyCommand.Name) $args") }
	}
`;

/** Runs task.ps1 with the stand-ins, `more` to change them, and a Hub that answers. */
async function task(args = "", more = "") {
	const home = throwawayHome();
	const hub = Bun.serve({ hostname: "127.0.0.1", port: 0, fetch: () => Response.json({ name: "web-data-hub" }) });
	onTestFinished(() => hub.stop(true));
	const env = sandbox(home, {
		HUB_PORT: String(hub.port),
		PATH: dirname(process.execPath),
		PATHEXT: ".EXE",
	});
	const script = join(home, "with-stand-ins.ps1");
	writeFileSync(script, `${standIns}\n${more}\n& '${join(SOURCE, "task.ps1")}' ${args}\n`);
	return { home, env, ...await run([...powershell, "-ExecutionPolicy", "Bypass", "-File", script], env) };
}

test("the task runs the installed launcher, and no file is copied", async () => {
	const { home, env, code, stdout } = await task();

	expect(code).toBe(0);
	expect(stdout).toContain(
		`New-ScheduledTaskAction -Execute ${env.SystemRoot}\\System32\\wscript.exe `
			+ `-Argument //B //Nologo //E:JScript "${SOURCE}\\launch.js" "${process.execPath}"`,
	);
	expect(stdout).toContain("-MultipleInstances IgnoreNew -ExecutionTimeLimit 00:05:00 -Priority 4");
	expect(stdout).toContain("Start-ScheduledTask -TaskName WebDataHub");
	expect(existsSync(join(home, ".rigor"))).toBe(false);
}, 30_000);

test("a task that cannot be registered is a failure, and nothing is started", async () => {
	const denied = "function global:Register-ScheduledTask { throw 'Access is denied' }";

	const { code, stdout, stderr } = await task("", denied);

	expect(code).toBe(1);
	expect(stderr).toContain("Access is denied");
	expect(stdout).not.toContain("Start-ScheduledTask");
}, 30_000);

test("with -Remove the task is taken away, and none is registered", async () => {
	const { code, stdout } = await task("-Remove");

	expect(code).toBe(0);
	expect(stdout).toContain("Unregister-ScheduledTask -TaskName WebDataHub");
	expect(stdout).not.toContain("Register-ScheduledTask ");
}, 30_000);

test("with -Wait the script returns once no check runs, and registers nothing", async () => {
	const { code, stdout } = await task(
		"-Wait",
		`$global:looks = 0
		function global:Get-ScheduledTask {
			[Console]::Out.WriteLine('looked')
			$global:looks++
			[pscustomobject]@{ State = if ($global:looks -lt 3) { 'Running' } else { 'Ready' } }
		}`,
	);

	expect(code).toBe(0);
	expect(stdout.match(/looked/g)).toHaveLength(3);
	expect(stdout).not.toContain("Register-ScheduledTask");
}, 30_000);
