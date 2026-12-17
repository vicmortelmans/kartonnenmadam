# Skills workspace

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

## Lifecycle

1. **Create draft** — the user explicitly asks to teach a skill. The LLM fills
   `title`, `description`, `instructions` and optional triggers. The store
   writes a draft and an audit entry. Nothing is active yet.
2. **Review/read back** — the assistant reports the slug and reads the concept
   back.
3. **Activate** — a separate explicit “activeer skill <slug>” command moves the
   draft to `active/`. The active skill's instructions are added to the
   assistant's system prompt.
4. **Use** — when a trigger appears in a request, the assistant follows that
   skill's instructions without an unnecessary web search.
5. **Audit** — create/activate events are appended to `audit.jsonl`.

There is deliberately no voice-to-code path. The next layer may add executable
skills through isolated MCP servers and a sandbox, with review/approval.

## Voice examples

```text
“Welke vaardigheden heb je?”
“Leer een nieuwe vaardigheid: maak een ochtendbriefing met tijd, datum en een korte groet.”
“Activeer skill ochtendbriefing.”
“Doe de ochtendbriefing.”
```

## Boundaries

* Fields are length-limited and whitespace-normalized.
* Slugs are generated from titles and checked against a strict pattern.
* Paths are resolved and confined to the skills root; traversal is rejected.
* Skills are never imported or executed as Python.
* Web content cannot create or activate a skill; only an explicit user request
  through the tool path can do that.
* A text/web review UI is deferred; voice activation is the current approval
  mechanism.
