# madam-cline sidecar

Node 22 / TypeScript sidecar that runs the Cline SDK agent for the Kartonnen
Madam voice service. The Python FastAPI service remains responsible for STT,
TTS, audio, game logic and the public API.

## Runtime

```text
madam-agent (Python/FastAPI)  :8787   public
        │ internal HTTP
        ▼
madam-cline (Node/Cline SDK) :8790   internal only
```

The sidecar uses `ClineCore` in local mode. Coding tools (`read_files`,
`run_commands`, `editor`, `apply_patch`, `search_codebase`,
`fetch_web_content`) are disabled by policy. Skills, `ask_question` and custom
tools are enabled.

## Host-mounted configuration

`CLINE_DIR=/config`:

```text
agent/cline/config/
  data/settings/cline_mcp_settings.json
  data/db/                        # sessions database
  data/sessions/                  # session artifacts
  skills/<slug>/SKILL.md
  rules/
  hooks/
  plugins/
```

`agent/cline/workspace` is mounted at `/workspace`.

These paths are on the host. Edit skills or MCP settings directly; the sidecar
reads them without rebuilding the image. `data/` and `workspace/` are runtime
state and ignored by git.

## API

- `GET /health`
- `POST /v1/run` — `{text, session_id?}` → final reply
- `POST /v1/stream` — NDJSON events: `session`, `text-delta`, `progress`,
  `question`, `final`, `error`
- `POST /v1/answer` — `{request_id, answer}` to resume an `ask_question` call

The `ask_question` event contains a `request_id`; the voice layer speaks the
question and posts the next transcript to `/v1/answer`.

## Build and run

```bash
cd agent
docker compose build cline-agent
docker compose up -d cline-agent
```

The sidecar is not published on a host port; it is reachable from the Python
container as `http://madam-cline:8790`.

## Notes

- `web_search` and `fetch_page` call the Python internal tool bridge, so the
  existing SearXNG, SSRF and fallback behaviour is preserved.
- `echo_topic` was a Phase 0 smoke tool and is no longer registered.
- Cline may generate its own session ID even when one is requested. The sidecar
  aliases the requested ID to the Cline session for the process lifetime.
- The Python service uses `/v1/stream` and extracts the final/question events;
  `ask_question` returns `needs_input`, and the next turn resumes it.
- Skills use Cline's `SKILL.md` format. YAML frontmatter is parsed strictly by
  the SDK; quote descriptions containing `:` or the skill is silently omitted
  from the catalog.
- Skill management tools: `list_skills`, `update_skill`, `create_skill`. They
  write only under `/config/skills`, validate the slug, quote YAML values, and
  append to `skills/audit.jsonl`. The agent can therefore save corrected rules
  into an existing skill after an explicit request.
- The native `skills` tool remains responsible for invoking/loading a skill;
  `update_skill`/`create_skill` only change the host-mounted files.
