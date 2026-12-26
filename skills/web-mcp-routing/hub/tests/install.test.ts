// An installed copy, as `bun add -g` makes it and `bun update -g` changes it: from a git repository on this disk, into a
// throwaway install.
import { expect, test } from "bun:test";
import { copyFileSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { filesOf, versionOf } from "../version";
import { sandbox, throwawayHome } from "./harness";

const SOURCE = join(import.meta.dir, "..");

/** A repository with the program and a test of it, and what installs from it. */
function installRig() {
	const home = throwawayHome();
	const repo = join(home, "repo");
	mkdirSync(join(repo, "tests"), { recursive: true });
	for (const name of filesOf(SOURCE)) copyFileSync(join(SOURCE, name), join(repo, name));
	const bunHome = join(home, "bun");
	const env = sandbox(home, { PATH: process.env.PATH!, BUN_INSTALL: bunHome, TEMP: home, TMP: home });

	function run(...command: string[]) {
		const { exitCode, stdout, stderr } = Bun.spawnSync(command, {
			cwd: repo,
			env,
			stdin: "ignore",
			timeout: 20_000,
		});
		return { code: exitCode, said: stdout.toString() + stderr.toString() };
	}
	function well(...command: string[]) {
		const { code, said } = run(...command);
		if (code !== 0) throw new Error(`${command.join(" ")}: exit code ${code}: ${said}`);
	}
	/** Commits the repository with this file in it. */
	function commit(name: string, text: string) {
		writeFileSync(join(repo, name), text);
		well("git", "add", "--all");
		well("git", "-c", "user.name=test", "-c", "user.email=test@localhost", "commit", "--quiet", "--message", name);
	}
	well("git", "init", "--quiet");
	// As this repository has it: git must not give the installed copy other line ends.
	writeFileSync(join(repo, ".gitattributes"), "* text=auto eol=lf\n");
	commit("tests/one.test.ts", "// one\n");
	well(process.execPath, "add", "--global", `git+${pathToFileURL(repo)}`);

	const installed = join(bunHome, "install", "global", "node_modules", "key-rotator");
	return {
		commit,
		run,
		update: () => well(process.execPath, "update", "--global", "key-rotator"),
		version: () => versionOf(installed),
		tag: () => Bun.file(join(installed, ".bun-tag")).text(),
		command: join(bunHome, "bin", process.platform === "win32" ? "key-rotator.exe" : "key-rotator"),
	};
}

test("bun installs the command, which says how it is used", () => {
	const { run, command } = installRig();

	const { code, said } = run(command);

	expect(said).toContain("Usage: key-rotator <command>");
	expect(code).toBe(1);
}, 60_000);

test("an update is a new version when it changes the program, and none when it changes only the tests", async () => {
	const { commit, update, version, tag } = installRig();
	const [first, firstTag] = [version(), await tag()];
	expect(first).toBe(versionOf(SOURCE));

	commit("tests/one.test.ts", "// two\n");
	update();
	expect(await tag()).not.toBe(firstTag); // the commit has been installed
	expect(version()).toBe(first);

	commit("says.ts", "// changed\n");
	update();
	expect(version()).not.toBe(first);
}, 60_000);
