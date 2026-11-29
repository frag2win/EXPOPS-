import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

type BadgeVariant = "neutral" | "violet" | "emerald" | "amber" | "rose" | "indigo";

const VARIANT_CLASSES: Record<BadgeVariant, string> = {
  neutral: "border-zinc-800 bg-zinc-900/80 text-zinc-300",
  violet: "border-violet-500/30 bg-violet-500/10 text-violet-300",
  indigo: "border-indigo-500/30 bg-indigo-500/10 text-indigo-300",
  emerald: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
  amber: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  rose: "border-rose-500/30 bg-rose-500/10 text-rose-300",
};

export function Badge({
  children,
  variant = "neutral",
  className,
}: {
  children: ReactNode;
  variant?: BadgeVariant;
  className?: string;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs font-medium tracking-tight",
        VARIANT_CLASSES[variant],
        className,
      )}
    >
      {children}
    </span>
  );
}
