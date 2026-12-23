"""Build the MCP toolsets used by the LiveKit voice agent.

The filesystem server is deliberately one process with two roots:
* `skills/` is writable, so the agent can create or edit skills;
* `transcripts/` and `prompts/` are read-only per-root.

The web side uses SearXNG for search (through `mcp-searxng`) and the official
Model Context Protocol fetch server for individual pages. The fetch server runs
in Docker so its MCP Python SDK version cannot conflict with LiveKit's.
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from livekit.agents import mcp
from livekit.agents.llm.mcp import MCPToolResultContext

LOG = logging.getLogger("madam-livekit-mcp")

FILESYSTEM_PACKAGE = os.environ.get(
    "MADAM_MCP_FILESYSTEM_PACKAGE",
    "@modelcontextprotocol/server-filesystem@2.5.0",
)
SEARXNG_PACKAGE = os.environ.get(
    "MADAM_MCP_SEARXNG_PACKAGE",
    "mcp-searxng@2.15.0",
)
FETCH_IMAGE = os.environ.get("MADAM_MCP_FETCH_IMAGE", "mcp/fetch")

WORKSPACE_TOOLS = {
    "read_text_file",
    "read_multiple_files",
    "list_directory",
    "list_directory_with_sizes",
    "directory_tree",
    "search_files",
    "get_file_info",
    "create_directory",
    "write_file",
    "edit_file",
    "append_file",
}

SEARCH_TOOLS = {
    "searxng_web_search",
}


def _tool_name(tool: object) -> str:
    name = getattr(tool, "id", "")
    return name if isinstance(name, str) else ""


def _searxng_base(url: str) -> str:
    value = (url or "").strip().rstrip("/")
    if value.endswith("/search"):
        value = value[: -len("/search")]
    return value or "http://127.0.0.1:8890"


MAX_WEB_RESULT_CHARS = 4_000


def _short_web_result(context: MCPToolResultContext) -> str:
    """Keep web pages/search results inside the small voice context."""
    parts: list[str] = []
    for item in context.result.content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            parts.append(text)
        else:
            parts.append(item.model_dump_json(by_alias=True))
    result = "\n".join(parts).strip()
    if not result:
        return "De webtool gaf geen leesbaar resultaat."
    if len(result) > MAX_WEB_RESULT_CHARS:
        result = result[:MAX_WEB_RESULT_CHARS].rstrip() + "\n[webresultaat afgekapt]"
    return result


class LongLivedMCPToolset(mcp.MCPToolset):
    """Keep the MCP child process alive across AgentSession restarts."""

    async def aclose(self) -> None:
        # AgentSession closes its toolsets at the end of every press. The MCP
        # servers intentionally outlive that session; the job closes them.
        return None

    async def shutdown(self) -> None:
        await super().aclose()


async def close_mcp_toolsets(toolsets: list[mcp.MCPToolset]) -> None:
    for toolset in toolsets:
        try:
            if isinstance(toolset, LongLivedMCPToolset):
                await toolset.shutdown()
            else:
                await toolset.aclose()
        except Exception:
            LOG.debug("could not close MCP toolset", exc_info=True)


async def _setup(
    label: str,
    toolset: mcp.MCPToolset,
    allowed: set[str] | None = None,
) -> mcp.MCPToolset | None:
    try:
        await toolset.setup()
        if allowed is not None:
            toolset.filter_tools(lambda tool: _tool_name(tool) in allowed)
            kept = [_tool_name(tool) for tool in toolset.tools]
            LOG.info("%s MCP tools: %s", label, ", ".join(sorted(kept)) or "(none)")
        else:
            LOG.info("%s MCP tools loaded", label)
        return toolset
    except Exception:
        LOG.exception("%s MCP server could not be started", label)
        try:
            if isinstance(toolset, LongLivedMCPToolset):
                await toolset.shutdown()
            else:
                await toolset.aclose()
        except Exception:
            LOG.debug("could not close failed %s toolset", label, exc_info=True)
        return None


async def build_mcp_toolsets(
    *,
    skills_dir: Path,
    transcripts_dir: Path,
    prompts_dir: Path,
) -> list[mcp.MCPToolset]:
    """Start and filter the configured MCP servers for one agent job."""
    transcripts_dir.mkdir(parents=True, exist_ok=True)
    prompts_dir.mkdir(parents=True, exist_ok=True)
    skills_dir.mkdir(parents=True, exist_ok=True)

    workspace = LongLivedMCPToolset(
        id="workspace",
        mcp_server=mcp.MCPServerStdio(
            command="npx",
            args=[
                "-y",
                FILESYSTEM_PACKAGE,
                "--read-only-dir",
                str(transcripts_dir),
                "--read-only-dir",
                str(prompts_dir),
                str(skills_dir),
            ],
            client_session_timeout_seconds=30,
        ),
    )

    searxng_url = _searxng_base(os.environ.get("MADAM_SEARXNG_URL", ""))
    search = LongLivedMCPToolset(
        id="web_search",
        mcp_server=mcp.MCPServerStdio(
            command="npx",
            args=["-y", SEARXNG_PACKAGE],
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": os.environ.get("HOME", ""),
                "SEARXNG_URL": searxng_url,
            },
            client_session_timeout_seconds=45,
            tool_result_resolver=_short_web_result,
        ),
    )

    fetch = LongLivedMCPToolset(
        id="web_fetch",
        mcp_server=mcp.MCPServerStdio(
            command="docker",
            args=["run", "-i", "--rm", FETCH_IMAGE],
            client_session_timeout_seconds=60,
            tool_result_resolver=_short_web_result,
        ),
    )

    toolsets: list[mcp.MCPToolset] = []
    results = await asyncio.gather(
        _setup("workspace", workspace, WORKSPACE_TOOLS),
        _setup("web search", search, SEARCH_TOOLS),
        _setup("web fetch", fetch, None),
    )
    toolsets.extend(toolset for toolset in results if toolset is not None)
    return toolsets
