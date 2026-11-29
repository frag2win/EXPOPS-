import {
  Activity,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  FileText,
  FolderGit2,
  LayoutDashboard,
  Play,
  ScrollText,
  Settings,
  Sparkles,
} from "lucide-react";
import { NavLink } from "react-router-dom";
import { useEnvironments, useProjects } from "@/hooks/useExperimentOps";
import { useWorkspace } from "@/hooks/useWorkspace";
import { cn } from "@/lib/utils";

const NAV_ITEMS = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/projects", label: "Projects", icon: FolderGit2 },
  { to: "/builder", label: "Experiment Builder", icon: Sparkles },
  { to: "/plans", label: "Experiment Plans", icon: FileText },
  { to: "/approvals", label: "Approvals", icon: CheckSquare },
  { to: "/executions", label: "Executions", icon: Play },
  { to: "/audit", label: "Audit Logs", icon: ScrollText },
  { to: "/settings", label: "Settings", icon: Settings },
];

export function Sidebar({
  collapsed,
  onToggle,
}: {
  collapsed: boolean;
  onToggle: () => void;
}) {
  const { selectedProjectId, selectedEnvironmentId } = useWorkspace();
  const projects = useProjects();
  const environments = useEnvironments(selectedProjectId);

  const activeEnv = environments.data?.find((e) => e.id === selectedEnvironmentId);
  const activeProject = projects.data?.find((p) => p.id === selectedProjectId);

  return (
    <aside
      className={cn(
        "flex h-screen shrink-0 flex-col border-r border-zinc-800/80 bg-[#0c0c0f] transition-[width] duration-150",
        collapsed ? "w-16" : "w-64",
      )}
    >
      <div className="flex h-14 items-center justify-between border-b border-zinc-800/80 px-3.5">
        <div className="flex items-center gap-2.5 overflow-hidden">
          <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-violet-500/40 bg-violet-500/15 text-violet-300">
            <Activity className="h-4 w-4" />
          </div>
          {!collapsed && (
            <div className="truncate">
              <span className="text-sm font-semibold tracking-tight text-zinc-100">
                ExperimentOps
              </span>
              <p className="truncate text-[10px] text-zinc-500">
                Controlled Flagsmith Ops
              </p>
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onToggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          className="rounded p-1 text-zinc-500 hover:bg-zinc-800/70 hover:text-zinc-200"
        >
          {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
        </button>
      </div>

      <nav className="flex-1 space-y-1 overflow-y-auto px-2.5 py-3">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              title={collapsed ? item.label : undefined}
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-2.5 rounded-md px-2.5 py-2 text-xs font-medium transition-colors",
                  isActive
                    ? "border border-violet-500/25 bg-violet-500/12 text-violet-200"
                    : "border border-transparent text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200",
                )
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              {!collapsed && <span className="truncate">{item.label}</span>}
            </NavLink>
          );
        })}
      </nav>

      {!collapsed && (
        <div className="border-t border-zinc-800/80 p-3 text-[11px]">
          <div className="rounded-md border border-zinc-800/80 bg-zinc-900/50 p-2.5">
            <div className="flex items-center justify-between text-zinc-400">
              <span>Target Env</span>
              <span className="font-mono text-zinc-200">
                {activeEnv ? activeEnv.name : activeProject ? "Select env" : "None"}
              </span>
            </div>
            <div className="mt-1.5 flex items-center justify-between text-zinc-400">
              <span>Principal</span>
              <span className="text-indigo-300">Server-configured</span>
            </div>
          </div>
          <p className="mt-2.5 text-[10px] leading-relaxed text-zinc-500">
            AI proposes. Deterministic systems validate. Humans authorize.
          </p>
        </div>
      )}
    </aside>
  );
}
