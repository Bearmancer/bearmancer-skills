# Bearmancer skills

Agent skills for music and media libraries, research, debugging, code and Windows automation, packaged as one Claude plugin. Each folder in [`skills/`](skills/) is one skill, and the `description` at the top of its `SKILL.md` says when Claude uses it.

## Install on your Claude account

The plugin then loads in chat and Cowork, and in Claude Code from its next session.

1. Open [Plugins](https://claude.ai/customize/plugins) and select **Add**, then **Add marketplace**.
2. Enter `Bearmancer/skills`.
3. Add the **bearmancer** plugin.
4. Turn on **Sync automatically** for the marketplace to get new versions.

## Install in Claude Code only

```powershell
claude plugin marketplace add Bearmancer/skills
claude plugin install bearmancer@bearmancer
```

To get new versions, open `/plugin`, select **Marketplaces**, then **bearmancer**, and turn on auto-update.

Type `/bearmancer:` and a skill's name to run it yourself.

## Run from a fixed clone

OpenCode, the Hub and key rotation need the skills in a folder that stays in one place, which the plugin's install folder does not. Clone the repo once:

```powershell
git clone https://github.com/Bearmancer/skills "$HOME\.bearmancer-skills"
```

For OpenCode 2, add the folder to the `skills` list in `opencode.jsonc`:

```jsonc
"skills": ["~/.bearmancer-skills/skills"]
```

Run `git -C "$HOME\.bearmancer-skills" pull` to get new versions.

## Licence

[MIT](LICENSE), except where a skill's own folder or `SKILL.md` states another licence or credits its sources.
