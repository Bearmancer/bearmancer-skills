#!/usr/bin/env bun
// The command `web-data-hub`, by which the owner registers the scheduled task or removes it: task.ps1 does both.
import { join } from "node:path";
import { powershell } from "./windows";

const usage = `Usage: web-data-hub <command>

  start   register the scheduled task that keeps the Hub running, and wait until the Hub answers
  remove  remove the scheduled task; a running Hub is left alone`;

const commands = new Map<string, string[]>([["start", []], ["remove", ["-Remove"]]]);
const [name = "", ...rest] = process.argv.slice(2);
const args = commands.get(name);
if (!args || rest.length) {
	console.error(usage);
	process.exit(1);
}
const task = [...powershell, "-ExecutionPolicy", "Bypass", "-File", join(import.meta.dir, "task.ps1"), ...args];
const { exitCode } = Bun.spawnSync(task, { stdio: ["ignore", "inherit", "inherit"] });
process.exit(exitCode ?? 1); // no code of its own: it was ended from outside
