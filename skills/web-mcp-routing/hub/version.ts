// The version of a folder of the Hub: a hash of the names and contents of its files, its keeper's included. A folder in
// it, such as the tests, is left out, and so is a file whose name begins with a dot: Bun writes the commit it installed
// into `.bun-tag`, which would make every commit a new version. The Hub says which one it was started from, and the
// keeper compares that with the installed files.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

export const filesOf = (folder: string) =>
	readdirSync(folder, { withFileTypes: true })
		.filter((entry) => entry.isFile() && !entry.name.startsWith("."))
		.map((entry) => entry.name)
		.sort();

export function versionOf(folder: string): string {
	const hash = new Bun.CryptoHasher("sha256");
	for (const name of filesOf(folder)) hash.update(name).update(readFileSync(join(folder, name)));
	return hash.digest("hex").slice(0, 12);
}
