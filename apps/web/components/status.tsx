import type { Status } from "@/lib/api";

// Status is never shown by color alone (SPEC §8): the word is always there, and the color is an
// outline plus a marker, so the text keeps full contrast on light and dark backgrounds.
const COLOR: Record<Status, string> = {
  clear: "var(--clear)",
  tight: "var(--sign-yellow)",
  trouble: "var(--trouble)",
};

export function StatusBadge({ status, className = "" }: { status: Status; className?: string }) {
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded border-2 px-2 py-0.5 font-mono text-sm font-bold tracking-wider uppercase ${className}`}
      style={{ borderColor: COLOR[status] }}
    >
      <span aria-hidden className="inline-block size-2.5" style={{ background: COLOR[status] }} />
      {status}
    </span>
  );
}

export const statusColor = (status: Status) => COLOR[status];
