import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ReadinessBadge } from "@/components/shared/ReadinessBadge";
import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/ui/StatePanel";
import { usePlanDetail, usePlanVersionDetail, usePlans, usePlanVersions } from "@/hooks/useExperimentOps";
import { formatTimestamp, shortId } from "@/lib/utils";

export function PlansPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [page] = useState(1);
  const [selectedVersion, setSelectedVersion] = useState<{ planId: string; version: number } | null>(
    null,
  );
  const plansQuery = usePlans(page, 20);
  const selectedId = searchParams.get("planId") ?? plansQuery.data?.items[0]?.id ?? null;

  const activeVersionNumber =
    selectedVersion && selectedVersion.planId === selectedId ? selectedVersion.version : null;

  const detailQuery = usePlanDetail(selectedId);
  const versionDetailQuery = usePlanVersionDetail(selectedId, activeVersionNumber);
  const versionsQuery = usePlanVersions(selectedId, 1);

  const activeDetailQuery = activeVersionNumber !== null ? versionDetailQuery : detailQuery;
  const activePlan = activeDetailQuery.data;
  const warehouseStatus =
    typeof activePlan?.validation?.warehouse_status === "string"
      ? activePlan.validation.warehouse_status
      : "UNKNOWN";

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">
          Experiment Plans
        </h1>
        <p className="mt-1 text-xs text-zinc-400">
          Immutable versioned experiment plans with canonical SHA-256 integrity verification.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader title="Persisted Plans" description="GET /api/v1/experiments/plans" />
          <CardBody className="space-y-2">
            {plansQuery.isLoading ? (
              <LoadingPanel message="Loading plans..." />
            ) : plansQuery.isError ? (
              <ErrorPanel message={plansQuery.error.message} onRetry={() => plansQuery.refetch()} />
            ) : !plansQuery.data?.items.length ? (
              <EmptyPanel title="No saved plans" description="Create a plan in Experiment Builder." />
            ) : (
              plansQuery.data.items.map((item) => {
                const active = item.id === selectedId;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => setSearchParams({ planId: item.id })}
                    className={`w-full rounded-md border p-3 text-left text-xs transition-colors ${
                      active
                        ? "border-violet-500/40 bg-violet-500/10"
                        : "border-zinc-800/80 bg-zinc-900/40 hover:bg-zinc-900"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-medium text-zinc-100">
                        {item.summary.name || "Untitled Plan"}
                      </span>
                      <span className="font-mono text-[11px] text-zinc-400">
                        v{item.current_version}
                      </span>
                    </div>
                    <div className="mt-2 flex items-center justify-between gap-2">
                      <ReadinessBadge status={item.summary.readiness} />
                      <span className="font-mono text-[10px] text-zinc-500">
                        {shortId(item.id)}
                      </span>
                    </div>
                  </button>
                );
              })
            )}
          </CardBody>
        </Card>

        <Card className="lg:col-span-2">
          <CardHeader
            title={activePlan?.summary.name || "Plan Review"}
            description={
              activePlan
                ? `Plan ${activePlan.id} · Version ${activePlan.version} · Hash ${shortId(activePlan.content_hash, 12)}`
                : "Select a plan to inspect validation evidence and version history."
            }
            action={
              activePlan && (
                <Link
                  to={`/approvals?planId=${activePlan.id}`}
                  className="rounded-md border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-1 text-xs font-medium text-indigo-300 hover:bg-indigo-500/20"
                >
                  Open in Approvals
                </Link>
              )
            }
          />
          <CardBody className="space-y-5 text-xs">
            {!selectedId ? (
              <EmptyPanel title="No plan selected" description="Select a persisted plan from the list." />
            ) : activeDetailQuery.isLoading ? (
              <LoadingPanel message="Verifying plan integrity..." />
            ) : activeDetailQuery.isError ? (
              <ErrorPanel
                message={activeDetailQuery.error.message}
                onRetry={() => activeDetailQuery.refetch()}
              />
            ) : activePlan ? (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <ReadinessBadge status={activePlan.summary.readiness} />
                  <Badge variant="violet">Integrity: {activePlan.integrity_status}</Badge>
                  <Badge variant="amber">Warehouse: {warehouseStatus}</Badge>
                  <Badge variant="neutral">
                    AI inferred: {activePlan.summary.provenance.ai_inferred}
                  </Badge>
                  <Badge variant="neutral">
                    Unknown: {activePlan.summary.provenance.unknown}
                  </Badge>
                </div>

                {activePlan.summary.blocking_reasons.length > 0 && (
                  <div className="rounded-md border border-rose-500/25 bg-rose-500/5 p-3">
                    <p className="font-medium text-rose-200">Blocking Reasons</p>
                    <ul className="mt-1.5 list-disc space-y-1 pl-4 text-rose-300/90">
                      {activePlan.summary.blocking_reasons.map((reason) => (
                        <li key={reason}>{reason}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {activePlan.summary.missing_information.length > 0 && (
                  <div className="rounded-md border border-amber-500/25 bg-amber-500/5 p-3">
                    <p className="font-medium text-amber-200">Missing Information</p>
                    <div className="mt-1.5 flex flex-wrap gap-1.5">
                      {activePlan.summary.missing_information.map((field) => (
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

                <div className="space-y-2">
                  <h3 className="font-medium text-zinc-200">Exact Plan Snapshot (v{activePlan.version})</h3>
                  <div className="grid gap-2 rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3 sm:grid-cols-2">
                    <div>
                      <span className="text-zinc-500">Project:</span>{" "}
                      <span className="font-mono text-zinc-200">{activePlan.summary.project || "Unspecified"}</span>
                    </div>
                    <div>
                      <span className="text-zinc-500">Environment:</span>{" "}
                      <span className="font-mono text-zinc-200">{activePlan.summary.environment || "Unspecified"}</span>
                    </div>
                    <div>
                      <span className="text-zinc-500">Feature Key:</span>{" "}
                      <span className="font-mono text-zinc-200">{activePlan.summary.feature_key || "Unspecified"}</span>
                    </div>
                    <div>
                      <span className="text-zinc-500">Hypothesis:</span>{" "}
                      <span className="text-zinc-200">{activePlan.summary.hypothesis || "Unspecified"}</span>
                    </div>
                  </div>
                  <details className="rounded-md border border-zinc-800/80 bg-zinc-950/60 p-3">
                    <summary className="cursor-pointer font-medium text-zinc-300 hover:text-zinc-100">
                      Canonical Snapshot JSON (specification, plan, validation, provenance)
                    </summary>
                    <pre className="mt-2 max-h-80 overflow-auto rounded bg-zinc-950 p-2 font-mono text-[11px] text-zinc-300">
                      {JSON.stringify(
                        {
                          version: activePlan.version,
                          content_hash: activePlan.content_hash,
                          specification: activePlan.specification,
                          plan: activePlan.plan,
                          validation: activePlan.validation,
                          provenance: activePlan.provenance,
                        },
                        null,
                        2,
                      )}
                    </pre>
                  </details>
                </div>

                <div>
                  <h3 className="font-medium text-zinc-200">Version History</h3>
                  {versionsQuery.isLoading ? (
                    <LoadingPanel message="Loading versions..." />
                  ) : (
                    <div className="mt-2 divide-y divide-zinc-800/70 rounded-md border border-zinc-800/80">
                      {versionsQuery.data?.items.map((ver) => {
                        const isSelected = ver.version === activePlan.version;
                        return (
                          <button
                            key={ver.version}
                            type="button"
                            onClick={() =>
                              setSelectedVersion({ planId: activePlan.id, version: ver.version })
                            }
                            className={`flex w-full items-center justify-between px-3 py-2 text-left transition-colors ${
                              isSelected ? "bg-violet-500/10" : "hover:bg-zinc-900/60"
                            }`}
                          >
                            <div className="flex items-center gap-2.5">
                              <span className="font-mono font-medium text-zinc-200">
                                v{ver.version}
                              </span>
                              <ReadinessBadge status={ver.readiness} />
                            </div>
                            <div className="flex items-center gap-3 text-[11px] text-zinc-400">
                              <span className="font-mono">{shortId(ver.content_hash, 12)}</span>
                              <span>{formatTimestamp(ver.created_at)}</span>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              </>
            ) : null}
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
