import { useSearchParams } from "react-router-dom";
import { DecisionBadge } from "@/components/shared/ReadinessBadge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyPanel, ErrorPanel, LoadingPanel, UnavailableBanner } from "@/components/ui/StatePanel";
import { usePlanDecisions, usePlans } from "@/hooks/useExperimentOps";
import { formatTimestamp, shortId } from "@/lib/utils";

export function AuditLogsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const plansQuery = usePlans(1, 20);
  const selectedId = searchParams.get("planId") ?? plansQuery.data?.items[0]?.id ?? null;
  const decisionsQuery = usePlanDecisions(selectedId, 1);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">Audit Logs</h1>
        <p className="mt-1 text-xs text-zinc-400">
          Append-only decision audit records verified by canonical SHA-256 integrity hashes.
        </p>
      </div>

      <UnavailableBanner
        title="Decision audit vs. execution audit scope"
        description="This view displays persisted human decision audit records (GET /api/v1/experiments/plans/{plan_id}/decisions). Execution audit records are returned inline with POST .../execute responses and do not yet have a separate listing endpoint."
      />

      <div className="grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader title="Filter by Plan" description="Audit records are queried per plan." />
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
                  <span className="font-mono text-[10px] text-zinc-500">{shortId(item.id)}</span>
                </button>
              ))
            )}
          </CardBody>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader
            title="Decision Audit Trail"
            description="GET /api/v1/experiments/plans/{plan_id}/decisions"
          />
          <CardBody>
            {!selectedId ? (
              <EmptyPanel title="Select a plan" description="Choose a plan to view its decision audit history." />
            ) : decisionsQuery.isLoading ? (
              <LoadingPanel message="Verifying audit hashes..." />
            ) : decisionsQuery.isError ? (
              <ErrorPanel message={decisionsQuery.error.message} />
            ) : !decisionsQuery.data?.items.length ? (
              <EmptyPanel
                title="No decision audit events yet"
                description="This plan has not been approved or rejected yet."
              />
            ) : (
              <div className="space-y-3">
                {decisionsQuery.data.items.map((decision) => (
                  <div
                    key={decision.id}
                    className="rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3.5 text-xs"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <DecisionBadge status={decision.decision_type} />
                        <span className="font-mono text-zinc-300">v{decision.plan_version}</span>
                        <span className="text-zinc-400">{decision.audit.event_type}</span>
                      </div>
                      <span className="text-[11px] text-zinc-500">
                        {formatTimestamp(decision.audit.occurred_at)}
                      </span>
                    </div>
                    <div className="mt-2 grid gap-1 font-mono text-[11px] text-zinc-400">
                      <span>Actor: {decision.audit.actor_subject}</span>
                      <span>Audit Hash: {shortId(decision.audit.audit_hash, 16)}…</span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
