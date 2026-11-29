import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { DecisionBadge, ReadinessBadge } from "@/components/shared/ReadinessBadge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/ui/StatePanel";
import {
  useApprovePlanMutation,
  usePlanDecisions,
  usePlanDetail,
  usePlans,
  useRejectPlanMutation,
} from "@/hooks/useExperimentOps";
import { formatTimestamp, shortId } from "@/lib/utils";

export function ApprovalsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [rejectionReason, setRejectionReason] = useState("");
  const plansQuery = usePlans(1, 20);
  const selectedId = searchParams.get("planId") ?? plansQuery.data?.items[0]?.id ?? null;

  const detailQuery = usePlanDetail(selectedId);
  const decisionsQuery = usePlanDecisions(selectedId, 1);
  const approveMutation = useApprovePlanMutation();
  const rejectMutation = useRejectPlanMutation();

  const plan = detailQuery.data;
  const currentVersionDecision = decisionsQuery.data?.items.find(
    (d) => plan && d.plan_version === plan.version,
  );
  const isReady = plan?.summary.readiness === "READY_FOR_REVIEW";

  const handleApprove = () => {
    if (!plan) return;
    approveMutation.mutate({
      planId: plan.id,
      versionNumber: plan.version,
      idempotencyKey: `ui-approve-${plan.id}-v${plan.version}-${crypto.randomUUID()}`,
    });
  };

  const handleReject = () => {
    if (!plan || !rejectionReason.trim()) return;
    rejectMutation.mutate({
      planId: plan.id,
      versionNumber: plan.version,
      reason: rejectionReason.trim(),
      idempotencyKey: `ui-reject-${plan.id}-v${plan.version}-${crypto.randomUUID()}`,
    });
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">Approvals</h1>
        <p className="mt-1 text-xs text-zinc-400">
          Human authorization gate. Approval runs live Flagsmith revalidation and never triggers execution automatically.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader title="Select Plan" description="Choose a plan to review decision eligibility." />
          <CardBody className="space-y-2">
            {plansQuery.isLoading ? (
              <LoadingPanel message="Loading plans..." />
            ) : plansQuery.isError ? (
              <ErrorPanel message={plansQuery.error.message} onRetry={() => plansQuery.refetch()} />
            ) : !plansQuery.data?.items.length ? (
              <EmptyPanel title="No plans" description="No plans are available for approval." />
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
            title={plan ? `${plan.summary.name || "Plan"} (v${plan.version})` : "Decision Review"}
            description="Exact plan version, validation evidence, and terminal decision controls."
          />
          <CardBody className="space-y-4 text-xs">
            {!selectedId ? (
              <EmptyPanel title="No plan selected" description="Select a plan to review." />
            ) : detailQuery.isLoading ? (
              <LoadingPanel message="Loading plan details..." />
            ) : detailQuery.isError ? (
              <ErrorPanel message={detailQuery.error.message} />
            ) : plan ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <ReadinessBadge status={plan.summary.readiness} />
                  <DecisionBadge status={currentVersionDecision?.decision_type} />
                  <span className="font-mono text-[11px] text-zinc-500">
                    hash {shortId(plan.content_hash, 12)}
                  </span>
                </div>

                {!isReady && !currentVersionDecision && (
                  <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3 text-amber-200">
                    Approval is blocked: current readiness is{" "}
                    <span className="font-mono">{plan.summary.readiness}</span>. Warehouse
                    readiness remains UNKNOWN without a verified warehouse integration.
                  </div>
                )}

                {plan.summary.blocking_reasons.length > 0 && (
                  <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
                    <p className="font-medium text-rose-200">Blocking Reasons</p>
                    <ul className="mt-1.5 list-disc space-y-1 pl-4 text-rose-300/90">
                      {plan.summary.blocking_reasons.map((reason) => (
                        <li key={reason}>{reason}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {plan.summary.missing_information.length > 0 && (
                  <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
                    <p className="font-medium text-amber-200">Missing Information</p>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {plan.summary.missing_information.map((field) => (
                        <span
                          key={field}
                          className="rounded border border-amber-500/20 bg-amber-500/10 px-2 py-0.5 font-mono text-[11px] text-amber-200"
                        >
                          {field}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                {currentVersionDecision ? (
                  <div className="rounded-md border border-zinc-800 bg-zinc-900/50 p-3">
                    <p className="font-medium text-zinc-200">
                      Recorded Terminal Decision: {currentVersionDecision.decision_type}
                    </p>
                    <p className="mt-1 text-zinc-400">
                      Decision ID: <span className="font-mono">{currentVersionDecision.id}</span> ·{" "}
                      {formatTimestamp(currentVersionDecision.decided_at)}
                    </p>
                    {currentVersionDecision.rejection_reason && (
                      <p className="mt-1 text-rose-300">
                        Reason: {currentVersionDecision.rejection_reason}
                      </p>
                    )}
                  </div>
                ) : (
                  <div className="space-y-3 rounded-md border border-zinc-800/80 bg-zinc-950/60 p-4">
                    <div className="flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={handleApprove}
                        disabled={!isReady || approveMutation.isPending}
                        className="rounded-md border border-emerald-500/40 bg-emerald-600/90 px-3 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-40"
                      >
                        {approveMutation.isPending ? "Revalidating & Approving..." : "Approve Version"}
                      </button>
                    </div>

                    <div className="border-t border-zinc-800/80 pt-3">
                      <label className="block font-medium text-zinc-300">
                        Rejection Reason
                      </label>
                      <div className="mt-1.5 flex gap-2">
                        <input
                          type="text"
                          value={rejectionReason}
                          onChange={(e) => setRejectionReason(e.target.value)}
                          placeholder="Required reason for rejecting this version..."
                          className="h-9 flex-1 rounded-md border border-zinc-800 bg-zinc-900 px-3 text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-rose-500 focus:outline-none"
                        />
                        <button
                          type="button"
                          onClick={handleReject}
                          disabled={!rejectionReason.trim() || rejectMutation.isPending}
                          className="rounded-md border border-rose-500/40 bg-rose-600/80 px-3 py-1.5 text-xs font-medium text-white hover:bg-rose-500 disabled:opacity-40"
                        >
                          {rejectMutation.isPending ? "Rejecting..." : "Reject Version"}
                        </button>
                      </div>
                    </div>
                  </div>
                )}

                {approveMutation.isError && (
                  <ErrorPanel title="Approval rejected" message={approveMutation.error.message} />
                )}
                {rejectMutation.isError && (
                  <ErrorPanel title="Rejection failed" message={rejectMutation.error.message} />
                )}
              </>
            ) : null}
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
