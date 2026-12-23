/**
 * Session-manager MCP server for the Kartonnen Madam voice assistant.
 *
 * This process is launched by Cline as a stdio MCP server. It deliberately
 * talks to the Python agent's internal session API instead of opening SQLite
 * directly, so session ownership and lifecycle stay in one place.
 */
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";

const BASE_URL = (
  process.env.MADAM_INTERNAL_URL || "http://agent:8787"
).replace(/\/$/, "");
const TOKEN = process.env.MADAM_INTERNAL_TOKEN || "";

async function request(
  path: string,
  init?: { method?: string; body?: unknown },
): Promise<any> {
  const headers: Record<string, string> = {
    accept: "application/json",
  };
  if (init?.body !== undefined) {
    headers["content-type"] = "application/json";
  }
  if (TOKEN) headers["X-Madam-Internal"] = TOKEN;
  const response = await fetch(`${BASE_URL}${path}`, {
    method: init?.method || "GET",
    headers,
    body:
      init?.body === undefined ? undefined : JSON.stringify(init.body),
  });
  const text = await response.text();
  let payload: any = null;
  try {
    payload = text ? JSON.parse(text) : null;
  } catch {
    payload = { raw: text };
  }
  if (!response.ok) {
    const detail =
      payload && typeof payload.detail === "string"
        ? payload.detail
        : text.slice(0, 300);
    throw new Error(`session API ${response.status}: ${detail}`);
  }
  return payload;
}

function textResult(value: unknown, isError = false) {
  return {
    content: [
      {
        type: "text" as const,
        text: typeof value === "string" ? value : JSON.stringify(value, null, 2),
      },
    ],
    isError,
  };
}

const server = new Server(
  { name: "session-manager", version: "0.1.0" },
  { capabilities: { tools: {} } },
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    {
      name: "session_list",
      description:
        "List recent voice conversation sessions with status, title, summary and timestamps. Use this to find a previous conversation.",
      inputSchema: {
        type: "object",
        properties: {
          limit: { type: "number", description: "Maximum sessions, 1-100." },
          status: {
            type: "string",
            enum: ["active", "ended", "abandoned"],
            description: "Optional status filter.",
          },
          query: {
            type: "string",
            description: "Optional text search in titles, summaries and messages.",
          },
        },
        additionalProperties: false,
      },
    },
    {
      name: "session_read",
      description:
        "Read the full transcript of one voice conversation, including message timestamps. Use the active session ID for the current conversation or an ID returned by session_list.",
      inputSchema: {
        type: "object",
        properties: {
          session_id: { type: "string", description: "Session ID." },
          limit: { type: "number", description: "Maximum messages, default 200." },
        },
        required: ["session_id"],
        additionalProperties: false,
      },
    },
    {
      name: "session_end",
      description:
        "End the active voice session after the user has clearly asked to stop the conversation. This archives the transcript; it does not delete it.",
      inputSchema: {
        type: "object",
        properties: {
          session_id: {
            type: "string",
            description: "The active session ID inserted in the system prompt.",
          },
          reason: {
            type: "string",
            description: "Optional short reason for ending the session.",
          },
        },
        required: ["session_id"],
        additionalProperties: false,
      },
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (call) => {
  const name = call.params.name;
  const args = (call.params.arguments || {}) as Record<string, unknown>;
  try {
    if (name === "session_list") {
      const params = new URLSearchParams();
      params.set("limit", String(args.limit ?? 20));
      if (args.status) params.set("status", String(args.status));
      if (args.query) params.set("q", String(args.query));
      return textResult(await request(`/internal/sessions?${params}`));
    }
    if (name === "session_read") {
      const sessionId = String(args.session_id || "").trim();
      if (!sessionId) return textResult("session_id is required", true);
      const limit = String(args.limit ?? 200);
      return textResult(
        await request(
          `/internal/sessions/${encodeURIComponent(sessionId)}?limit=${encodeURIComponent(limit)}`,
        ),
      );
    }
    if (name === "session_end") {
      const sessionId = String(args.session_id || "").trim();
      if (!sessionId) return textResult("session_id is required", true);
      return textResult(
        await request(
          `/internal/sessions/${encodeURIComponent(sessionId)}/end`,
          {
            method: "POST",
            body: { reason: args.reason ? String(args.reason) : null },
          },
        ),
      );
    }
    return textResult(`unknown tool: ${name}`, true);
  } catch (error) {
    return textResult(
      error instanceof Error ? error.message : String(error),
      true,
    );
  }
});

await server.connect(new StdioServerTransport());
