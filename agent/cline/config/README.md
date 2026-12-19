# Cline sidecar config

This directory is the host-mounted Cline configuration root (`CLINE_DIR=/config`).

```text
config/
  data/settings/cline_mcp_settings.json   # MCP servers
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
