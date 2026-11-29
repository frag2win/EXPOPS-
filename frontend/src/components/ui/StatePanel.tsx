import { AlertTriangle, Inbox, Loader2, ShieldAlert } from "lucide-react";
import type { ReactNode } from "react";

export function LoadingPanel({ message = "Loading..." }: { message?: string }) {
  return (
    <div className="flex items-center justify-center gap-2.5 py-10 text-xs text-zinc-400">
      <Loader2 className="h-4 w-4 animate-spin text-violet-400" />
      <span>{message}</span>
    </div>
  );
}

export function EmptyPanel({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
      <div className="flex h-9 w-9 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-900 text-zinc-400">
        <Inbox className="h-4 w-4" />
      </div>
      <p className="mt-3 text-sm font-medium text-zinc-200">{title}</p>
      <p className="mt-1 max-w-md text-xs text-zinc-400">{description}</p>
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function ErrorPanel({
  title = "Backend request failed",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-rose-500/25 bg-rose-500/5 p-4 text-xs">
      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-400" />
      <div className="flex-1">
        <p className="font-medium text-rose-200">{title}</p>
        <p className="mt-1 text-rose-300/80">{message}</p>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="mt-2.5 rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-1 text-xs font-medium text-rose-200 hover:bg-rose-500/20"
          >
            Retry
          </button>
        )}
      </div>
    </div>
  );
}

export function UnavailableBanner({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="flex items-start gap-3 rounded-lg border border-zinc-800 bg-zinc-900/50 p-4 text-xs">
      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-indigo-400" />
      <div>
        <p className="font-medium text-zinc-200">{title}</p>
        <p className="mt-1 text-zinc-400">{description}</p>
      </div>
    </div>
  );
}
