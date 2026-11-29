import { Badge } from "@/components/ui/Badge";

export function ReadinessBadge({ status }: { status?: string | null }) {
  switch (status) {
    case "READY_FOR_REVIEW":
      return <Badge variant="emerald">READY_FOR_REVIEW</Badge>;
    case "NEEDS_INPUT":
      return <Badge variant="amber">NEEDS_INPUT</Badge>;
    case "BLOCKED":
    case "INVALID":
      return <Badge variant="rose">{status}</Badge>;
    default:
      return <Badge variant="neutral">{status || "UNKNOWN"}</Badge>;
  }
}

export function DecisionBadge({ status }: { status?: string | null }) {
  switch (status) {
    case "APPROVED":
      return <Badge variant="emerald">APPROVED</Badge>;
    case "REJECTED":
      return <Badge variant="rose">REJECTED</Badge>;
    default:
      return <Badge variant="neutral">{status || "PENDING"}</Badge>;
  }
}
