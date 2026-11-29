import type {
  ConnectionStatus,
  DatabaseHealthResponse,
  DecisionHistoryResponse,
  Environment,
  EnvironmentInfo,
  ExperimentDraftRequest,
  ExperimentDraftResponse,
  ExperimentEngineHealth,
  ExperimentPlanDecisionResponse,
  ExperimentPlanExecutionResponse,
  FeatureFlag,
  FlagsResponse,
  HealthResponse,
  PersistedExperimentPlan,
  PlanListResponse,
  PlanReviewResponse,
  PlanVersionHistoryResponse,
  Project,
} from "@/types/api";

export const API_BASE_URL = (
  import.meta.env.VITE_API_BASE_URL ??
  (import.meta.env.DEV ? "" : "http://127.0.0.1:8000")
).replace(/\/+$/, "");

export class ApiClientError extends Error {
  status: number;
  code: string;
  details?: unknown;

  constructor(message: string, status: number, code = "API_ERROR", details?: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiClientError(
      `Unable to reach ExperimentOps backend at ${API_BASE_URL}.`,
      0,
      "BACKEND_UNREACHABLE",
    );
  }

  let body: unknown = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    body = await response.json().catch(() => null);
  }

  if (!response.ok) {
    const record = (body && typeof body === "object" ? body : {}) as Record<string, unknown>;
    const detail = record.detail;
    const errorObj = record.error;

    if (errorObj && typeof errorObj === "object") {
      const e = errorObj as Record<string, unknown>;
      throw new ApiClientError(
        typeof e.message === "string" ? e.message : `Request failed (${response.status})`,
        response.status,
        typeof e.code === "string" ? e.code : "API_ERROR",
        e,
      );
    }
    if (detail && typeof detail === "object") {
      const d = detail as Record<string, unknown>;
      throw new ApiClientError(
        typeof d.message === "string" ? d.message : `Request failed (${response.status})`,
        response.status,
        typeof d.code === "string" ? d.code : "API_ERROR",
        d,
      );
    }
    throw new ApiClientError(
      typeof detail === "string" ? detail : `Request failed (${response.status})`,
      response.status,
      "API_ERROR",
    );
  }

  return body as T;
}

export const api = {
  getHealth: () => request<HealthResponse>("/health"),
  getDatabaseHealth: () => request<DatabaseHealthResponse>("/health/database"),
  getFlagsmithStatus: () => request<ConnectionStatus>("/api/v1/connections/flagsmith/status"),
  getExperimentsHealth: () => request<ExperimentEngineHealth>("/api/v1/experiments/health"),

  listProjects: () => request<Project[]>("/api/v1/flagsmith/projects"),
  listEnvironments: (projectId: string) =>
    request<Environment[]>(`/api/v1/flagsmith/projects/${encodeURIComponent(projectId)}/environments`),
  getEnvironment: (environmentId: string) =>
    request<EnvironmentInfo>(`/api/v1/flagsmith/environments/${encodeURIComponent(environmentId)}`),
  listFlags: (environmentId: string) =>
    request<FlagsResponse>(`/api/v1/flagsmith/environments/${encodeURIComponent(environmentId)}/flags`),
  getFlagDetail: (projectId: string, featureId: string) =>
    request<FeatureFlag>(
      `/api/v1/flagsmith/projects/${encodeURIComponent(projectId)}/flags/${encodeURIComponent(featureId)}`,
    ),

  listPlans: (page = 1, pageSize = 20) =>
    request<PlanListResponse>(`/api/v1/experiments/plans?page=${page}&page_size=${pageSize}`),
  getPlan: (planId: string) =>
    request<PlanReviewResponse>(`/api/v1/experiments/plans/${encodeURIComponent(planId)}`),
  listPlanVersions: (planId: string, page = 1, pageSize = 20) =>
    request<PlanVersionHistoryResponse>(
      `/api/v1/experiments/plans/${encodeURIComponent(planId)}/versions?page=${page}&page_size=${pageSize}`,
    ),
  getPlanVersion: (planId: string, versionNumber: number) =>
    request<PlanReviewResponse>(
      `/api/v1/experiments/plans/${encodeURIComponent(planId)}/versions/${versionNumber}`,
    ),

  draftPreview: (payload: ExperimentDraftRequest) =>
    request<ExperimentDraftResponse>("/api/v1/experiments/draft", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  draftAndPersistPlan: (payload: ExperimentDraftRequest) =>
    request<PersistedExperimentPlan>("/api/v1/experiments/drafts", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listPlanDecisions: (planId: string, page = 1, pageSize = 20) =>
    request<DecisionHistoryResponse>(
      `/api/v1/experiments/plans/${encodeURIComponent(planId)}/decisions?page=${page}&page_size=${pageSize}`,
    ),

  approvePlanVersion: (planId: string, versionNumber: number, idempotencyKey: string) =>
    request<ExperimentPlanDecisionResponse>(
      `/api/v1/experiments/plans/${encodeURIComponent(planId)}/versions/${versionNumber}/approve`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({}),
      },
    ),

  rejectPlanVersion: (
    planId: string,
    versionNumber: number,
    reason: string,
    idempotencyKey: string,
  ) =>
    request<ExperimentPlanDecisionResponse>(
      `/api/v1/experiments/plans/${encodeURIComponent(planId)}/versions/${versionNumber}/reject`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({ reason }),
      },
    ),

  executePlanVersion: (
    planId: string,
    versionNumber: number,
    decisionId: string,
    contentHash: string,
    idempotencyKey: string,
  ) =>
    request<ExperimentPlanExecutionResponse>(
      `/api/v1/experiments/plans/${encodeURIComponent(planId)}/versions/${versionNumber}/execute`,
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify({ decision_id: decisionId, content_hash: contentHash }),
      },
    ),
};
