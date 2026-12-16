import type { AgentSource } from "./api";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export interface StaffPermissionOut {
  permission: string;
  institution_id: number;
}

export interface UserOut {
  id: number;
  email: string;
  full_name: string;
  role: string;
  canonical_role: "candidat" | "responsable";
  institution_id: number | null;
  permissions: StaffPermissionOut[];
  effective_permissions: string[];
  is_active: boolean;
  last_login_at: string | null;
}

export interface AuthTokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: UserOut;
}

export interface ConversationMessageOut {
  id: number;
  role: "user" | "assistant";
  content: string;
  detected_language: string | null;
  intent: string | null;
  sources: AgentSource[] | null;
  created_at: string;
}

export interface ConversationSummaryOut {
  id: number;
  candidate_id: number;
  visitor_session_id: string | null;
  title: string | null;
  channel: "texte" | "audio";
  language: string | null;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ConversationDetailOut {
  id: number;
  candidate_id: number;
  visitor_session_id: string | null;
  title: string | null;
  channel: "texte" | "audio";
  language: string | null;
  created_at: string;
  updated_at: string;
  messages: ConversationMessageOut[];
}

export interface ClaimVisitorSessionResponse {
  conversation: ConversationDetailOut;
  messages_imported: number;
  already_claimed: boolean;
}

export interface CandidateProfileOut {
  user_id: number;
  email: string;
  full_name: string;
  academic_level: string | null;
  qualification_id: number | null;
  favorite_subjects: string[] | null;
  interests: string[] | null;
  career_goal: string | null;
  constraints: string[] | null;
  preferred_language: string | null;
  created_at: string;
  updated_at: string;
}

export interface CandidateSummaryForStaff {
  user_id: number;
  email: string;
  full_name: string;
  is_active: boolean;
  academic_level: string | null;
  preferred_language: string | null;
  conversation_count: number;
  last_login_at: string | null;
}

export class AuthApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly detail?: unknown,
  ) {
    super(message);
    this.name = "AuthApiError";
  }
}

async function apiRequest<T>(
  path: string,
  init: RequestInit = {},
  accessToken?: string | null,
): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (accessToken) {
    headers.set("Authorization", `Bearer ${accessToken}`);
  }
  const res = await fetch(`${apiBaseUrl}${path}`, { ...init, headers }).catch(() => {
    throw new AuthApiError("Le serveur SmartCampus ne répond pas. Réessayez dans un instant.", 0);
  });
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as
      | { detail?: unknown }
      | null;
    const message =
      typeof body?.detail === "string"
        ? body.detail
        : typeof body?.detail === "object" &&
            body.detail !== null &&
            "message" in body.detail &&
            typeof (body.detail as { message?: unknown }).message === "string"
          ? (body.detail as { message: string }).message
          : `Erreur API (${res.status}).`;
    throw new AuthApiError(message, res.status, body?.detail);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export function apiLogin(
  email: string,
  password: string,
): Promise<AuthTokenResponse> {
  return apiRequest<AuthTokenResponse>("/api/v1/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function apiRegister(
  email: string,
  full_name: string,
  password: string,
  preferred_language?: string,
): Promise<AuthTokenResponse> {
  return apiRequest<AuthTokenResponse>("/api/v1/auth/register", {
    method: "POST",
    body: JSON.stringify({
      email,
      full_name,
      password,
      preferred_language: preferred_language || null,
    }),
  });
}

export function apiRefresh(refresh_token: string): Promise<AuthTokenResponse> {
  return apiRequest<AuthTokenResponse>("/api/v1/auth/refresh", {
    method: "POST",
    body: JSON.stringify({ refresh_token }),
  });
}

export function apiLogout(refresh_token: string): Promise<void> {
  return apiRequest<void>("/api/v1/auth/logout", {
    method: "POST",
    body: JSON.stringify({ refresh_token }),
  });
}

export function apiMe(accessToken: string): Promise<UserOut> {
  return apiRequest<UserOut>("/api/v1/auth/me", { method: "GET" }, accessToken);
}

export function apiClaimVisitorSession(
  accessToken: string,
  visitor_session_id: string,
  visitor_access_token: string,
  consent: boolean,
): Promise<ClaimVisitorSessionResponse> {
  return apiRequest<ClaimVisitorSessionResponse>(
    "/api/v1/conversations/claim-visitor-session",
    {
      method: "POST",
      body: JSON.stringify({
        visitor_session_id,
        visitor_access_token,
        consent,
      }),
    },
    accessToken,
  );
}

export function apiListConversations(
  accessToken: string,
): Promise<ConversationSummaryOut[]> {
  return apiRequest<ConversationSummaryOut[]>(
    "/api/v1/conversations",
    { method: "GET" },
    accessToken,
  );
}

export function apiCreateConversation(
  accessToken: string,
  title?: string,
): Promise<ConversationDetailOut> {
  return apiRequest<ConversationDetailOut>(
    "/api/v1/conversations",
    { method: "POST", body: JSON.stringify({ title: title || null }) },
    accessToken,
  );
}

export function apiGetConversation(
  accessToken: string,
  conversationId: number,
): Promise<ConversationDetailOut> {
  return apiRequest<ConversationDetailOut>(
    `/api/v1/conversations/${conversationId}`,
    { method: "GET" },
    accessToken,
  );
}

export function apiAddConversationMessage(
  accessToken: string,
  conversationId: number,
  content: string,
): Promise<ConversationMessageOut> {
  return apiRequest<ConversationMessageOut>(
    `/api/v1/conversations/${conversationId}/messages`,
    { method: "POST", body: JSON.stringify({ content }) },
    accessToken,
  );
}

export function apiDeleteConversation(
  accessToken: string,
  conversationId: number,
): Promise<void> {
  return apiRequest<void>(
    `/api/v1/conversations/${conversationId}`,
    { method: "DELETE" },
    accessToken,
  );
}

export function apiGetMyProfile(
  accessToken: string,
): Promise<CandidateProfileOut> {
  return apiRequest<CandidateProfileOut>(
    "/api/v1/candidates/me",
    { method: "GET" },
    accessToken,
  );
}

export interface AgentSourceConfigOut {
  source_key: string;
  label: string;
  description: string;
  is_enabled: boolean;
  updated_by_id: number | null;
}

export interface AgentToolConfigOut {
  tool_name: string;
  description: string;
  mutating: boolean;
  is_enabled: boolean;
  allowed_actors: Array<"visitor" | "candidat" | "responsable">;
  max_allowed_actors: Array<"visitor" | "candidat" | "responsable">;
  updated_by_id: number | null;
}

export interface AgentConfigResponse {
  sources: AgentSourceConfigOut[];
  tools: AgentToolConfigOut[];
}

export interface FormationRecommendationOut {
  formation_id: number;
  code: string;
  name: string;
  kind: string;
  institution: string;
  score: number;
  eligibility_status: "eligible" | "a_verifier" | "prerequis_non_remplis";
  matched_criteria: string[];
  prerequisites_to_check: string[];
  specialties: string[];
  tuition_preview: string | null;
  justification: string;
  is_demo: boolean;
}

export interface RecommendationsResponse {
  profile_complete: boolean;
  profile_used: Record<string, unknown>;
  recommendations: FormationRecommendationOut[];
}

export function apiGetMyRecommendations(
  accessToken: string,
  params?: {
    diplome?: string;
    niveau?: string;
    domaine?: string;
    objectifs?: string;
    moyenne?: number;
  },
): Promise<RecommendationsResponse> {
  const qs = new URLSearchParams();
  if (params?.diplome) qs.set("diplome", params.diplome);
  if (params?.niveau) qs.set("niveau", params.niveau);
  if (params?.domaine) qs.set("domaine", params.domaine);
  if (params?.objectifs) qs.set("objectifs", params.objectifs);
  if (params?.moyenne !== undefined) qs.set("moyenne", String(params.moyenne));
  const query = qs.toString();
  return apiRequest<RecommendationsResponse>(
    `/api/v1/candidates/me/recommendations${query ? `?${query}` : ""}`,
    { method: "GET" },
    accessToken,
  );
}

export function apiGetAgentConfig(
  accessToken: string,
): Promise<AgentConfigResponse> {
  return apiRequest<AgentConfigResponse>(
    "/api/v1/responsible/agent-config",
    { method: "GET" },
    accessToken,
  );
}

export function apiUpdateAgentSourceConfig(
  accessToken: string,
  sourceKey: string,
  is_enabled: boolean,
): Promise<AgentSourceConfigOut> {
  return apiRequest<AgentSourceConfigOut>(
    `/api/v1/responsible/agent-config/sources/${encodeURIComponent(sourceKey)}`,
    { method: "PUT", body: JSON.stringify({ is_enabled }) },
    accessToken,
  );
}

export function apiUpdateAgentToolConfig(
  accessToken: string,
  toolName: string,
  is_enabled: boolean,
  allowed_actors?: Array<"visitor" | "candidat" | "responsable">,
): Promise<AgentToolConfigOut> {
  return apiRequest<AgentToolConfigOut>(
    `/api/v1/responsible/agent-config/tools/${encodeURIComponent(toolName)}`,
    { method: "PUT", body: JSON.stringify({ is_enabled, allowed_actors }) },
    accessToken,
  );
}

export function apiUpdateMyProfile(
  accessToken: string,
  payload: {
    academic_level?: string | null;
    career_goal?: string | null;
    interests?: string[] | null;
    preferred_language?: string | null;
  },
): Promise<CandidateProfileOut> {
  return apiRequest<CandidateProfileOut>(
    "/api/v1/candidates/me",
    { method: "PATCH", body: JSON.stringify(payload) },
    accessToken,
  );
}

export function apiResponsibleMe(accessToken: string): Promise<UserOut> {
  return apiRequest<UserOut>(
    "/api/v1/responsible/me",
    { method: "GET" },
    accessToken,
  );
}

export function apiListCandidatesForStaff(
  accessToken: string,
): Promise<CandidateSummaryForStaff[]> {
  return apiRequest<CandidateSummaryForStaff[]>(
    "/api/v1/candidates",
    { method: "GET" },
    accessToken,
  );
}

export function apiGetCandidateForStaff(
  accessToken: string,
  candidateId: number,
): Promise<CandidateProfileOut> {
  return apiRequest<CandidateProfileOut>(
    `/api/v1/candidates/${candidateId}`,
    { method: "GET" },
    accessToken,
  );
}

export interface PendingConfirmationOut {
  action_id: string;
  tool_name: string;
  summary: string;
  status: string;
  expires_at: string;
}

export interface AgentChatResponse {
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
  pending_confirmations: PendingConfirmationOut[];
  model: string;
  request_id: string;
}

export interface ConfirmActionResponse {
  action_id: string;
  tool_name: string;
  status: "pending" | "confirmed" | "cancelled" | "expired";
  summary: string;
  result: Record<string, unknown> | null;
  decided_at: string | null;
}

export function apiCandidateAgentChat(
  accessToken: string,
  conversationId: number,
  message: string,
): Promise<AgentChatResponse> {
  return apiRequest<AgentChatResponse>(
    `/api/v1/conversations/${conversationId}/agent-chat`,
    { method: "POST", body: JSON.stringify({ message }) },
    accessToken,
  );
}

export function apiListPendingConfirmations(
  accessToken: string,
): Promise<PendingConfirmationOut[]> {
  return apiRequest<PendingConfirmationOut[]>(
    "/api/v1/agent/confirmations",
    { method: "GET" },
    accessToken,
  );
}

export function apiResolvePendingConfirmation(
  accessToken: string,
  actionId: string,
  approved: boolean,
): Promise<ConfirmActionResponse> {
  return apiRequest<ConfirmActionResponse>(
    `/api/v1/agent/confirmations/${encodeURIComponent(actionId)}`,
    { method: "POST", body: JSON.stringify({ approved }) },
    accessToken,
  );
}

export function apiAdminListUsers(accessToken: string): Promise<UserOut[]> {
  return apiRequest<UserOut[]>(
    "/api/v1/admin/users",
    { method: "GET" },
    accessToken,
  );
}

export function apiAdminToggleUserStatus(
  accessToken: string,
  userId: number,
  is_active: boolean,
): Promise<UserOut> {
  return apiRequest<UserOut>(
    `/api/v1/admin/users/${userId}/status`,
    { method: "PATCH", body: JSON.stringify({ is_active }) },
    accessToken,
  );
}
