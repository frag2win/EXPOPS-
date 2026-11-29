import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { WorkspaceProvider } from "@/hooks/useWorkspaceContext";
import { AppLayout } from "@/layouts/AppLayout";
import { ApprovalsPage } from "@/pages/ApprovalsPage";
import { AuditLogsPage } from "@/pages/AuditLogsPage";
import { BuilderPage } from "@/pages/BuilderPage";
import { ExecutionsPage } from "@/pages/ExecutionsPage";
import { OverviewPage } from "@/pages/OverviewPage";
import { PlansPage } from "@/pages/PlansPage";
import { ProjectsPage } from "@/pages/ProjectsPage";
import { SettingsPage } from "@/pages/SettingsPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
    },
  },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <WorkspaceProvider>
        <BrowserRouter>
          <Routes>
            <Route element={<AppLayout />}>
              <Route path="/" element={<OverviewPage />} />
              <Route path="/projects" element={<ProjectsPage />} />
              <Route path="/builder" element={<BuilderPage />} />
              <Route path="/plans" element={<PlansPage />} />
              <Route path="/approvals" element={<ApprovalsPage />} />
              <Route path="/executions" element={<ExecutionsPage />} />
              <Route path="/audit" element={<AuditLogsPage />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </WorkspaceProvider>
    </QueryClientProvider>
  );
}

export default App;
