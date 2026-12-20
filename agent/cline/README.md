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

The sidecar uses `ClineCore` in local mode. Cline's native file tools
(`read_files`, `editor`) are enabled; `run_commands`, `fetch_web_content` and
`search_codebase` remain disabled by policy. Skills, `ask_question`, the web
bridge and the native file tools are enabled.

The agent's workspace is `/workspace`. The host skills directory is mounted
there as `/workspace/skills`, alongside the existing
`/workspace` game-project area. The native Cline file tools therefore use the
same implementations and tool names as the VS Code agent, while the sidecar
does not need a separate file-editing service.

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

`agent/cline/workspace` is mounted at `/workspace`; the host skills directory
`agent/cline/config/skills` is additionally mounted at `/workspace/skills` so
the native file tools can edit skills with workspace-relative paths.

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
- Skill management is delegated to Cline's native file tools, not to a
  sidecar-specific API or MCP server. The agent uses `read_files` to inspect an
  existing `SKILL.md` and `editor` to change it after an explicit request.
  Paths are relative to `/workspace`; skills live under
  `/workspace/skills/<slug>/SKILL.md`.
- The native `skills` tool remains responsible for invoking/loading a skill;
  the file tools only change the host-mounted files.
- Cline's native editor accepts absolute paths as well as paths relative to the
  workspace. The sidecar does not have VS Code's interactive approval layer, so
  the system prompt restricts the agent to relative paths inside `/workspace`.
  If stronger enforcement is needed later, add a generic workspace-path
  executor around the native tools rather than a separate editing endpoint.
- The `/workspace/skills` mount is the same host directory as
  `/config/skills`; editing one updates the other.
