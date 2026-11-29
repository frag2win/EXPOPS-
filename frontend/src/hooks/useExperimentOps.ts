import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/services/api";
import type { ExperimentDraftRequest } from "@/types/api";

export function useSystemHealth() {
  const apiHealth = useQuery({
    queryKey: ["health", "api"],
    queryFn: api.getHealth,
    retry: 1,
    staleTime: 15_000,
  });

  const dbHealth = useQuery({
    queryKey: ["health", "database"],
    queryFn: api.getDatabaseHealth,
    retry: 1,
    staleTime: 15_000,
  });

  const flagsmithStatus = useQuery({
    queryKey: ["health", "flagsmith"],
    queryFn: api.getFlagsmithStatus,
    retry: 1,
    staleTime: 30_000,
  });

  const engineHealth = useQuery({
    queryKey: ["health", "engine"],
    queryFn: api.getExperimentsHealth,
    retry: 1,
    staleTime: 30_000,
  });

  return { apiHealth, dbHealth, flagsmithStatus, engineHealth };
}

export function useProjects() {
  return useQuery({
    queryKey: ["flagsmith", "projects"],
    queryFn: api.listProjects,
    retry: 1,
    staleTime: 30_000,
  });
}

export function useEnvironments(projectId: string | null) {
  return useQuery({
    queryKey: ["flagsmith", "environments", projectId],
    queryFn: () => api.listEnvironments(projectId!),
    enabled: Boolean(projectId),
    retry: 1,
    staleTime: 30_000,
  });
}

export function useFlags(environmentId: string | null) {
  return useQuery({
    queryKey: ["flagsmith", "flags", environmentId],
    queryFn: () => api.listFlags(environmentId!),
    enabled: Boolean(environmentId),
    retry: 1,
    staleTime: 30_000,
  });
}

export function usePlans(page = 1, pageSize = 20) {
  return useQuery({
    queryKey: ["plans", page, pageSize],
    queryFn: () => api.listPlans(page, pageSize),
    retry: 1,
  });
}

export function usePlanDetail(planId: string | null) {
  return useQuery({
    queryKey: ["plan", planId],
    queryFn: () => api.getPlan(planId!),
    enabled: Boolean(planId),
    retry: 1,
  });
}

export function usePlanVersions(planId: string | null, page = 1) {
  return useQuery({
    queryKey: ["plan-versions", planId, page],
    queryFn: () => api.listPlanVersions(planId!, page, 20),
    enabled: Boolean(planId),
    retry: 1,
  });
}

export function usePlanVersionDetail(planId: string | null, versionNumber: number | null) {
  return useQuery({
    queryKey: ["plan-version", planId, versionNumber],
    queryFn: () => api.getPlanVersion(planId!, versionNumber!),
    enabled: Boolean(planId) && versionNumber !== null && versionNumber >= 1,
    retry: 1,
  });
}

export function usePlanDecisions(planId: string | null, page = 1) {
  return useQuery({
    queryKey: ["plan-decisions", planId, page],
    queryFn: () => api.listPlanDecisions(planId!, page, 20),
    enabled: Boolean(planId),
    retry: 1,
  });
}

export function useDraftPreviewMutation() {
  return useMutation({
    mutationFn: (payload: ExperimentDraftRequest) => api.draftPreview(payload),
  });
}

export function useDraftPlanMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: ExperimentDraftRequest) => api.draftAndPersistPlan(payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["plans"] });
    },
  });
}

export function useApprovePlanMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: { planId: string; versionNumber: number; idempotencyKey: string }) =>
      api.approvePlanVersion(input.planId, input.versionNumber, input.idempotencyKey),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: ["plan", vars.planId] });
      queryClient.invalidateQueries({ queryKey: ["plan-decisions", vars.planId] });
      queryClient.invalidateQueries({ queryKey: ["plans"] });
    },
  });
}

export function useRejectPlanMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: {
      planId: string;
      versionNumber: number;
      reason: string;
      idempotencyKey: string;
    }) =>
      api.rejectPlanVersion(
        input.planId,
        input.versionNumber,
        input.reason,
        input.idempotencyKey,
      ),
    onSuccess: (_data, vars) => {
      queryClient.invalidateQueries({ queryKey: ["plan", vars.planId] });
      queryClient.invalidateQueries({ queryKey: ["plan-decisions", vars.planId] });
      queryClient.invalidateQueries({ queryKey: ["plans"] });
    },
  });
}
