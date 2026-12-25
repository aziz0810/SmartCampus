const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

/** Question typed on the home page, sent when the chat opens. */
export const FIRST_QUESTION_KEY = "smartcampus.first-question";

export interface VisitorSession {
  session_id: string;
  access_token: string;
  expires_at: string;
  message_limit: number;
  memory_limit: number;
  messages_remaining: number;
}

export interface AgentSource {
  type?: string;
  id?: number;
  code?: string;
  name?: string;
  title?: string;
  citation?: number;
  page?: number | null;
  section?: string | null;
  institution?: string | null;
  excerpt?: string;
  is_demo?: boolean;
  review_required?: boolean;
  source_url?: string | null;
  consulted_on?: string | null;
}

export interface VisitorMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  sources?: AgentSource[] | null;
  created_at: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** The stored visitor session is unusable (unknown, expired or bad token). */
export function isSessionGone(error: unknown): boolean {
  return (
    error instanceof ApiError && [401, 404, 410].includes(error.status)
  );
}

interface AddedMessage {
  message: VisitorMessage;
  messages_remaining: number;
}

async function request(
  path: string,
  init?: RequestInit,
  accessToken?: string,
): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (init?.body) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }

  const response = await fetch(`${apiBaseUrl}${path}`, {
    ...init,
    headers,
  }).catch(() => {
    // fetch only rejects when the server cannot be reached at all.
    throw new ApiError("Impossible de joindre le serveur SmartCampus.", 0);
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as
      | { detail?: unknown; error?: { message?: string } }
      | null;
    // Session routes answer {detail}; chat/LLM routes answer {error: {message}}.
    const message =
      (typeof body?.detail === "string" ? body.detail : undefined) ??
      body?.error?.message;
    throw new ApiError(
      message ?? `API request failed (${response.status}).`,
      response.status,
    );
  }
  return response;
}

export async function createVisitorSession(): Promise<VisitorSession> {
  const response = await request("/api/visitor-sessions", { method: "POST" });
  return (await response.json()) as VisitorSession;
}

export async function getVisitorMessages(
  sessionId: string,
  accessToken: string,
): Promise<VisitorMessage[]> {
  const response = await request(
    `/api/visitor-sessions/${encodeURIComponent(sessionId)}/messages`,
    undefined,
    accessToken,
  );
  return (await response.json()) as VisitorMessage[];
}

export async function addVisitorMessage(
  sessionId: string,
  accessToken: string,
  content: string,
): Promise<AddedMessage> {
  const response = await request(
    `/api/visitor-sessions/${encodeURIComponent(sessionId)}/messages`,
    { method: "POST", body: JSON.stringify({ content }) },
    accessToken,
  );
  return (await response.json()) as AddedMessage;
}

export interface VisitorChatReply {
  user_message: VisitorMessage;
  assistant_message: VisitorMessage;
  messages_remaining: number;
  model: string;
  request_id: string;
  grounded: false;
}

/** Send a message and get the assistant reply, using the session memory (SA-37). */
export async function chatInVisitorSession(
  sessionId: string,
  accessToken: string,
  message: string,
): Promise<VisitorChatReply> {
  const response = await request(
    `/api/visitor-sessions/${encodeURIComponent(sessionId)}/chat`,
    { method: "POST", body: JSON.stringify({ message }) },
    accessToken,
  );
  return (await response.json()) as VisitorChatReply;
}

export interface VisitorAgentChatReply {
  reply: string;
  intent: string;
  detected_language: string;
  grounded: boolean;
  sources: AgentSource[];
  tool_calls: Array<{
    tool_name: string;
    status: string;
    reason?: string | null;
  }>;
  messages_remaining: number | null;
  model: string;
  request_id: string;
}

/** Send a message to the tool-enabled visitor agent chat endpoint. */
export async function agentChatInVisitorSession(
  sessionId: string,
  accessToken: string,
  message: string,
): Promise<VisitorAgentChatReply> {
  const response = await request(
    `/api/visitor-sessions/${encodeURIComponent(sessionId)}/agent-chat`,
    { method: "POST", body: JSON.stringify({ message }) },
    accessToken,
  );
  return (await response.json()) as VisitorAgentChatReply;
}

export async function deleteVisitorSession(
  sessionId: string,
  accessToken: string,
): Promise<void> {
  await request(
    `/api/visitor-sessions/${encodeURIComponent(sessionId)}`,
    { method: "DELETE" },
    accessToken,
  );
}
