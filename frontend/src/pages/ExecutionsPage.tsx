import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyPanel, ErrorPanel, LoadingPanel, UnavailableBanner } from "@/components/ui/StatePanel";
import { usePlanDecisions, usePlanDetail, usePlans } from "@/hooks/useExperimentOps";
import { formatTimestamp } from "@/lib/utils";
import { api } from "@/services/api";
import type { ExperimentPlanExecutionResponse } from "@/types/api";

export function ExecutionsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [lastExecution, setLastExecution] = useState<ExperimentPlanExecutionResponse | null>(null);
  const plansQuery = usePlans(1, 20);
  const selectedId = searchParams.get("planId") ?? plansQuery.data?.items[0]?.id ?? null;

  const detailQuery = usePlanDetail(selectedId);
  const decisionsQuery = usePlanDecisions(selectedId, 1);

  const plan = detailQuery.data;
  const approvedDecision = decisionsQuery.data?.items.find(
    (d) => plan && d.plan_version === plan.version && d.decision_type === "APPROVED",
  );

  const executeMutation = useMutation({
    mutationFn: () => {
      if (!plan || !approvedDecision) {
        throw new Error("An APPROVED decision for the current plan version is required.");
      }
      return api.executePlanVersion(
        plan.id,
        plan.version,
        approvedDecision.id,
        plan.content_hash,
        `ui-exec-${plan.id}-v${plan.version}-${crypto.randomUUID()}`,
      );
    },
    onSuccess: (data) => setLastExecution(data),
  });

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">Executions</h1>
        <p className="mt-1 text-xs text-zinc-400">
          Controlled multivariate-option execution bound to an exact approved plan version and content hash.
        </p>
      </div>

      <UnavailableBanner
        title="Global execution history listing is not yet exposed by the backend"
        description="The backend persists execution and audit records in PostgreSQL on POST /api/v1/experiments/plans/{plan_id}/versions/{version}/execute, but does not yet expose a GET /executions list endpoint. Executing an approved plan below displays its live response."
      />

      <div className="grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader title="Persisted Plans" description="Select a plan to check execution eligibility." />
          <CardBody className="space-y-2">
            {plansQuery.isLoading ? (
              <LoadingPanel message="Loading plans..." />
            ) : plansQuery.isError ? (
              <ErrorPanel message={plansQuery.error.message} onRetry={() => plansQuery.refetch()} />
            ) : !plansQuery.data?.items.length ? (
              <EmptyPanel title="No plans" description="No persisted plans found." />
            ) : (
              plansQuery.data.items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setSearchParams({ planId: item.id })}
                  className={`flex w-full items-center justify-between rounded-md border px-3 py-2.5 text-left text-xs ${
                    item.id === selectedId
                      ? "border-violet-500/40 bg-violet-500/10 text-zinc-100"
                      : "border-zinc-800/80 bg-zinc-900/40 text-zinc-300 hover:bg-zinc-900"
                  }`}
                >
                  <span className="truncate font-medium">
                    {item.summary.name || "Untitled Plan"}
                  </span>
                  <span className="font-mono text-[11px] text-zinc-400">
                    v{item.current_version}
                  </span>
                </button>
              ))
            )}
          </CardBody>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader
            title="Controlled Execution"
            description="Executes allowlisted Flagsmith multivariate option updates with read-after-write GET verification."
          />
          <CardBody className="space-y-4 text-xs">
            {!selectedId || !plan ? (
              <EmptyPanel title="No plan selected" description="Select a plan on the left." />
            ) : (
              <>
                <div className="rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-zinc-200">
                      {plan.summary.name || "Plan"} (v{plan.version})
                    </span>
                    <Badge variant={approvedDecision ? "emerald" : "amber"}>
                      {approvedDecision ? "APPROVED" : "NOT APPROVED"}
                    </Badge>
                  </div>
                  <p className="mt-1 text-[11px] text-zinc-400">
                    Note: Full live execution requires warehouse readiness and an approved decision. M5.3 applies only allowlisted multivariate options and does not launch full Flagsmith experiments.
                  </p>
                </div>

                <button
                  type="button"
                  onClick={() => executeMutation.mutate()}
                  disabled={!approvedDecision || executeMutation.isPending}
                  className="rounded-md border border-violet-500/40 bg-violet-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-500 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  {executeMutation.isPending
                    ? "Executing..."
                    : "Execute Approved Multivariate Options"}
                </button>

                {executeMutation.isError && (
                  <ErrorPanel title="Execution rejected" message={executeMutation.error.message} />
                )}

                {lastExecution && (
                  <div className="space-y-2 rounded-md border border-zinc-800 bg-zinc-950 p-3">
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-zinc-300">{lastExecution.id}</span>
                      <Badge
                        variant={
                          lastExecution.status === "SUCCEEDED"
                            ? "emerald"
                            : lastExecution.status === "PARTIAL_FAILURE" ||
                                lastExecution.status === "FAILED"
                              ? "rose"
                              : "amber"
                        }
                      >
                        {lastExecution.status}
                      </Badge>
                    </div>
                    <p className="text-[11px] text-zinc-500">
                      Created {formatTimestamp(lastExecution.created_at)}
                    </p>
                  </div>
                )}
              </>
            )}
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
