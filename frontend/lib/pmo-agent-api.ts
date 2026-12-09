import { request } from "@/lib/api";

// --- Shapes of backend/app/pmo_agent/api.py (datetimes are ISO strings) ---------------------

export type PmoLanguage = "en" | "ar";
/** A turn's status; a turn whose job died shows `error` (or `incomplete`) with `interrupted`. */
export type PmoMessageStatus = "streaming" | "done" | "incomplete" | "error";

export type PmoConversation = {
  id: string;
  /** Null: a conversation about the whole portfolio. */
  project_id: string | null;
  title: string;
  language: PmoLanguage;
  created_at: string;
  updated_at: string;
  /** A turn of the conversation has not finished. */
  running: boolean;
};

/** A record the answer cites: `id` is the key in `PmoMessage.refs` (for example `P1`, `A:1010`). */
export type PmoRef = { type: string; label: string; href: string };

/** A chart or table the answer shows. `kind` is one of `kpis`, `trend`, `forecast`, `chain`,
 * `table`; `data` is that visual's payload. */
export type PmoVisualKind = "kpis" | "trend" | "forecast" | "chain" | "table";
export type PmoVisual = { kind: PmoVisualKind; data: Record<string, unknown> };

export type PmoMessage = {
  id: string;
  seq: number;
  role: string;
  status: PmoMessageStatus;
  /** A dead turn shows `interrupted`. */
  error_code: string | null;
  /** Only the shown parts: `text`, `stop`, `language`, `steps`. */
  content: {
    text?: string;
    stop?: string | null;
    language?: string;
    /** One chip per tool call, in order (the tool's name only). */
    steps?: { tool: string }[];
  };
  figure_flags: unknown[];
  refs: Record<string, PmoRef>;
  visuals: PmoVisual[];
  tier: string | null;
  model: string | null;
  provider: string | null;
  created_at: string;
};

export type PmoConversationDetail = { conversation: PmoConversation; messages: PmoMessage[] };

/** The queued turn: `message_id` is the assistant's message, whose events are the stream. */
export type PmoQueued = { message_id: string; user_message_id: string };

export type PmoConversationIn = { title?: string; language?: PmoLanguage };

const id = encodeURIComponent;
const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const pmoAgentApi = {
  /** Start a conversation about a project, or about the portfolio when `projectId` is null. */
  createConversation(
    projectId: string | null,
    body: PmoConversationIn = {},
  ): Promise<PmoConversation> {
    const path =
      projectId === null
        ? "/pmo-agent/portfolio/conversations"
        : `/projects/${id(projectId)}/pmo-agent/conversations`;
    return request(path, json("POST", body));
  },
  /** The person's conversations about a project (or the portfolio when null), most recent first. */
  listConversations(projectId: string | null): Promise<PmoConversation[]> {
    const path =
      projectId === null
        ? "/pmo-agent/portfolio/conversations"
        : `/projects/${id(projectId)}/pmo-agent/conversations`;
    return request(path);
  },
  /** The conversation with its messages, oldest first. */
  getConversation(conversationId: string): Promise<PmoConversationDetail> {
    return request(`/pmo-agent/conversations/${id(conversationId)}`);
  },
  /** Add the person's message and queue the agent's turn (202). */
  sendMessage(conversationId: string, text: string): Promise<PmoQueued> {
    return request(
      `/pmo-agent/conversations/${id(conversationId)}/messages`,
      json("POST", { text }),
    );
  },
  /** The URL of a turn's event stream (server-sent events), from after `after`. */
  eventsPath(messageId: string, after = 0): string {
    return `/pmo-agent/messages/${id(messageId)}/events?after=${after}`;
  },
};
