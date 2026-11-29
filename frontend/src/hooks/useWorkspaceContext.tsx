import { useState, type ReactNode } from "react";
import { WorkspaceContext } from "@/hooks/useWorkspace";

export function WorkspaceProvider({ children }: { children: ReactNode }) {
  const [selectedProjectId, setSelectedProjectIdState] = useState<string | null>(null);
  const [selectedEnvironmentId, setSelectedEnvironmentId] = useState<string | null>(null);

  const setSelectedProjectId = (id: string | null) => {
    setSelectedProjectIdState(id);
    setSelectedEnvironmentId(null);
  };

  return (
    <WorkspaceContext.Provider
      value={{
        selectedProjectId,
        setSelectedProjectId,
        selectedEnvironmentId,
        setSelectedEnvironmentId,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
}
