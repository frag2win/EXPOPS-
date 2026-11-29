import { ChevronRight, Circle, Settings } from "lucide-react";
import { Link, useLocation } from "react-router-dom";
import { useEnvironments, useProjects, useSystemHealth } from "@/hooks/useExperimentOps";
import { useWorkspace } from "@/hooks/useWorkspace";

const PAGE_TITLES: Record<string, string> = {
  "/": "Overview",
  "/projects": "Projects",
  "/builder": "Experiment Builder",
  "/plans": "Experiment Plans",
  "/approvals": "Approvals",
  "/executions": "Executions",
  "/audit": "Audit Logs",
  "/settings": "Settings",
};

export function TopBar() {
  const location = useLocation();
  const title = PAGE_TITLES[location.pathname] ?? "ExperimentOps";
  const { apiHealth } = useSystemHealth();
  const projects = useProjects();
  const {
    selectedProjectId,
    setSelectedProjectId,
    selectedEnvironmentId,
    setSelectedEnvironmentId,
  } = useWorkspace();
  const environments = useEnvironments(selectedProjectId);

  const backendOnline = apiHealth.isSuccess && apiHealth.data?.status === "ok";

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-zinc-800/80 bg-[#0c0c0f]/90 px-6 backdrop-blur">
      <div className="flex items-center gap-2 text-xs">
        <span className="text-zinc-500">ExperimentOps</span>
        <ChevronRight className="h-3.5 w-3.5 text-zinc-600" />
        <span className="font-medium text-zinc-100">{title}</span>
      </div>

      <div className="flex items-center gap-3">
        <div className="hidden items-center gap-2 md:flex">
          <select
            aria-label="Select Flagsmith project"
            value={selectedProjectId ?? ""}
            onChange={(e) => setSelectedProjectId(e.target.value || null)}
            disabled={!projects.data?.length}
            className="h-8 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 text-xs text-zinc-200 outline-none focus:border-violet-500 disabled:opacity-50"
          >
            <option value="">
              {projects.isLoading
                ? "Loading projects..."
                : projects.isError
                  ? "Projects unavailable"
                  : "All projects"}
            </option>
            {projects.data?.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>

          <select
            aria-label="Select Flagsmith environment"
            value={selectedEnvironmentId ?? ""}
            onChange={(e) => setSelectedEnvironmentId(e.target.value || null)}
            disabled={!selectedProjectId || !environments.data?.length}
            className="h-8 rounded-md border border-zinc-800 bg-zinc-900 px-2.5 text-xs text-zinc-200 outline-none focus:border-violet-500 disabled:opacity-50"
          >
            <option value="">
              {!selectedProjectId
                ? "Select project first"
                : environments.isLoading
                  ? "Loading environments..."
                  : "All environments"}
            </option>
            {environments.data?.map((env) => (
              <option key={env.id} value={env.id}>
                {env.name}
              </option>
            ))}
          </select>
        </div>

        <div className="flex items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900/70 px-2.5 py-1 text-[11px]">
          <Circle
            className={`h-2 w-2 fill-current ${
              backendOnline
                ? "text-emerald-400"
                : apiHealth.isLoading
                  ? "text-amber-400"
                  : "text-rose-400"
            }`}
          />
          <span className="text-zinc-300">
            {backendOnline
              ? "API Connected"
              : apiHealth.isLoading
                ? "Checking API"
                : "API Offline"}
          </span>
        </div>

        <Link
          to="/settings"
          title="Settings"
          className="flex h-8 w-8 items-center justify-center rounded-md border border-zinc-800 bg-zinc-900 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
        >
          <Settings className="h-3.5 w-3.5" />
        </Link>
      </div>
    </header>
  );
}
