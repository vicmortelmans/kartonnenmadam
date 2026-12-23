# Cline sidecar config

This directory is the host-mounted Cline configuration root (`CLINE_DIR=/config`).

```text
config/
  data/settings/cline_mcp_settings.json   # MCP servers (copy the example)
  data/db/                                # Cline sessions DB
  data/sessions/                          # Cline session artifacts
  skills/<slug>/SKILL.md                  # host-editable skills
  rules/
  hooks/
  plugins/
```

Copy `mcp-settings.example.json` to
`data/settings/cline_mcp_settings.json` to enable the session manager. It
provides `session-manager__session_list`, `session-manager__session_read` and
`session-manager__session_end`; the server talks to the agent's internal
`/internal/sessions` API. The MCP child inherits `MADAM_INTERNAL_TOKEN` from the
Cline container, so no token belongs in this JSON file.

Edit these files on the host; no image rebuild is needed. `data/` is runtime
state and is ignored by git. Skills and MCP settings are intentionally visible
and editable on the host.

The skills directory is also mounted at `/workspace/skills`, so the native
Cline `read_files` and `editor` tools can edit skills with the
same file tools used elsewhere in the agent workspace. The native `skills` tool
still discovers the same files through `/config/skills`.
