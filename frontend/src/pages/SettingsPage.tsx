import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { useSystemHealth } from "@/hooks/useExperimentOps";
import { API_BASE_URL } from "@/services/api";

export function SettingsPage() {
  const { apiHealth, dbHealth, flagsmithStatus, engineHealth } = useSystemHealth();

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">Settings</h1>
        <p className="mt-1 text-xs text-zinc-400">
          Non-secret runtime configuration and integration diagnostics. Credentials are never exposed to the browser.
        </p>
      </div>

      <Card>
        <CardHeader
          title="Backend & Integration Configuration"
          description="Read-only operational metadata."
        />
        <CardBody className="divide-y divide-zinc-800/70 text-xs">
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Backend API Base URL</span>
            <span className="font-mono text-zinc-200">
              {API_BASE_URL || "http://127.0.0.1:8000 (Vite dev proxy)"}
            </span>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Backend Reachable</span>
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
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Database Available</span>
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
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Flagsmith Authenticated</span>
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
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Gemini Configured</span>
            <Badge variant="neutral">UNKNOWN</Badge>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Deterministic Engine</span>
            <span className="font-mono text-zinc-200">
              {engineHealth.data?.engine ?? "UNKNOWN"} (writes enabled:{" "}
              {String(engineHealth.data?.write_operations_enabled ?? false)})
            </span>
          </div>
          <div className="flex items-center justify-between py-3">
            <span className="text-zinc-400">Principal Mode</span>
            <span className="text-zinc-300">Server-configured local principal (LOCAL_OWNER_SUBJECT)</span>
          </div>
        </CardBody>
      </Card>
    </div>
  );
}
