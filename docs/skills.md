# Skills workspace

> **Current Cline backend:** with `ASSISTANT_BACKEND=cline`, skills live in
> `agent/cline/config/skills/<slug>/SKILL.md` and are edited through Cline's
> native `read_files` and `editor` tools. The same directory is
> mounted at `/workspace/skills`. This document describes the legacy Python
> `/workspace/skills` workspace retained for rollback.

The voice agent can create bounded, declarative skills in a dedicated Docker
volume. This is **not** unrestricted host filesystem access and does not execute
Python code.

## Layout

```text
agent/workspace/skills/
  drafts/<slug>/skill.json
  drafts/<slug>/SKILL.md
  active/<slug>/skill.json
  active/<slug>/SKILL.md
  audit.jsonl
```

The Compose file mounts `./workspace` at `/workspace`; `MADAM_SKILL_DIR`
points to `/workspace/skills`. The host `agent/workspace/` directory is
git-ignored runtime data.

## Host access

The skills are **not baked into the Docker image**. They live on the VM at:

```text
/home/vic/kartonnenmadam/agent/workspace/skills/
```

and Compose bind-mounts that directory into the container at `/workspace`.
You can therefore inspect them directly on `vicstp`:

```bash
find ~/kartonnenmadam/agent/workspace/skills -maxdepth 3 -type f
```

The files are currently owned by `root` because the agent container runs as
root. `vic` can read them but needs `sudo` to edit them. To make normal host
editing possible:

```bash
sudo chown -R vic:vic ~/kartonnenmadam/agent/workspace/skills
```

Editing the host files takes effect on the next assistant request; no rebuild
or container restart is needed.

`skill.json` is the canonical record. `SKILL.md` is a human-readable mirror;
changing `SKILL.md` alone does **not** change what the agent uses. Edit
`skill.json` (or use the voice tools) when changing instructions or triggers.

## Lifecycle

1. **Create draft** — the user explicitly asks to teach a skill. The LLM fills
   `title`, `description`, `instructions` and optional triggers. The store
   writes a draft and an audit entry. Nothing is active yet.
2. **Review/read back** — the assistant reports the slug and reads the concept
   back.
3. **Activate** — a separate explicit “activeer skill <slug>” command moves the
   draft to `active/`. The active skill's instructions are added to the
   assistant's system prompt.
4. **Update** — “werk de vaardigheid <slug> bij …” changes an existing draft or
   active record in place. The slug is preserved; `skill.json` and `SKILL.md`
   are rewritten and an audit entry is added. Skill-management tools are only
   available for explicit skill requests.
5. **Use** — when a trigger appears in a request, the assistant follows that
   skill's instructions without an unnecessary web search.
6. **Audit** — create/activate/update events are appended to `audit.jsonl`.

There is deliberately no voice-to-code path. The next layer may add executable
skills through isolated MCP servers and a sandbox, with review/approval.

## Voice examples

```text
“Welke vaardigheden heb je?”
“Leer een nieuwe vaardigheid: maak een ochtendbriefing met tijd, datum en een korte groet.”
“Activeer skill ochtendbriefing.”
“Werk de vaardigheid ochtendbriefing bij: noem ook de weersverwachting.”
“Doe de ochtendbriefing.”
```

## Boundaries

* Fields are length-limited and whitespace-normalized.
* Slugs are generated from titles and checked against a strict pattern.
* Paths are resolved and confined to the skills root; traversal is rejected.
* Skills are never imported or executed as Python.
* Web content cannot create, activate or update a skill; only an explicit user
  request through the tool path can do that.
* A text/web review UI is deferred; voice activation is the current approval
  mechanism.
* Manual host edits are possible, but `skill.json` remains the canonical record;
  there is no automatic validation UI for hand-edited JSON.
