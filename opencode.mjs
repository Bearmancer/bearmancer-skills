// OpenCode's entry to the plugin: registers every skill in the `skills` folder beside this file.
import { readdir, readFile } from "node:fs/promises";
import path from "node:path";

const skills = path.join(import.meta.dirname, "skills");

async function read(id) {
	const file = path.join(skills, id, "SKILL.md");
	const [, frontmatter, content] = (await readFile(file, "utf8")).match(/^---\r?\n(.*?)\r?\n---\r?\n(.*)$/s);
	const { name, description } = Bun.YAML.parse(frontmatter);
	return { id, name, description, path: file, content };
}

export default {
	id: "bearmancer",
	async setup(ctx) {
		const found = await Promise.all((await readdir(skills)).map(read));
		await ctx.skill.transform((editor) => found.forEach((skill) => editor.add(skill)));
	},
};
