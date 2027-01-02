# Skills

Agent skills, one folder each in `skills/`. The repo root is also the Claude plugin and its marketplace, both defined in `.claude-plugin/`, and the OpenCode plugin, defined in `package.json`.

## Work

- After any `bunx skills` operation, check every pin in the lock file it writes with `git cat-file -e`, and run long `bunx skills` jobs only when nothing will interrupt them: an interrupted run writes pins from a transient clone.
- `dprint.json` is the reference formatter config: every other repository holds its own copy, with any override kept on top. After changing it, copy the change to each file that `gh search code plugins.dprint.dev --owner Bearmancer --filename dprint.json` lists.

## The plugin

- A merge to `main` reaches both apps with no release step, and the format workflow checks nothing. After changing `.github/workflows/format.yml`, re-pin every repository that calls it to the merged commit.
- `.claude-plugin/plugin.json` has no `version`, so that every merge counts as new. `claude plugin validate` warns about that, so its `--strict` run fails.
- `package.json` lists no dependency and has no lock file, so that Claude Code installs nothing for it.
- Neither app's entry declares the web-data servers: the Hub that serves them runs on the owner's PC only, and chat and Cowork do not.
- The plugin holds the owner's own skills. Other authors' skills stay in their own plugins.

## Where things go

- A skill's rules live in its `SKILL.md`, a reference it points to or a script header. A skill folder holds no `CLAUDE.md`: a nested one is never loaded with the skill.
- A skill keeps its files in its own folder and reaches another skill by name.
- A command in a skill names its script as `"<skill dir>/scripts/..."`, in quotes, and runs from the folder the agent works in. The owner's PC sets `UV_NO_PROJECT`, so `uv run` leaves a Python project there alone.
- A skill never tells an agent to change a file in the skill's own folder: a correction is a pull request here, made in a clone because an update replaces an installed copy, or the exact text for the owner where the agent cannot open one.
- What a skill must remember between runs lives in the user profile.
- A `description` has about 250 characters at most, and no skill is limited to being called by name.
- These instructions stay in this file, which `.claude/CLAUDE.md` imports: `claude plugin validate` warns about a `CLAUDE.md` at the root.

## Docs

Every doc stays true when the code, the tracker or the world moves.

- Point to where a fact is defined or enforced; never copy it.
- Leave out what a hook, test, schema, generated-file header or the folder layout already states, and any count or list a lookup returns: name the lookup.
- Rewrite a changed fact in its one home.
- Paths are relative to the file's folder or resolved at run time.

Each doc takes the format of its kind: agent instructions (`CLAUDE.md`, `AGENTS.md`, a skill folder), reader docs (`README.md`, docs pages), agent setup (`docs/agents/`) or domain model (`GLOSSARY.md`, `docs/adr/`). A doc that fits no kind is deleted. Plans, specs, research notes and status live in the tracker, not the repo.

## Agent skills

### Issue tracker

Fibery, for issues, plans and specs. See `docs/agents/issue-tracker.md`.

### Triage labels

Default triage label names, in Fibery's `Dev/Labels`. See `docs/agents/triage-labels.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/`. See `docs/agents/domain.md`.
