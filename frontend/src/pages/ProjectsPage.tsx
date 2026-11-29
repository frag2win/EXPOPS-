import { useState } from "react";
import { Flag, FolderGit2, Layers } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { EmptyPanel, ErrorPanel, LoadingPanel } from "@/components/ui/StatePanel";
import { useEnvironments, useFlags, useProjects } from "@/hooks/useExperimentOps";
import { useWorkspace } from "@/hooks/useWorkspace";

export function ProjectsPage() {
  const { selectedProjectId, setSelectedProjectId, selectedEnvironmentId, setSelectedEnvironmentId } =
    useWorkspace();
  const [localProjectId, setLocalProjectId] = useState<string | null>(selectedProjectId);
  const activeProjectId = selectedProjectId ?? localProjectId;

  const projects = useProjects();
  const environments = useEnvironments(activeProjectId);
  const activeEnvId = selectedEnvironmentId ?? environments.data?.[0]?.id ?? null;
  const flags = useFlags(activeEnvId);

  const handleSelectProject = (id: string) => {
    setLocalProjectId(id);
    setSelectedProjectId(id);
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">Projects</h1>
        <p className="mt-1 text-xs text-zinc-400">
          Read-only Flagsmith projects, environments, and feature catalog.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card>
          <CardHeader title="Flagsmith Projects" description="Accessible projects from GET /api/v1/flagsmith/projects" />
          <CardBody className="space-y-2">
            {projects.isLoading ? (
              <LoadingPanel message="Loading projects..." />
            ) : projects.isError ? (
              <ErrorPanel message={projects.error.message} onRetry={() => projects.refetch()} />
            ) : !projects.data?.length ? (
              <EmptyPanel title="No projects returned" description="Verify Flagsmith API credentials on the backend." />
            ) : (
              projects.data.map((project) => {
                const selected = project.id === activeProjectId;
                return (
                  <button
                    key={project.id}
                    type="button"
                    onClick={() => handleSelectProject(project.id)}
                    className={`flex w-full items-center justify-between rounded-md border px-3 py-2.5 text-left text-xs transition-colors ${
                      selected
                        ? "border-violet-500/40 bg-violet-500/10 text-violet-100"
                        : "border-zinc-800/80 bg-zinc-900/40 text-zinc-300 hover:bg-zinc-900"
                    }`}
                  >
                    <span className="flex items-center gap-2 font-medium">
                      <FolderGit2 className="h-3.5 w-3.5 text-violet-400" />
                      {project.name}
                    </span>
                    <span className="font-mono text-[11px] text-zinc-500">#{project.id}</span>
                  </button>
                );
              })
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Environments" description="Environments under the selected project." />
          <CardBody className="space-y-2">
            {!activeProjectId ? (
              <EmptyPanel title="Select a project" description="Choose a project on the left to inspect its environments." />
            ) : environments.isLoading ? (
              <LoadingPanel message="Loading environments..." />
            ) : environments.isError ? (
              <ErrorPanel message={environments.error.message} onRetry={() => environments.refetch()} />
            ) : !environments.data?.length ? (
              <EmptyPanel title="No environments found" description="This project returned zero environments." />
            ) : (
              environments.data.map((env) => {
                const selected = env.id === activeEnvId;
                return (
                  <button
                    key={env.id}
                    type="button"
                    onClick={() => setSelectedEnvironmentId(env.id)}
                    className={`flex w-full items-center justify-between rounded-md border px-3 py-2.5 text-left text-xs transition-colors ${
                      selected
                        ? "border-indigo-500/40 bg-indigo-500/10 text-indigo-100"
                        : "border-zinc-800/80 bg-zinc-900/40 text-zinc-300 hover:bg-zinc-900"
                    }`}
                  >
                    <span className="flex items-center gap-2 font-medium">
                      <Layers className="h-3.5 w-3.5 text-indigo-400" />
                      {env.name}
                    </span>
                    <span className="font-mono text-[10px] text-zinc-500">{env.id.slice(0, 8)}</span>
                  </button>
                );
              })
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader title="Feature Catalog" description="Project features and multivariate options." />
          <CardBody className="space-y-2.5">
            {!activeEnvId ? (
              <EmptyPanel title="Select an environment" description="Choose an environment to inspect its feature catalog." />
            ) : flags.isLoading ? (
              <LoadingPanel message="Loading features..." />
            ) : flags.isError ? (
              <ErrorPanel message={flags.error.message} onRetry={() => flags.refetch()} />
            ) : !flags.data?.flags.length ? (
              <EmptyPanel title="No features found" description="No features were returned for this project." />
            ) : (
              flags.data.flags.map((flag) => (
                <div
                  key={flag.id}
                  className="rounded-md border border-zinc-800/80 bg-zinc-900/40 p-3 text-xs"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="flex items-center gap-1.5 font-mono font-medium text-zinc-100">
                      <Flag className="h-3.5 w-3.5 text-violet-400" />
                      {flag.name}
                    </span>
                    <Badge variant={flag.type === "MULTIVARIATE" ? "violet" : "neutral"}>
                      {flag.type || "UNKNOWN"}
                    </Badge>
                  </div>
                  <p className="mt-1 text-[11px] text-zinc-500">
                    ID {flag.id} · {flag.multivariate_options?.length ?? 0} multivariate options
                  </p>
                  {flag.multivariate_options && flag.multivariate_options.length > 0 && (
                    <div className="mt-2 space-y-1 border-t border-zinc-800/70 pt-2">
                      {flag.multivariate_options.map((opt) => (
                        <div
                          key={opt.id}
                          className="flex items-center justify-between font-mono text-[11px] text-zinc-400"
                        >
                          <span className="text-zinc-300">
                            {opt.key || `#${opt.id}`} ({opt.value_type}: {String(opt.value)})
                          </span>
                          <span>{opt.default_allocation ?? 0}%</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              ))
            )}
          </CardBody>
        </Card>
      </div>
    </div>
  );
}
