import { clearAuthToken, getAuthToken } from "./auth";
import { getPublicApiUrl } from "./env";

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  auth_provider?: "local" | "google" | string;
  created_at: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
  user: AuthUser;
}

export interface RegisterPayload {
  email: string;
  full_name: string;
  password: string;
}

export interface LoginPayload {
  email: string;
  password: string;
}

export interface DeleteAccountPayload {
  password?: string;
  confirm_email?: string;
}

export interface DeleteAccountResponse {
  deleted: boolean;
  deleted_workspace_count: number;
}

export interface WorkspaceBKTSettings {
  p_init: number;
  p_transit: number;
  p_slip: number;
  p_guess: number;
  mastery_threshold: number;
}

export type WorkspaceBKTSettingsOverride = Partial<WorkspaceBKTSettings>;

export interface WorkspaceSettingsUpdateRequest extends WorkspaceBKTSettingsOverride {
  is_public?: boolean;
  difficulty_level?: WorkspaceDifficultyLevel;
}

export interface RemovedEdgeInfo {
  source_key: string;
  target_key: string;
  weight: number;
  reason: string;
}

export type QuestionType = "mcq" | "short_answer" | "long_answer" | "applied";

export type WorkspaceSourceMode = "notes" | "syllabus";

export type WorkspaceDifficultyLevel = "auto" | "basic" | "standard" | "advanced";

export const ALL_DIFFICULTY_LEVELS: WorkspaceDifficultyLevel[] = [
  "auto",
  "basic",
  "standard",
  "advanced",
];

export const DIFFICULTY_LEVEL_LABELS: Record<WorkspaceDifficultyLevel, string> = {
  auto: "Auto",
  basic: "Basic",
  standard: "Standard",
  advanced: "Advanced",
};

export const DIFFICULTY_LEVEL_HINTS: Record<WorkspaceDifficultyLevel, string> = {
  auto: "Detects your PDF's natural grade and reading level automatically.",
  basic: "Clear, friendly recall questions and foundational definitions.",
  standard: "Balanced exam-level concepts, comparisons, and applications.",
  advanced: "Deeper analytical reasoning, multi-step problems, and nuance.",
};

export const QUESTION_TYPE_LABELS: Record<QuestionType, string> = {
  mcq: "MCQ",
  short_answer: "Short Answer",
  long_answer: "Long Answer",
  applied: "Applied",
};

export const QUESTION_TYPE_SHORT_LABELS: Record<QuestionType, string> = {
  mcq: "MCQ",
  short_answer: "Short",
  long_answer: "Long",
  applied: "Applied",
};

export const ALL_QUESTION_TYPES: QuestionType[] = [
  "mcq",
  "short_answer",
  "long_answer",
  "applied",
];

export interface WorkspaceIngestResponse {
  workspace_id: string;
  title: string;
  source_filename: string;
  is_public?: boolean;
  content_hash?: string | null;
  reused_existing?: boolean;
  ingest_status: string;
  ingest_progress: number;
  ingest_stage?: string | null;
  source_mode?: WorkspaceSourceMode;
  difficulty_level?: WorkspaceDifficultyLevel;
  reference_filename?: string | null;
  reference_style_summary?: string | null;
  enabled_question_types: QuestionType[];
  node_count: number;
  edge_count: number;
  chunk_count?: number;
  dropped_edges: RemovedEdgeInfo[];
  settings: WorkspaceBKTSettings;
  created_at: string;
}

export interface NodePackStatusRead {
  node_id: string;
  concept_key: string;
  pack_status: "queued" | "building" | "ready" | "failed" | string;
  pack_error?: string | null;
  question_counts_by_type: Record<string, number>;
  total_questions: number;
}

export interface WorkspaceIngestStatusResponse {
  workspace_id: string;
  title: string;
  ingest_status: "pending" | "processing" | "completed" | "failed" | string;
  ingest_progress: number;
  ingest_stage: string | null;
  ingest_error: string | null;
  source_mode?: WorkspaceSourceMode;
  difficulty_level?: WorkspaceDifficultyLevel;
  reference_filename?: string | null;
  reference_style_summary?: string | null;
  enabled_question_types: QuestionType[];
  node_count: number;
  edge_count: number;
  ready_node_count: number;
  building_node_count: number;
  queued_node_count: number;
  failed_node_count: number;
  total_question_count: number;
  nodes: NodePackStatusRead[];
}

export interface NodePrioritizeResponse {
  workspace_id: string;
  node_id: string;
  pack_status: string;
  prioritized: boolean;
  message: string;
}

export interface NodeRetryPackResponse {
  workspace_id: string;
  node_id: string;
  pack_status: string;
  pack_error?: string | null;
  scheduled: boolean;
  message: string;
}

export interface NodeGenerateFormatResponse {
  workspace_id: string;
  node_id: string;
  question_type: QuestionType;
  generated_count: number;
  total_count_for_format: number;
}

export interface NodeGenerateMoreResponse {
  workspace_id: string;
  node_id: string;
  question_type: QuestionType;
  generated_count: number;
  total_count_for_format: number;
  total_node_questions: number;
  skipped_duplicates: number;
  questions: DiagnosticQuestionPublic[];
}

export interface ConceptNode {
  id: string;
  concept_key: string;
  name: string;
  description: string;
  notes_markdown?: string | null;
  pack_status?: "queued" | "building" | "ready" | "failed" | string;
  pack_error?: string | null;
  source_page_ranges?: string[];
  question_counts_by_type?: Record<string, number>;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export interface PrerequisiteEdge {
  id: string;
  source_node_id: string;
  target_node_id: string;
  source_key: string;
  target_key: string;
  weight: number;
  rationale: string;
}

export interface WorkspaceGraphResponse {
  workspace_id: string;
  title: string;
  source_filename: string;
  is_public?: boolean;
  ingest_status?: string;
  ingest_progress?: number;
  ingest_stage?: string | null;
  source_mode?: WorkspaceSourceMode;
  difficulty_level?: WorkspaceDifficultyLevel;
  reference_filename?: string | null;
  reference_style_summary?: string | null;
  enabled_question_types?: QuestionType[];
  settings: WorkspaceBKTSettings;
  nodes: ConceptNode[];
  edges: PrerequisiteEdge[];
  topological_order: string[];
  created_at: string;
  updated_at: string;
}

export interface WorkspaceSummary {
  workspace_id: string;
  title: string;
  source_filename: string;
  is_public?: boolean;
  ingest_status?: string;
  ingest_progress?: number;
  source_mode?: WorkspaceSourceMode;
  difficulty_level?: WorkspaceDifficultyLevel;
  reference_filename?: string | null;
  reference_style_summary?: string | null;
  enabled_question_types?: QuestionType[];
  node_count: number;
  edge_count: number;
  settings: WorkspaceBKTSettings;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceListResponse {
  workspaces: WorkspaceSummary[];
}

export interface PublicWorkspaceSummary {
  workspace_id: string;
  title: string;
  source_mode?: WorkspaceSourceMode;
  difficulty_level?: WorkspaceDifficultyLevel;
  node_count: number;
  edge_count: number;
  cached_question_count: number;
  settings: WorkspaceBKTSettings;
  created_at: string;
  updated_at: string;
}

export interface PublicWorkspaceListResponse {
  workspaces: PublicWorkspaceSummary[];
}

export interface NodeMasteryRead {
  node_id: string;
  concept_key: string;
  name: string;
  p_mastery: number;
  attempts: number;
  correct_attempts: number;
  mastered: boolean;
  last_practiced_at: string | null;
}

export interface WorkspaceMasteryResponse {
  workspace_id: string;
  user_id: string;
  settings: WorkspaceBKTSettings;
  nodes: NodeMasteryRead[];
}

export interface WorkspaceSettingsUpdateResponse {
  workspace_id: string;
  is_public: boolean;
  difficulty_level?: WorkspaceDifficultyLevel;
  settings: WorkspaceBKTSettings;
  updated_at: string;
}

export interface WorkspaceDeleteResponse {
  workspace_id: string;
  deleted: boolean;
}

export type ReferenceQuestionStatus = "pending" | "solved" | "failed";

export interface ReferenceQuestion {
  id: string;
  workspace_id: string;
  question_label: string;
  marks: string | null;
  question_text: string;
  solution_markdown: string | null;
  status: ReferenceQuestionStatus;
  display_order: number;
  created_at: string;
}

export interface ReferenceQuestionListResponse {
  workspace_id: string;
  reference_filename: string | null;
  total_count: number;
  solved_count: number;
  pending_count: number;
  failed_count: number;
  questions: ReferenceQuestion[];
}

export interface ReferenceQuestionSolveResponse {
  question: ReferenceQuestion;
  cached: boolean;
  solved_count: number;
  total_count: number;
}

export interface DiagnosticNextRequest {
  target_node_id?: string | null;
  locked_node_id?: string | null;
  failed_node_id?: string | null;
  question_type?: QuestionType | null;
  allow_repeat?: boolean;
}

export interface DiagnosticQuestionPublic {
  question_id: string;
  node_id: string;
  concept_key: string;
  concept_name: string;
  question_type: QuestionType;
  question_text: string;
  options: string[];
  required_keywords?: string[];
  model_answer?: string | null;
  source_page_range?: string | null;
  origin?: string;
}

export type DiagnosticStatus =
  | "ok"
  | "topic_exhausted"
  | "all_mastered"
  | "format_not_generated"
  | "remediation_pending";

export interface DiagnosticNextResponse {
  workspace_id: string;
  user_id: string;
  status?: DiagnosticStatus;
  all_mastered: boolean;
  selection_reason: string;
  locked_node_id?: string | null;
  available_unseen_count?: number;
  total_question_count?: number;
  remediation_pending?: boolean;
  pack_status?: string | null;
  question: DiagnosticQuestionPublic | null;
}

export interface DiagnosticSubmitRequest {
  question_id: string;
  user_answer: string;
}

export interface AnswerDraftResponse {
  question_id: string;
  draft_text: string;
  updated_at: string | null;
}

export interface AnswerDraftDeleteResponse {
  question_id: string;
  deleted: boolean;
}

export interface RootGapStep {
  node_id: string;
  concept_key: string;
  name: string;
  p_mastery: number;
  mastery_threshold: number;
  depth: number;
  edge_weight: number | null;
}

export type GradingStatus = "correct" | "partial" | "incorrect";

export interface DiagnosticSubmitResponse {
  workspace_id: string;
  user_id: string;
  question_id: string;
  node_id: string;
  concept_key: string;
  is_correct: boolean;
  grading_status?: GradingStatus;
  score_percent?: number;
  feedback_note?: string | null;
  correct_answer: string;
  model_answer?: string | null;
  required_keywords?: string[];
  matched_keywords?: string[];
  missing_keywords?: string[];
  source_page_range?: string | null;
  micro_explanation: string;
  previous_p_mastery: number;
  updated_p_mastery: number;
  attempts: number;
  correct_attempts: number;
  mastered: boolean;
  root_gap: RootGapStep | null;
  root_gap_trace: RootGapStep[];
  recommended_next_node_id: string | null;
}

export interface DemoQuestionRequest {
  target_node_id?: string | null;
  question_type?: QuestionType | null;
  exclude_question_ids?: string[];
}

export interface DemoQuestionItem {
  question_id: string;
  node_id: string;
  concept_key: string;
  concept_name: string;
  question_type: QuestionType;
  question_text: string;
  options: string[];
  correct_answer: string;
  accepted_answers: string[];
  required_keywords?: string[];
  model_answer?: string | null;
  source_page_range?: string | null;
  origin?: string;
  micro_explanation: string;
}

export interface DemoQuestionResponse {
  workspace_id: string;
  has_question: boolean;
  question: DemoQuestionItem | null;
  available_count: number;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseErrorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      return body.detail;
    }
    if (Array.isArray(body.detail)) {
      const messages = body.detail
        .map((item) =>
          typeof item === "object" && item !== null && "msg" in item
            ? String((item as { msg: unknown }).msg)
            : null
        )
        .filter((msg): msg is string => Boolean(msg));
      if (messages.length > 0) {
        return messages.join("; ");
      }
    }
  } catch {
    // Fall back to status text when response is not JSON.
  }
  return response.statusText || `HTTP ${response.status}`;
}

async function requestJson<T>(
  url: string,
  init: RequestInit,
  opts?: { auth?: boolean }
): Promise<T> {
  const useAuth = opts?.auth !== false;
  const headers = new Headers(init.headers);
  if (useAuth) {
    const token = getAuthToken();
    if (token && !headers.has("Authorization")) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  const response = await fetch(url, { ...init, headers });
  if (!response.ok) {
    if (useAuth && response.status === 401) {
      clearAuthToken();
    }
    throw new ApiError(response.status, await parseErrorDetail(response));
  }
  return (await response.json()) as T;
}

export async function registerUser(
  payload: RegisterPayload
): Promise<AuthTokenResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AuthTokenResponse>(
    `${baseUrl}/api/auth/register`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { auth: false }
  );
}

export async function loginUser(payload: LoginPayload): Promise<AuthTokenResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AuthTokenResponse>(
    `${baseUrl}/api/auth/login`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { auth: false }
  );
}

export async function googleLogin(
  credential: string
): Promise<AuthTokenResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AuthTokenResponse>(
    `${baseUrl}/api/auth/google`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ credential }),
    },
    { auth: false }
  );
}

export async function getCurrentUser(): Promise<AuthUser> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AuthUser>(`${baseUrl}/api/auth/me`, {
    method: "GET",
    cache: "no-store",
  });
}

export async function deleteAccount(
  payload: DeleteAccountPayload
): Promise<DeleteAccountResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<DeleteAccountResponse>(`${baseUrl}/api/auth/me`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export async function listWorkspaces(): Promise<WorkspaceListResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceListResponse>(`${baseUrl}/api/workspaces`, {
    method: "GET",
    cache: "no-store",
  });
}

export async function ingestSyllabus(params: {
  file: File;
  referenceFile?: File | null;
  questionFocusHint?: string;
  difficultyLevel?: WorkspaceDifficultyLevel;
  title?: string;
  settingsOverride?: WorkspaceBKTSettingsOverride;
  questionTypes?: QuestionType[];
}): Promise<WorkspaceIngestResponse> {
  const baseUrl = getPublicApiUrl();
  const formData = new FormData();
  formData.append("file", params.file);
  if (params.referenceFile) {
    formData.append("reference_file", params.referenceFile);
  }
  if (params.questionFocusHint && params.questionFocusHint.trim()) {
    formData.append("question_focus_hint", params.questionFocusHint.trim());
  }
  if (params.difficultyLevel) {
    formData.append("difficulty_level", params.difficultyLevel);
  }
  if (params.title && params.title.trim()) {
    formData.append("title", params.title.trim());
  }
  if (params.settingsOverride && Object.keys(params.settingsOverride).length > 0) {
    formData.append("settings_json", JSON.stringify(params.settingsOverride));
  }
  if (params.questionTypes && params.questionTypes.length > 0) {
    formData.append("question_types_json", JSON.stringify(params.questionTypes));
  }

  return requestJson<WorkspaceIngestResponse>(`${baseUrl}/api/workspaces/ingest`, {
    method: "POST",
    body: formData,
  });
}

export async function getWorkspaceIngestStatus(
  workspaceId: string
): Promise<WorkspaceIngestStatusResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceIngestStatusResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/ingest-status`,
    {
      method: "GET",
      cache: "no-store",
    }
  );
}

export async function prioritizeNodeStudyPack(
  workspaceId: string,
  nodeId: string
): Promise<NodePrioritizeResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<NodePrioritizeResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/nodes/${encodeURIComponent(nodeId)}/prioritize`,
    {
      method: "POST",
    }
  );
}

export async function retryNodeStudyPack(
  workspaceId: string,
  nodeId: string
): Promise<NodeRetryPackResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<NodeRetryPackResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/nodes/${encodeURIComponent(nodeId)}/retry-pack`,
    {
      method: "POST",
    }
  );
}

export async function generateNodeFormatQuestions(
  workspaceId: string,
  nodeId: string,
  questionType: QuestionType
): Promise<NodeGenerateFormatResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<NodeGenerateFormatResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/nodes/${encodeURIComponent(nodeId)}/generate-format`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question_type: questionType }),
    }
  );
}

export async function generateMoreNodeQuestions(
  workspaceId: string,
  nodeId: string,
  payload: {
    question_type: QuestionType;
    count?: number;
    focus_hint?: string;
  }
): Promise<NodeGenerateMoreResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<NodeGenerateMoreResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/nodes/${encodeURIComponent(nodeId)}/generate-more`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question_type: payload.question_type,
        count: payload.count ?? 3,
        ...(payload.focus_hint && payload.focus_hint.trim()
          ? { focus_hint: payload.focus_hint.trim() }
          : {}),
      }),
    }
  );
}

export async function getWorkspaceGraph(
  workspaceId: string
): Promise<WorkspaceGraphResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceGraphResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/graph`,
    {
      method: "GET",
      cache: "no-store",
    }
  );
}

export async function getWorkspaceMastery(
  workspaceId: string
): Promise<WorkspaceMasteryResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceMasteryResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/mastery`,
    {
      method: "GET",
      cache: "no-store",
    }
  );
}

export async function updateWorkspaceSettings(
  workspaceId: string,
  overrides: WorkspaceSettingsUpdateRequest
): Promise<WorkspaceSettingsUpdateResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceSettingsUpdateResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/settings`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(overrides),
    }
  );
}

export async function deleteWorkspace(
  workspaceId: string
): Promise<WorkspaceDeleteResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceDeleteResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}`,
    {
      method: "DELETE",
    }
  );
}

export async function listReferenceQuestions(
  workspaceId: string
): Promise<ReferenceQuestionListResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<ReferenceQuestionListResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/reference-questions`,
    {
      method: "GET",
      cache: "no-store",
    }
  );
}

export async function solveReferenceQuestion(
  workspaceId: string,
  questionId: string
): Promise<ReferenceQuestionSolveResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<ReferenceQuestionSolveResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/reference-questions/${encodeURIComponent(questionId)}/solve`,
    {
      method: "POST",
    }
  );
}

export async function listPublicWorkspaces(): Promise<PublicWorkspaceListResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<PublicWorkspaceListResponse>(
    `${baseUrl}/api/public/workspaces`,
    {
      method: "GET",
      cache: "no-store",
    },
    { auth: false }
  );
}

export async function getPublicWorkspaceGraph(
  workspaceId: string
): Promise<WorkspaceGraphResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<WorkspaceGraphResponse>(
    `${baseUrl}/api/public/workspaces/${encodeURIComponent(workspaceId)}/graph`,
    {
      method: "GET",
      cache: "no-store",
    },
    { auth: false }
  );
}

export async function getPublicDemoQuestion(
  workspaceId: string,
  payload: DemoQuestionRequest
): Promise<DemoQuestionResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<DemoQuestionResponse>(
    `${baseUrl}/api/public/workspaces/${encodeURIComponent(workspaceId)}/demo-question`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { auth: false }
  );
}

export async function getNextDiagnosticQuestion(
  workspaceId: string,
  payload: DiagnosticNextRequest
): Promise<DiagnosticNextResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<DiagnosticNextResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/diagnostic/next`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export async function submitDiagnosticAnswer(
  workspaceId: string,
  payload: DiagnosticSubmitRequest
): Promise<DiagnosticSubmitResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<DiagnosticSubmitResponse>(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/diagnostic/submit`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export async function getAnswerDraft(
  questionId: string
): Promise<AnswerDraftResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AnswerDraftResponse>(
    `${baseUrl}/api/diagnostic/questions/${encodeURIComponent(questionId)}/draft`,
    {
      method: "GET",
      cache: "no-store",
    }
  );
}

export async function saveAnswerDraft(
  questionId: string,
  draftText: string
): Promise<AnswerDraftResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AnswerDraftResponse>(
    `${baseUrl}/api/diagnostic/questions/${encodeURIComponent(questionId)}/draft`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ draft_text: draftText }),
    }
  );
}

export async function deleteAnswerDraft(
  questionId: string
): Promise<AnswerDraftDeleteResponse> {
  const baseUrl = getPublicApiUrl();
  return requestJson<AnswerDraftDeleteResponse>(
    `${baseUrl}/api/diagnostic/questions/${encodeURIComponent(questionId)}/draft`,
    {
      method: "DELETE",
    }
  );
}
