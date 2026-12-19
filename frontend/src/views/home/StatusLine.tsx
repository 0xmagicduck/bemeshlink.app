// The network's state in three words, with the repeater symbol of the same severity.
import { tr } from "@/lib/i18n";
import type { Summary } from "@/lib/report";
import { StatusMark } from "@/design/StatusMark";

const LEVEL = {
  ok: { label: () => tr("Working well"), status: "up" },
  warn: { label: () => tr("Some problems"), status: "uncertain" },
  bad: { label: () => tr("Badly disrupted"), status: "down" },
} as const;

export function StatusLine({ summary }: { summary: Summary | undefined }) {
  if (!summary) return <p className="mt-4 text-ink-2" data-testid="home-state">{tr("No summary in this report.")}</p>;
  const level = summary.level && summary.level in LEVEL ? summary.level : "warn";
  return (
    <p className="mt-4 flex items-center gap-2" data-level={level}>
      <StatusMark status={LEVEL[level].status} size={16} />
      <span className="type-title text-lg" data-testid="home-state">{LEVEL[level].label()}</span>
    </p>
  );
}
