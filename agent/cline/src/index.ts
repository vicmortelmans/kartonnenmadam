import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, readdirSync, mkdirSync, writeFileSync, appendFileSync } from "node:fs";
import { join } from "node:path";
import { ClineCore, createTool } from "@cline/sdk";
import { z } from "zod";

const PORT = Number(process.env.CLINE_PORT || "8790");
const CLINE_DIR = process.env.CLINE_DIR || "/config";
const WORKSPACE = process.env.CLINE_WORKSPACE || "/workspace";
const PROVIDER_ID = process.env.CLINE_PROVIDER_ID || "openrouter";
const MODEL_ID =
  process.env.CLINE_MODEL_ID || "deepseek/deepseek-v4.1-flash-1017";
const KEY_FILE =
  process.env.CLINE_API_KEY_FILE || "/run/secrets/openrouter.key";
const REQUEST_TIMEOUT_MS = Number(process.env.CLINE_TIMEOUT_MS || "180000");
const INTERNAL_URL = (
  process.env.MADAM_INTERNAL_URL || "http://agent:8787"
).replace(/\/$/, "");
const INTERNAL_TOKEN = process.env.MADAM_INTERNAL_TOKEN || "";

const SYSTEM_PROMPT = `Je bent Kartonnen Madam, een Nederlandse stemassistent.
Antwoord in één of twee korte, gesproken zinnen. Gebruik geen markdown,
tabellen of lange URL's. Verzin geen feiten. Je hebt webtoegang via de
beschikbare hulpmiddelen. Gebruik een vaardigheid als de beschrijving bij de
vraag past. Als de gebruiker vraagt om een vaardigheid op te slaan of bij te
werken, gebruik je eerst list_skills om de juiste slug te vinden en daarna
update_skill (of create_skill voor een nieuwe vaardigheid). Schrijf de volledige,
bijgewerkte instructies in de skill; alleen een samenvatting is niet genoeg.
Als je informatie mist, stel dan één korte verduidelijkende vraag met de
ask_question-tool en wacht op het antwoord.`;

function readApiKey(): string {
  const envKey = process.env.CLINE_API_KEY?.trim();
  if (envKey) return envKey;
  if (existsSync(KEY_FILE)) return readFileSync(KEY_FILE, "utf8").trim();
  throw new Error(`missing API key: ${KEY_FILE}`);
}

interface EmittedEvent {
  type: string;
  [key: string]: unknown;
}

interface PendingQuestion {
  requestId: string;
  question: string;
  options: string[];
  resolve: (answer: string) => void;
  reject: (error: Error) => void;
}

class SessionState {
  readonly id: string;
  readonly listeners = new Set<(event: EmittedEvent) => void>();
  finalText = "";
  done = false;
  pendingQuestion: PendingQuestion | null = null;
  private resolveDone!: () => void;
  private resolveQuestion!: () => void;
  donePromise: Promise<void>;
  questionPromise: Promise<void>;

  constructor(id: string) {
    this.id = id;
    this.donePromise = this.newDonePromise();
    this.questionPromise = this.newQuestionPromise();
  }

  private newDonePromise(): Promise<void> {
    return new Promise((resolve) => {
      this.resolveDone = resolve;
    });
  }

  private newQuestionPromise(): Promise<void> {
    return new Promise((resolve) => {
      this.resolveQuestion = resolve;
    });
  }

  emit(event: EmittedEvent): void {
    for (const listener of this.listeners) listener(event);
  }

  ask(question: PendingQuestion): void {
    this.pendingQuestion = question;
    this.resolveQuestion();
  }

  finish(text: string): void {
    if (this.done) return;
    this.done = true;
    this.finalText = text;
    this.resolveDone();
  }

  reset(): void {
    this.finalText = "";
    this.done = false;
    this.pendingQuestion = null;
    this.donePromise = this.newDonePromise();
    this.questionPromise = this.newQuestionPromise();
  }
}

const sessions = new Map<string, SessionState>();
const sessionAliases = new Map<string, string>();
const orphanEvents = new Map<string, EmittedEvent[]>();
let activeState: SessionState | null = null;
const pendingQuestions = new Map<
  string,
  {
    sessionId: string;
    resolve: (answer: string) => void;
    reject: (error: Error) => void;
  }
>();

function getSession(id: string): SessionState {
  const canonical = sessionAliases.get(id) || id;
  let state = sessions.get(canonical);
  if (!state) {
    state = new SessionState(canonical);
    sessions.set(canonical, state);
  }
  return state;
}

function sessionFromEvent(event: any): string | undefined {
  return (
    event?.payload?.sessionId ||
    event?.payload?.event?.sessionId ||
    event?.sessionId
  );
}

function progressText(tool?: string): string | undefined {
  switch (tool) {
    case "web_search":
    case "fetch_web_content":
      return "Ik zoek even op het web.";
    case "fetch_page":
      return "Ik lees de pagina.";
    case "skills":
      return "Ik bekijk de vaardigheid.";
    default:
      return undefined;
  }
}

function emitAgentEvent(state: SessionState, source: any): void {
  const agentEvent = source?.event ?? source;
  const type = String(agentEvent?.type || "agent_event");
  if (type === "assistant-text-delta" || type === "assistant-reasoning-delta") {
    if (type === "assistant-text-delta") {
      state.emit({ type: "text-delta", text: String(agentEvent.text || "") });
    }
    return;
  }
  if (type === "content_start") {
    if (agentEvent.contentType === "text") {
      const text = String(agentEvent.text || agentEvent.accumulated || "");
      if (text) state.emit({ type: "text-delta", text });
      return;
    }
    if (agentEvent.contentType === "tool") {
      state.emit({
        type: "progress",
        event: "tool-started",
        tool: agentEvent.toolName || "tool",
        text: progressText(agentEvent.toolName),
      });
      return;
    }
    return;
  }
  if (type === "content_update") {
    return;
  }
  if (type === "tool-started") {
    state.emit({
      type: "progress",
      event: "tool-started",
      tool: agentEvent.toolCall?.toolName || "tool",
      text: progressText(agentEvent.toolCall?.toolName),
    });
    return;
  }
  if (type === "tool-finished") {
    state.emit({
      type: "progress",
      event: "tool-finished",
      tool: agentEvent.toolCall?.toolName || "tool",
    });
    return;
  }
  if (type === "content_end" && agentEvent.contentType === "tool") {
    state.emit({
      type: "progress",
      event: "tool-finished",
      tool: agentEvent.toolName || "tool",
    });
    try {
      const parsed = JSON.parse(String(agentEvent.output || ""));
      const resultSources: Array<{ title: string; url: string }> = [];
      if (Array.isArray(parsed?.results)) {
        for (const item of parsed.results) {
          if (item?.title && item?.url) {
            resultSources.push({
              title: String(item.title),
              url: String(item.url),
            });
          }
        }
      } else if (parsed?.title && parsed?.url) {
        resultSources.push({
          title: String(parsed.title),
          url: String(parsed.url),
        });
      }
      if (resultSources.length) {
        state.emit({ type: "sources", sources: resultSources });
      }
    } catch {
      // Tool output is not necessarily structured JSON.
    }
    return;
  }
  if (type === "run-failed") {
    state.emit({
      type: "error",
      error: String(agentEvent.error?.message || agentEvent.error || "agent failed"),
    });
    state.finish("");
    return;
  }
  if (type === "done") {
    const text = String(agentEvent.text || "");
    state.emit({ type: "final", reply: text });
    state.finish(text);
    return;
  }
  // Internal reasoning, usage and iteration events are deliberately not
  // forwarded to the voice layer.
}

async function bridge(path: string, payload: unknown): Promise<any> {
  const headers: Record<string, string> = {
    "content-type": "application/json",
  };
  if (INTERNAL_TOKEN) headers["X-Madam-Internal"] = INTERNAL_TOKEN;
  const response = await fetch(`${INTERNAL_URL}${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
  const text = await response.text();
  if (!response.ok) {
    throw new Error(`internal tool HTTP ${response.status}: ${text.slice(0, 300)}`);
  }
  return JSON.parse(text);
}

interface SkillFile {
  slug: string;
  name: string;
  description: string;
  instructions: string;
}

function skillSlug(value: string): string {
  const slug = String(value || "").trim().toLowerCase();
  if (!/^[a-z0-9][a-z0-9-]{0,63}$/.test(slug)) {
    throw new Error("ongeldige skill slug");
  }
  return slug;
}

function skillPath(slug: string): string {
  return join(CLINE_DIR, "skills", skillSlug(slug), "SKILL.md");
}

function parseSkillFile(slug: string): SkillFile {
  const path = skillPath(slug);
  if (!existsSync(path)) throw new Error(`skill niet gevonden: ${slug}`);
  const text = readFileSync(path, "utf8");
  const match = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?([\s\S]*)$/.exec(text);
  if (!match) throw new Error(`ongeldige skill frontmatter: ${slug}`);
  const data = match[1] || "";
  const name = /^name:\s*(.+)$/m.exec(data)?.[1]?.trim() || slug;
  let description = /^description:\s*(.+)$/m.exec(data)?.[1]?.trim() || "";
  if (description.startsWith('"') && description.endsWith('"')) {
    try {
      description = JSON.parse(description);
    } catch {
      description = description.slice(1, -1);
    }
  }
  return {
    slug: skillSlug(slug),
    name,
    description,
    instructions: (match[2] || "").trim(),
  };
}

function listSkillFiles(): SkillFile[] {
  const root = join(CLINE_DIR, "skills");
  if (!existsSync(root)) return [];
  const result: SkillFile[] = [];
  for (const entry of readdirSync(root, { withFileTypes: true })) {
    if (!entry.isDirectory()) continue;
    try {
      result.push(parseSkillFile(entry.name));
    } catch {
      // A malformed skill is omitted from the model catalog as well.
    }
  }
  return result.sort((a, b) => a.slug.localeCompare(b.slug));
}

function writeSkillFile(
  slugValue: string,
  description: string,
  instructions: string,
  action: "create" | "update",
): SkillFile {
  const slug = skillSlug(slugValue);
  const path = skillPath(slug);
  if (action === "create" && existsSync(path)) {
    throw new Error(`skill bestaat al: ${slug}`);
  }
  if (action === "update" && !existsSync(path)) {
    throw new Error(`skill niet gevonden: ${slug}`);
  }
  mkdirSync(join(CLINE_DIR, "skills", slug), { recursive: true });
  const cleanInstructions = String(instructions || "").trim();
  if (!cleanInstructions) throw new Error("skill-instructies zijn verplicht");
  const cleanDescription = String(description || "").replace(/\s+/g, " ").trim();
  const content =
    `---\nname: ${JSON.stringify(slug)}\n` +
    `description: ${JSON.stringify(cleanDescription)}\n---\n\n` +
    `${cleanInstructions}\n`;
  writeFileSync(path, content, "utf8");
  appendFileSync(
    join(CLINE_DIR, "skills", "audit.jsonl"),
    `${JSON.stringify({
      at: new Date().toISOString(),
      action,
      slug,
    })}\n`,
    "utf8",
  );
  return parseSkillFile(slug);
}

const listSkillsTool = createTool({
  name: "list_skills",
  description:
    "Toon de opgeslagen vaardigheden (skills) met slug en beschrijving. " +
    "Gebruik dit als de gebruiker vraagt welke vaardigheden je hebt of welke " +
    "skill bijgewerkt moet worden.",
  inputSchema: z.object({}),
  async execute() {
    return JSON.stringify({
      skills: listSkillFiles().map(({ slug, name, description }) => ({
        slug,
        name,
        description,
      })),
    });
  },
});

const updateSkillTool = createTool({
  name: "update_skill",
  description:
    "Werk een bestaande vaardigheid bij in /config/skills. Gebruik dit alleen " +
    "na een expliciet verzoek. Geef de volledige nieuwe instructies, niet alleen " +
    "een samenvatting.",
  inputSchema: z.object({
    slug: z.string(),
    description: z.string().optional(),
    instructions: z.string(),
  }),
  async execute(input: { slug: string; description?: string; instructions: string }) {
    const current = parseSkillFile(input.slug);
    const record = writeSkillFile(
      current.slug,
      input.description ?? current.description,
      input.instructions,
      "update",
    );
    return JSON.stringify(record);
  },
});

const createSkillTool = createTool({
  name: "create_skill",
  description:
    "Maak een nieuwe vaardigheid in /config/skills. Gebruik dit alleen na een " +
    "expliciet verzoek. Geef volledige instructies.",
  inputSchema: z.object({
    slug: z.string(),
    description: z.string(),
    instructions: z.string(),
  }),
  async execute(input: { slug: string; description: string; instructions: string }) {
    const record = writeSkillFile(
      input.slug,
      input.description,
      input.instructions,
      "create",
    );
    return JSON.stringify(record);
  },
});

const webSearchTool = createTool({

  name: "web_search",
  description:
    "Zoek actuele of feitelijke informatie op het web. Gebruik dit voor " +
    "informatie die niet met vaste kennis te beantwoorden is.",
  inputSchema: z.object({
    query: z.string(),
    max_results: z.number().int().min(1).max(5).optional(),
  }),
  async execute(input: { query: string; max_results?: number }) {
    const data = await bridge("/internal/tools/web_search", input);
    return JSON.stringify(data);
  },
});

const fetchPageTool = createTool({
  name: "fetch_page",
  description:
    "Lees de tekst van één publieke webpagina. Gebruik dit alleen als de " +
    "gebruiker een URL noemt of als een zoekresultaat onvoldoende is.",
  inputSchema: z.object({ url: z.string() }),
  async execute(input: { url: string }) {
    const data = await bridge("/internal/tools/fetch_page", input);
    return JSON.stringify(data);
  },
});

const echoTopic = createTool({
  name: "echo_topic",
  description: "Echo a topic for the Phase 0 sidecar smoke test.",
  inputSchema: z.object({ topic: z.string() }),
  async execute(input: { topic: string }) {
    return `ECHO:${input.topic}`;
  },
});

function toolPolicies(): Record<string, { enabled?: boolean; autoApprove?: boolean }> {
  return {
    read_files: { enabled: false },
    search_codebase: { enabled: false },
    run_commands: { enabled: false },
    fetch_web_content: { enabled: false },
    apply_patch: { enabled: false },
    editor: { enabled: false },
  };
}



async function createCore(apiKey: string): Promise<ClineCore> {
  return ClineCore.create({
    clientName: "kartonnen-madam",
    backendMode: "local",
    capabilities: {
      toolExecutors: {
        askQuestion: async (
          question: string,
          options: string[],
          context: { sessionId?: string },
        ) => {
          const sessionId = context.sessionId;
          if (!sessionId) throw new Error("ask_question without session");
          const state = sessions.get(sessionId) || activeState;
          if (!state) throw new Error("ask_question without session");
          const requestId = `ask_${randomUUID().replaceAll("-", "")}`;
          let resolveAnswer: (answer: string) => void = () => {};
          let rejectAnswer: (error: Error) => void = () => {};
          const answerPromise = new Promise<string>((resolve, reject) => {
            resolveAnswer = resolve;
            rejectAnswer = reject;
            const timer = setTimeout(() => {
              pendingQuestions.delete(requestId);
              reject(new Error("question timed out"));
            }, REQUEST_TIMEOUT_MS);
            pendingQuestions.set(requestId, {
              sessionId,
              resolve: (answer) => {
                clearTimeout(timer);
                resolve(answer);
              },
              reject: (error) => {
                clearTimeout(timer);
                reject(error);
              },
            });
          });
          state.ask({
            requestId,
            question,
            options: options || [],
            resolve: (answer) => {
              state.pendingQuestion = null;
              resolveAnswer(answer);
            },
            reject: (error) => {
              state.pendingQuestion = null;
              rejectAnswer(error);
            },
          });
          state.emit({
            type: "question",
            request_id: requestId,
            question,
            options: options || [],
          });
          return await answerPromise;
        },
      },
    },
  });
}

async function runSession(
  cline: ClineCore,
  text: string,
  sessionId: string,
): Promise<SessionState> {
  const state = getSession(sessionId);
  activeState = state;
  if (state.pendingQuestion) {
    const pending = state.pendingQuestion;
    state.pendingQuestion = null;
    pending.resolve(text);
    await Promise.race([
      state.donePromise,
      new Promise((_, reject) =>
        setTimeout(
          () => reject(new Error("agent request timed out")),
          REQUEST_TIMEOUT_MS,
        ),
      ),
    ]).catch((error) => {
      state.emit({
        type: "error",
        error: error instanceof Error ? error.message : String(error),
      });
      state.finish("");
    });
    return state;
  }
  state.reset();

  try {
    const canonical = sessionAliases.get(sessionId) || sessionId;
    const existing = await cline.get(canonical).catch(() => undefined);
    if (!existing) {
      const startPromise = cline.start({
        sessionId,
        prompt: text,
        interactive: true,
        config: {
          providerId: PROVIDER_ID,
          modelId: MODEL_ID,
          apiKey: readApiKey(),
          systemPrompt: SYSTEM_PROMPT,
          cwd: WORKSPACE,
          workspaceRoot: WORKSPACE,
          enableTools: true,
          enableSpawnAgent: false,
          enableAgentTeams: false,
          enableSkills: true,
          enableAskQuestion: true,
          enableReadFiles: false,
          enableSearch: false,
          enableBash: false,
          enableWebFetch: false,
          enableApplyPatch: false,
          enableEditor: false,
          extraTools: [
            listSkillsTool,
            updateSkillTool,
            createSkillTool,
            webSearchTool,
            fetchPageTool,
          ],
          maxIterations: 8,
        },
        toolPolicies: toolPolicies(),
      });
      // Cline's start promise may wait for an ask_question answer. Do not make
      // the HTTP stream depend on it: the question event must close the stream
      // so the voice layer can speak the question and send the next turn.
      startPromise.catch((error: unknown) => {
        state.emit({
          type: "error",
          error: error instanceof Error ? error.message : String(error),
        });
        state.finish("");
      });
      const registerStarted = (started: { sessionId: string }) => {
        if (started.sessionId !== sessionId) {
          const canonical = started.sessionId;
          sessions.set(canonical, state);
          sessionAliases.set(sessionId, canonical);
          const pending = orphanEvents.get(canonical);
          if (pending) {
            orphanEvents.delete(canonical);
            for (const event of pending) routeEvent(state, event);
          }
        }
      };
      // Register the generated Cline session as soon as start resolves. This
      // must also happen when start resolves after a question, otherwise the
      // resumed run's final events are routed as orphans and never close the
      // second HTTP stream.
      startPromise.then(registerStarted).catch(() => {});
      const startOutcome = await Promise.race([
        startPromise.then(() => "started"),
        state.questionPromise.then(() => "question"),
        new Promise<string>((_, reject) =>
          setTimeout(
            () => reject(new Error("agent start timed out")),
            REQUEST_TIMEOUT_MS,
          ),
        ),
      ]);
      if (startOutcome === "question") {
        return state;
      }
      const started = await startPromise;
      registerStarted(started);
    } else {
      const sendPromise = cline.send({ sessionId: canonical, prompt: text });
      sendPromise.catch((error: unknown) => {
        state.emit({
          type: "error",
          error: error instanceof Error ? error.message : String(error),
        });
        state.finish("");
      });
      const sendOutcome = await Promise.race([
        sendPromise.then(() => "sent"),
        state.questionPromise.then(() => "question"),
        new Promise<string>((_, reject) =>
          setTimeout(
            () => reject(new Error("agent send timed out")),
            REQUEST_TIMEOUT_MS,
          ),
        ),
      ]);
      if (sendOutcome === "question") {
        return state;
      }
      await sendPromise;
    }
    const outcome = await Promise.race([
      state.donePromise.then(() => "done"),
      state.questionPromise.then(() => "question"),
      new Promise<string>((_, reject) =>
        setTimeout(
          () => reject(new Error("agent request timed out")),
          REQUEST_TIMEOUT_MS,
        ),
      ),
    ]);
    if (outcome === "question") {
      return state;
    }
  } catch (error) {
    state.emit({
      type: "error",
      error: error instanceof Error ? error.message : String(error),
    });
    state.finish("");
  }
  return state;
}

function writeJson(res: ServerResponse, status: number, body: unknown): void {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(payload),
  });
  res.end(payload);
}

async function readJson(req: IncomingMessage): Promise<any> {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(Buffer.from(chunk));
  if (chunks.length === 0) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

async function handleStream(
  req: IncomingMessage,
  res: ServerResponse,
  cline: ClineCore,
): Promise<void> {
  const body = await readJson(req);
  const sessionId = String(
    body.session_id || `s_${randomUUID().replaceAll("-", "")}`,
  );
  const text = String(body.text || "").trim();
  if (!text) {
    writeJson(res, 400, { detail: "text is required" });
    return;
  }
  res.writeHead(200, {
    "content-type": "application/x-ndjson; charset=utf-8",
    "cache-control": "no-cache",
    connection: "keep-alive",
  });
  const state = getSession(sessionId);
  const writeEvent = (event: EmittedEvent) => {
    res.write(JSON.stringify({ session_id: sessionId, ...event }) + "\n");
  };
  state.listeners.add(writeEvent);
  writeEvent({ type: "session", session_id: sessionId });
  try {
    await runSession(cline, text, sessionId);
  } finally {
    state.listeners.delete(writeEvent);
    res.end();
  }
}

function startServer(cline: ClineCore): void {
  const server = createServer(async (req, res) => {
    try {
      const url = new URL(
        req.url || "/",
        `http://${req.headers.host || "localhost"}`,
      );
      if (req.method === "GET" && url.pathname === "/health") {
        const skillsDir = join(CLINE_DIR, "skills");
        const skillCount = existsSync(skillsDir)
          ? readdirSync(skillsDir, { withFileTypes: true }).filter((e) =>
              e.isDirectory(),
            ).length
          : 0;
        writeJson(res, 200, {
          status: "ok",
          provider: PROVIDER_ID,
          model: MODEL_ID,
          cline_dir: CLINE_DIR,
          workspace: WORKSPACE,
          skill_count: skillCount,
          sessions: sessions.size,
        });
        return;
      }
      if (req.method === "POST" && url.pathname === "/v1/stream") {
        await handleStream(req, res, cline);
        return;
      }
      if (req.method === "POST" && url.pathname === "/v1/answer") {
        const body = await readJson(req);
        const requestId = String(body.request_id || "");
        const pending = pendingQuestions.get(requestId);
        if (!pending) {
          writeJson(res, 404, { detail: "unknown question" });
          return;
        }
        pendingQuestions.delete(requestId);
        pending.resolve(String(body.answer || ""));
        writeJson(res, 200, { ok: true });
        return;
      }
      if (req.method === "POST" && url.pathname === "/v1/steer") {
        const body = await readJson(req);
        const sessionId = String(body.session_id || "");
        const text = String(body.text || "").trim();
        if (!sessionId || !text) {
          writeJson(res, 400, {
            detail: "session_id and text are required",
          });
          return;
        }
        const canonical = sessionAliases.get(sessionId) || sessionId;
        const state = sessions.get(canonical) || sessions.get(sessionId);
        if (!state || state.done) {
          writeJson(res, 409, { detail: "no active session" });
          return;
        }
        void cline
          .send({ sessionId: canonical, prompt: text, delivery: "steer" })
          .catch((error: unknown) => {
            state.emit({
              type: "error",
              error: error instanceof Error ? error.message : String(error),
            });
          });
        state.emit({ type: "steer", text });
        writeJson(res, 202, { ok: true, session_id: sessionId });
        return;
      }
      if (req.method === "POST" && url.pathname === "/v1/run") {
        const body = await readJson(req);
        const sessionId = String(
          body.session_id || `s_${randomUUID().replaceAll("-", "")}`,
        );
        const text = String(body.text || "").trim();
        if (!text) {
          writeJson(res, 400, { detail: "text is required" });
          return;
        }
        const state = await runSession(cline, text, sessionId);
        if (state.pendingQuestion) {
          writeJson(res, 200, {
            session_id: sessionId,
            status: "needs_input",
            request_id: state.pendingQuestion.requestId,
            question: state.pendingQuestion.question,
            options: state.pendingQuestion.options,
            reply: state.pendingQuestion.question,
          });
          return;
        }
        writeJson(res, 200, {
          session_id: sessionId,
          status: "ok",
          reply: state.finalText,
        });
        return;
      }
      writeJson(res, 404, { detail: "not found" });
    } catch (error) {
      writeJson(res, 500, {
        detail: error instanceof Error ? error.message : String(error),
      });
    }
  });
  server.listen(PORT, "0.0.0.0", () => {
    console.log(`madam-cline listening on ${PORT}`);
  });
}

function routeEvent(state: SessionState, event: any): void {
  if (event.type === "agent_event") {
    emitAgentEvent(state, event.payload);
  } else if (event.type === "ended") {
    state.finish(state.finalText);
  }
}

async function main(): Promise<void> {
  const cline = await createCore(readApiKey());
  cline.subscribe((event: any) => {
    const sessionId = sessionFromEvent(event);
    if (!sessionId) return;
    let state = sessions.get(sessionId);
    if (!state && activeState) {
      // Cline may generate its session id only after the first event. With one
      // voice turn at a time, route that first event stream to the active
      // request state and register the generated id.
      state = activeState;
      sessions.set(sessionId, state);
      if (state.id) sessionAliases.set(state.id, sessionId);
    }
    if (!state) {
      const pending = orphanEvents.get(sessionId) || [];
      pending.push(event);
      orphanEvents.set(sessionId, pending);
      return;
    }
    routeEvent(state, event);
  });
  startServer(cline);
}

main().catch((error) => {
  console.error("madam-cline failed", error);
  process.exitCode = 1;
});
