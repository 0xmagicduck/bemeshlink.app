// Incidents: the repeaters out of service now, the longest silence last. The incident record, its
// timeline and replay take this place next; until then the view answers "what is down right now?".
import { REPORT } from "@/lib/page";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import type { Repeater } from "@/lib/relays";
import { statusOf } from "@/lib/status";
import { useRoute } from "@/app/route";
import { List, ListRow } from "@/design/List";
import { Since } from "@/design/Since";
import { Empty } from "@/design/States";
import { StatusMark } from "@/design/StatusMark";
import { Section, ViewPage } from "@/design/ViewPage";

// when it fell silent: its last sign of life, as its page to share says; the outage was declared later (outage_start)
const fell = (n: Repeater, now: number) => Number(n.silent_since ?? n.outage_start ?? now - (n.gap_h ?? 0) * 3600);

export function Incidents({ report = REPORT }: { report?: Report }) {
  const { openNode } = useRoute();
  const now = report.meta.generated;
  const out = (report.nodes as Repeater[]).filter((n) => n.region && (n.status === "down" || n.status === "likely-down"))
    .sort((a, b) => fell(b, now) - fell(a, now));
  return (
    <ViewPage title={tr("Incidents")} lede={tr("The repeaters that stopped relaying, judged against their own usual pace. The most recent first.")}>
      <Section title={tr("Out of service now")} aside={out.length ? tr`${out.length} repeaters` : undefined}>
        {out.length ? (
          <List label={tr("Out of service now")}>
            {out.map((n) => (
              <ListRow key={n.pk} mark={<StatusMark status={n.status} size={14} decorative />} title={n.name} meta={statusOf(n.status).label}
                trailing={<>{tr("since")} <Since ts={fell(n, now)} now={now} /></>} onOpen={() => openNode(n.pk)} />
            ))}
          </List>
        ) : <Empty good title={tr("No repeater is out of service")} />}
      </Section>
    </ViewPage>
  );
}
