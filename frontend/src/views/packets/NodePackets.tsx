// The latest packets a repeater sent or relayed, for its sheet (nodePackets in web/js/69-packets.js).
import { pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { clockTime, packetType, usePackets, type Packet, type PacketsDoc } from "./data";

// it sent the packet, or the joint path puts it on a transmission
const packetHas = (P: PacketsDoc, p: Packet, pk: string) => [p.o, ...p.tx.map((t) => t[2])].some((i) => i !== null && i !== undefined && P.nodes[i][0] === pk);

export function NodePackets({ pk }: { pk: string }) {
  const P = usePackets();
  if (P === undefined) return <p className="text-sm text-ink-2">{tr("Loading the packet list…")}</p>;
  if (!P) return null;
  const mine = P.packets.filter((p) => packetHas(P, p, pk)).slice(0, 8);
  if (!mine.length) return <p className="text-sm text-ink-2">{tr("None among the latest packets kept.")}</p>;
  return (
    <ul className="grid gap-1 text-sm">
      {mine.map((p) => {
        const hop = p.tx.find((t) => t[2] !== null && P.nodes[t[2]][0] === pk);
        const own = p.o !== null && P.nodes[p.o][0] === pk;
        return (
          <li key={p.h}>
            <a href={`#packets?h=${encodeURIComponent(p.h)}`} className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">
              <span className="[font-family:var(--mono)]">{clockTime(p.t)}</span> {packetType(p.type)}
            </a>{" "}
            <span className="text-ink-2">{own ? tr("sent") : tr`relayed (${pct(hop![3] / 100)})`}</span>
          </li>
        );
      })}
    </ul>
  );
}
