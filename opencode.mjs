// OpenCode's entry to the plugin: registers every skill in the `skills` folder beside this file.
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

const skills = path.join(import.meta.dirname, "skills");

/** The skill of a folder; nothing for one without a SKILL.md, as a skill's own workspace beside it has none. */
async function read(id) {
	const file = path.join(skills, id, "SKILL.md");
	const text = await readFile(file, "utf8").catch(() => undefined);
	if (text === undefined) return [];
	try {
		const [, frontmatter, content] = text.match(/^\uFEFF?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n(.*))?$/s);
		const { name, description } = Bun.YAML.parse(frontmatter);
		return [{ id, name, description, path: file, content: content ?? "" }];
	} catch (error) {
		throw new Error(`${file} has no frontmatter that can be read`, { cause: error });
	}
}

export default {
	id: "bearmancer",
	async setup(ctx) {
		const found = (await Promise.all((await readdir(skills)).map(read))).flat();
		await ctx.skill.transform((editor) => found.forEach((skill) => editor.add(skill)));
	},
};
