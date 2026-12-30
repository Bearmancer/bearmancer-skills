# Bearmancer skills

Agent skills for music and media libraries, research, debugging, code and Windows automation, packaged as one plugin for Claude and OpenCode. Each folder in [`skills/`](skills/) is one skill, and the `description` at the top of its `SKILL.md` says when an agent uses it.

## Install on your Claude account

The plugin then loads in chat and Cowork, and in Claude Code from its next session.

1. Open [Plugins](https://claude.ai/customize/plugins) and select **Add**, then **Add marketplace**.
2. Enter `Bearmancer/bearmancer-skills`.
3. Add the **bearmancer** plugin.
4. Turn on **Sync automatically** for the marketplace to get new versions.

## Install in Claude Code only

```powershell
claude plugin marketplace add Bearmancer/bearmancer-skills
claude plugin install bearmancer@bearmancer
```

To get new versions, open `/plugin`, select **Marketplaces**, then **bearmancer**, and turn on auto-update.

Type `/bearmancer:` and a skill's name to run it yourself.

## Install in OpenCode

Add the plugin to `plugins` in `opencode.jsonc`, which is in `$HOME\.config\opencode`:

```jsonc
"plugins": ["github:Bearmancer/bearmancer-skills#main"]
```

Keep `#main`: without a branch, OpenCode stays on the version it first installed.

Remove any copy of these skills from `$HOME\.agents\skills`: OpenCode loads such a copy in place of the plugin's skill of the same name.

Restart OpenCode's server to load the skills:

```powershell
opencode service restart
```

## Licence

[MIT](LICENSE), except where a skill's own folder or `SKILL.md` states another licence or credits its sources.
