export type PlanReadiness = "INVALID" | "NEEDS_INPUT" | "BLOCKED" | "READY_FOR_REVIEW";
export type DecisionType = "APPROVED" | "REJECTED";
export type ExecutionStatus =
  | "PENDING"
  | "IN_PROGRESS"
  | "SUCCEEDED"
  | "PARTIAL_FAILURE"
  | "FAILED";

export interface HealthResponse {
  status: string;
  service: string;
}

export interface DatabaseHealthResponse {
  status: "ready" | "unavailable" | "unconfigured" | string;
  configured: boolean;
  reachable: boolean | null;
}

export interface ConnectionStatus {
  configured: boolean;
  authenticated: boolean;
  message: string;
}

export interface ExperimentEngineHealth {
  status: "ok" | string;
  engine: "deterministic" | string;
  write_operations_enabled: boolean;
}

export interface Project {
  id: string;
  name: string;
  uuid?: string | null;
}

export interface Environment {
  id: string;
  name: string;
  project_id?: string | null;
}

export interface EnvironmentInfo extends Environment {
  description?: string | null;
}

export interface FeatureVariantOption {
  id: string;
  key?: string | null;
  value_type: "integer" | "string" | "boolean";
  value: string | number | boolean;
  default_allocation?: string | number | null;
}

export interface FeatureFlag {
  id: string;
  name: string;
  description?: string | null;
  type?: string | null;
  initial_value?: string | number | boolean | null;
  enabled?: boolean | null;
  multivariate_options?: FeatureVariantOption[] | null;
}

export interface FlagsResponse {
  environment_id: string;
  flags: FeatureFlag[];
}

export interface ProvenanceSummary {
  ai_inferred: number;
  user_confirmed: number;
  user_provided: number;
  unknown: number;
}

export interface PlanListSummary {
  name?: string | null;
  hypothesis?: string | null;
  project?: string | null;
  environment?: string | null;
  feature_key?: string | null;
  feature_id?: string | null;
  readiness?: PlanReadiness | string | null;
  validation_summary?: string | null;
}

export interface PlanListItem {
  id: string;
  current_version: number;
  created_at: string;
  updated_at: string;
  summary: PlanListSummary;
  integrity_status: "verified";
}

export interface PlanListResponse {
  items: PlanListItem[];
  page: number;
  page_size: number;
  total: number;
}

export interface PlanReviewSummary {
  name?: string | null;
  hypothesis?: string | null;
  project?: string | null;
  environment?: string | null;
  feature_key?: string | null;
  feature_id?: string | null;
  variants: Array<Record<string, unknown>>;
  primary_metric?: Record<string, unknown> | null;
  secondary_metrics: Array<Record<string, unknown>>;
  readiness?: PlanReadiness | string | null;
  validation_summary?: string | null;
  blocking_reasons: string[];
  missing_information: string[];
  provenance: ProvenanceSummary;
}

export interface PlanReviewResponse {
  id: string;
  current_version: number;
  version: number;
  is_current: boolean;
  created_at: string;
  version_created_at: string;
  updated_at: string;
  content_hash: string;
  hash_format_version: number;
  summary: PlanReviewSummary;
  specification: Record<string, unknown>;
  plan: Record<string, unknown>;
  validation: Record<string, unknown>;
  provenance: Array<Record<string, unknown>>;
  draft?: Record<string, unknown> | null;
  integrity_status: "verified";
}

export interface PlanVersionHistoryItem {
  version: number;
  created_at: string;
  readiness?: string | null;
  content_hash: string;
  hash_format_version: number;
  provenance: ProvenanceSummary;
  integrity_status: "verified";
}

export interface PlanVersionHistoryResponse {
  id: string;
  current_version: number;
  items: PlanVersionHistoryItem[];
  page: number;
  page_size: number;
  total: number;
}

export interface DecisionAuditResponse {
  id: string;
  event_type: string;
  actor_subject: string;
  occurred_at: string;
  content_hash: string;
  audit_hash: string;
  revalidation_outcome: string;
  idempotency_reference: string;
  metadata: Record<string, unknown>;
}

export interface ExperimentPlanDecisionResponse {
  id: string;
  plan_id: string;
  plan_version: number;
  content_hash: string;
  decision_type: DecisionType;
  principal_subject: string;
  decided_at: string;
  rejection_reason?: string | null;
  revalidation: Record<string, unknown>;
  audit: DecisionAuditResponse;
}

export interface DecisionHistoryResponse {
  plan_id: string;
  items: ExperimentPlanDecisionResponse[];
  page: number;
  page_size: number;
  total: number;
}

export interface ExecutionAuditResponse {
  id: string;
  event_type: string;
  from_status?: ExecutionStatus | null;
  to_status: ExecutionStatus;
  actor_subject: string;
  occurred_at: string;
  content_hash: string;
  audit_hash: string;
  idempotency_reference: string;
  metadata: Record<string, unknown>;
}

export interface ExperimentPlanExecutionResponse {
  id: string;
  plan_id: string;
  plan_version: number;
  decision_id: string;
  content_hash: string;
  principal_subject: string;
  status: ExecutionStatus;
  step_results: Array<Record<string, unknown>>;
  failure_code?: string | null;
  failure_message?: string | null;
  created_at: string;
  started_at?: string | null;
  completed_at?: string | null;
  audit_trail: ExecutionAuditResponse[];
}

export interface DraftVariantInput {
  key?: string;
  role?: "control" | "treatment";
  value?: string | number | boolean;
  allocation?: number | string;
}

export interface ExperimentDraftRequest {
  request: string;
  constraints?: string[];
  provided_specification?: {
    name?: string;
    hypothesis?: string;
    project?: string;
    environment?: string;
    feature_key?: string;
    feature_id?: string;
    variants?: DraftVariantInput[];
  };
}

export interface PersistedExperimentPlan {
  id: string;
  version: number;
  content_hash: string;
  hash_format_version: number;
  specification: Record<string, unknown>;
  plan: Record<string, unknown>;
  validation: Record<string, unknown>;
  provenance: Array<Record<string, unknown>>;
  draft?: Record<string, unknown> | null;
  created_at: string;
}

export interface ExperimentDraftResponse {
  specification: Record<string, unknown>;
  provenance: Array<{
    field_path: string;
    source: string;
    explanation: string;
  }>;
  missing_information: string[];
  clarification_questions: string[];
  suggested_values: Array<{
    field_path: string;
    value: unknown;
    requires_confirmation: boolean;
  }>;
  conflicts: Array<{
    field_path: string;
    message: string;
    clarification_question: string;
  }>;
  ambiguities: Array<{
    field_path: string;
    message: string;
  }>;
  planning: {
    validation?: {
      readiness?: PlanReadiness | string;
      summary?: string;
      blocking_reasons?: string[];
      missing_information?: string[];
      warehouse_status?: string;
      [key: string]: unknown;
    };
    [key: string]: unknown;
  };
  generation: {
    provider: string;
    model: string;
    duration_ms: number;
    input_tokens?: number | null;
    output_tokens?: number | null;
  };
  execution_performed: boolean;
}
