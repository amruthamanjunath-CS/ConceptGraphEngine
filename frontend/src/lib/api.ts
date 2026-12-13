import { getPublicApiUrl } from "./env";

export interface WorkspaceBKTSettings {
  p_init: number;
  p_transit: number;
  p_slip: number;
  p_guess: number;
  mastery_threshold: number;
}

export type WorkspaceBKTSettingsOverride = Partial<WorkspaceBKTSettings>;

export interface RemovedEdgeInfo {
  source_key: string;
  target_key: string;
  weight: number;
  reason: string;
}

export interface WorkspaceIngestResponse {
  workspace_id: string;
  title: string;
  source_filename: string;
  node_count: number;
  edge_count: number;
  dropped_edges: RemovedEdgeInfo[];
  settings: WorkspaceBKTSettings;
  created_at: string;
}

export interface ConceptNode {
  id: string;
  concept_key: string;
  name: string;
  description: string;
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
  settings: WorkspaceBKTSettings;
  nodes: ConceptNode[];
  edges: PrerequisiteEdge[];
  topological_order: string[];
  created_at: string;
  updated_at: string;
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
  } catch {
    // Fall back to status text when response is not JSON.
  }
  return response.statusText || `HTTP ${response.status}`;
}

export async function ingestSyllabus(params: {
  file: File;
  title?: string;
  settingsOverride?: WorkspaceBKTSettingsOverride;
}): Promise<WorkspaceIngestResponse> {
  const baseUrl = getPublicApiUrl();
  const formData = new FormData();
  formData.append("file", params.file);
  if (params.title && params.title.trim()) {
    formData.append("title", params.title.trim());
  }
  if (params.settingsOverride) {
    formData.append("settings_json", JSON.stringify(params.settingsOverride));
  }

  const response = await fetch(`${baseUrl}/api/workspaces/ingest`, {
    method: "POST",
    body: formData,
  });

  if (!response.ok) {
    throw new ApiError(response.status, await parseErrorDetail(response));
  }

  return (await response.json()) as WorkspaceIngestResponse;
}

export async function getWorkspaceGraph(
  workspaceId: string
): Promise<WorkspaceGraphResponse> {
  const baseUrl = getPublicApiUrl();
  const response = await fetch(
    `${baseUrl}/api/workspaces/${encodeURIComponent(workspaceId)}/graph`,
    {
      method: "GET",
      cache: "no-store",
    }
  );

  if (!response.ok) {
    throw new ApiError(response.status, await parseErrorDetail(response));
  }

  return (await response.json()) as WorkspaceGraphResponse;
}
