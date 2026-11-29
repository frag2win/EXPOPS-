import { ArrowUpRight, CheckCircle2, Database, Flag, ShieldCheck, Sparkles } from "lucide-react";
import { Link } from "react-router-dom";
import { ReadinessBadge } from "@/components/shared/ReadinessBadge";
import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyPanel, ErrorPanel, LoadingPanel, UnavailableBanner } from "@/components/ui/StatePanel";
import { usePlans, useSystemHealth } from "@/hooks/useExperimentOps";
import { formatTimestamp, shortId } from "@/lib/utils";

export function OverviewPage() {
  const plansQuery = usePlans(1, 5);
  const { apiHealth, dbHealth, flagsmithStatus, engineHealth } = useSystemHealth();

  const totalPlans = plansQuery.data ? String(plansQuery.data.total) : "Unavailable";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-zinc-100">
            Experiment Overview
          </h1>
          <p className="mt-1 text-xs text-zinc-400">
            Monitor experiment readiness, approvals and execution activity.
          </p>
        </div>
        <Link
          to="/builder"
          className="inline-flex items-center gap-1.5 rounded-md border border-violet-500/40 bg-violet-600/90 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-500"
        >
          <Sparkles className="h-3.5 w-3.5" />
          New Experiment Draft
        </Link>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardBody className="p-4">
            <p className="text-xs font-medium text-zinc-400">Total Plans</p>
            <p className="mt-2 text-2xl font-semibold tracking-tight text-zinc-100">
              {plansQuery.isLoading ? "…" : totalPlans}
            </p>
            <p className="mt-1 text-[11px] text-zinc-500">
              {plansQuery.isError
                ? "Requires configured DB & principal"
                : "Persisted in PostgreSQL"}
            </p>
          </CardBody>
        </Card>

        <Card>
          <CardBody className="p-4">
            <p className="text-xs font-medium text-zinc-400">Pending Approvals</p>
            <p className="mt-2 text-lg font-medium text-zinc-400">Unavailable</p>
            <p className="mt-1 text-[11px] text-zinc-500">
              No aggregate approval-count endpoint
            </p>
          </CardBody>
        </Card>

        <Card>
          <CardBody className="p-4">
            <p className="text-xs font-medium text-zinc-400">Executions</p>
            <p className="mt-2 text-lg font-medium text-zinc-400">Unavailable</p>
            <p className="mt-1 text-[11px] text-zinc-500">
              No global execution-list endpoint yet
            </p>
          </CardBody>
        </Card>

        <Card>
          <CardBody className="p-4">
            <p className="text-xs font-medium text-zinc-400">Successful Executions</p>
            <p className="mt-2 text-lg font-medium text-zinc-400">Unavailable</p>
            <p className="mt-1 text-[11px] text-zinc-500">
              Inspect per-plan execution responses
            </p>
          </CardBody>
        </Card>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            title="Recent Experiment Plans"
            description="Persisted plan snapshots verified by SHA-256 content hashes."
            action={
              <Link
                to="/plans"
                className="inline-flex items-center gap-1 text-xs font-medium text-violet-300 hover:text-violet-200"
              >
                View all <ArrowUpRight className="h-3.5 w-3.5" />
              </Link>
            }
          />
          <CardBody className="p-0">
            {plansQuery.isLoading ? (
              <LoadingPanel message="Loading persisted experiment plans..." />
            ) : plansQuery.isError ? (
              <div className="p-5">
                <ErrorPanel
                  title="Could not load persisted plans"
                  message={plansQuery.error.message}
                  onRetry={() => plansQuery.refetch()}
                />
              </div>
            ) : !plansQuery.data?.items.length ? (
              <EmptyPanel
                title="No persisted plans yet"
                description="Draft a new experiment specification in the Experiment Builder to create an immutable plan."
              />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-zinc-800/70 text-[11px] uppercase tracking-wider text-zinc-500">
                    <tr>
                      <th className="px-5 py-3 font-medium">Plan</th>
                      <th className="px-3 py-3 font-medium">Version</th>
                      <th className="px-3 py-3 font-medium">Validation</th>
                      <th className="px-3 py-3 font-medium">Approval</th>
                      <th className="px-5 py-3 font-medium">Updated</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800/60">
                    {plansQuery.data.items.map((item) => (
                      <tr key={item.id} className="hover:bg-zinc-900/40">
                        <td className="px-5 py-3">
                          <Link
                            to={`/plans?planId=${item.id}`}
                            className="font-medium text-zinc-100 hover:text-violet-300"
                          >
                            {item.summary.name || "Untitled Plan"}
                          </Link>
                          <div className="font-mono text-[11px] text-zinc-500">
                            {shortId(item.id)}
                          </div>
                        </td>
                        <td className="px-3 py-3 font-mono text-zinc-300">
                          v{item.current_version}
                        </td>
                        <td className="px-3 py-3">
                          <ReadinessBadge status={item.summary.readiness} />
                        </td>
                        <td className="px-3 py-3">
                          <Link
                            to={`/approvals?planId=${item.id}`}
                            className="text-indigo-300 hover:underline"
                          >
                            Review
                          </Link>
                        </td>
                        <td className="px-5 py-3 text-zinc-400">
                          {formatTimestamp(item.updated_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader
            title="System Integration Health"
            description="Live status from backend health endpoints."
          />
          <CardBody className="space-y-3 text-xs">
            <div className="flex items-center justify-between rounded-md border border-zinc-800/80 bg-zinc-900/40 px-3 py-2.5">
              <div className="flex items-center gap-2 text-zinc-300">
                <CheckCircle2 className="h-3.5 w-3.5 text-zinc-400" />
                <span>Backend Reachable</span>
              </div>
              <Badge
                variant={
                  apiHealth.isLoading
                    ? "amber"
                    : apiHealth.data?.status === "ok"
                      ? "emerald"
                      : "rose"
                }
              >
                {apiHealth.isLoading
                  ? "Checking"
                  : apiHealth.data?.status === "ok"
                    ? "Reachable"
                    : "Unreachable"}
              </Badge>
            </div>

            <div className="flex items-center justify-between rounded-md border border-zinc-800/80 bg-zinc-900/40 px-3 py-2.5">
              <div className="flex items-center gap-2 text-zinc-300">
                <Database className="h-3.5 w-3.5 text-zinc-400" />
                <span>Database Available</span>
              </div>
              <Badge
                variant={
                  dbHealth.isLoading
                    ? "amber"
                    : dbHealth.data?.status === "ready"
                      ? "emerald"
                      : "rose"
                }
              >
                {dbHealth.isLoading
                  ? "Checking"
                  : dbHealth.data?.status === "ready"
                    ? "Available"
                    : dbHealth.data?.configured
                      ? "Unavailable"
                      : "Unconfigured"}
              </Badge>
            </div>

            <div className="flex items-center justify-between rounded-md border border-zinc-800/80 bg-zinc-900/40 px-3 py-2.5">
              <div className="flex items-center gap-2 text-zinc-300">
                <Flag className="h-3.5 w-3.5 text-zinc-400" />
                <span>Flagsmith Authenticated</span>
              </div>
              <Badge
                variant={
                  flagsmithStatus.isLoading
                    ? "amber"
                    : flagsmithStatus.data?.authenticated
                      ? "emerald"
                      : "amber"
                }
              >
                {flagsmithStatus.isLoading
                  ? "Checking"
                  : flagsmithStatus.data?.authenticated
                    ? "Authenticated"
                    : flagsmithStatus.data?.configured
                      ? "Auth Failed"
                      : "Unconfigured"}
              </Badge>
            </div>

            <div className="flex items-center justify-between rounded-md border border-zinc-800/80 bg-zinc-900/40 px-3 py-2.5">
              <div className="flex items-center gap-2 text-zinc-300">
                <ShieldCheck className="h-3.5 w-3.5 text-zinc-400" />
                <span>Gemini Configured</span>
              </div>
              <Badge variant="neutral">UNKNOWN</Badge>
            </div>

            <p className="text-[11px] leading-relaxed text-zinc-500">
              Validation Engine: <span className="font-mono text-zinc-300">{engineHealth.data?.engine ?? "UNKNOWN"}</span> · Gemini status is UNKNOWN because no unauthenticated health probe is exposed.
            </p>
          </CardBody>
        </Card>
      </div>

      <Card>
        <CardHeader
          title="Recent Executions"
          description="Controlled execution records returned by POST .../execute."
        />
        <CardBody>
          <UnavailableBanner
            title="Global execution list endpoint is not yet exposed"
            description="The backend executes approved plans via POST /api/v1/experiments/plans/{plan_id}/versions/{version}/execute and persists immutable execution and audit records in PostgreSQL, but a global GET /executions listing endpoint is not implemented yet. Trigger and inspect individual executions on the Executions page."
          />
        </CardBody>
      </Card>
    </div>
  );
}
