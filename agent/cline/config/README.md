# Cline sidecar config

This directory is the host-mounted Cline configuration root (`CLINE_DIR=/config`).

```text
config/
  data/settings/cline_mcp_settings.json   # MCP servers (empty by default)
  data/db/                                # Cline sessions DB
  data/sessions/                          # Cline session artifacts
  skills/<slug>/SKILL.md                  # host-editable skills
  rules/
  hooks/
  plugins/
```

Edit these files on the host; no image rebuild is needed. `data/` is runtime
state and is ignored by git. Skills and MCP settings are intentionally visible
and editable on the host.

The skills directory is also mounted at `/workspace/skills`, so the native
Cline `read_files` and `editor` tools can edit skills with the
same file tools used elsewhere in the agent workspace. The native `skills` tool
still discovers the same files through `/config/skills`.
