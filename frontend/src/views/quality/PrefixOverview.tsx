// Prefix occupancy at the centre of the region (prefixOverview in web/js/56-prefixes.js): the 256 first
// bytes coloured by the risk that a relay in reach already holds them; a cell shows who holds it.
import { useState } from "react";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Node } from "@/lib/report";
import { prefixSuggest } from "@/lib/logic/models.js";
import { cn } from "@/design/cn";
import { Section } from "@/design/ViewPage";

export type Prefixes = { ok: boolean; center: [number, number]; [key: string]: unknown };
type Holder = { pk8: string; name?: string; km: number | null; a: number };
type Entry = { prefix: string; tier: Tier; risk: number; holders: Holder[] };
type Tier = "free" | "low" | "medium" | "high" | "reserved";

const TIERS: Tier[] = ["free", "low", "medium", "high", "reserved"];
const tierName = (t: Tier) => ({ free: tr("Free"), low: tr("Low risk"), medium: tr("Medium risk"), high: tr("Taken nearby"), reserved: tr("Reserved by MeshCore") })[t];
// the old .px-* swatches: tier colour mixed into the surface
const SWATCH: Record<Tier, string> = {
  free: "color-mix(in srgb, var(--good) 48%, var(--surface))", low: "color-mix(in srgb, var(--good) 18%, var(--surface))",
  medium: "color-mix(in srgb, var(--warning) 35%, var(--surface))", high: "color-mix(in srgb, var(--critical) 45%, var(--surface))",
  reserved: "repeating-linear-gradient(45deg, var(--surface-2) 0 3px, var(--grid) 3px 6px)",
};

const holderName = (h: Holder, nodes: Node[]) => h.name || nodes.find((n) => n.pk.startsWith(h.pk8))?.name || h.pk8;

function cellTitle(e: Entry, nodes: Node[]) {
  const who = e.holders[0];
  if (e.tier === "reserved") return `${e.prefix.toUpperCase()}: ${tierName("reserved")}`;
  if (!who) return `${e.prefix.toUpperCase()}: ${tr("nobody holds it within 80 km")}`;
  return `${e.prefix.toUpperCase()}: ${tierName(e.tier)} · ${holderName(who, nodes)}${who.km === null ? "" : ` (${fmt(who.km, 1)} km)`}${e.holders.length > 1 ? ` +${e.holders.length - 1}` : ""}`;
}

function Detail({ e, nodes }: { e: Entry; nodes: Node[] }) {
  return (
    <div className="mt-3 text-sm">
      <p><b className="[font-family:var(--mono)]">{e.prefix.toUpperCase()}</b> · {tierName(e.tier)}
        {e.tier !== "reserved" && ` · ${tr`risk ${pct(e.risk, e.risk > 0 && e.risk < 0.01 ? 1 : 0)}`}`}</p>
      {e.holders.length ? (
        <ul className="mt-1 grid gap-1">
          {e.holders.slice(0, 5).map((h) => {
            const name = holderName(h, nodes);
            return (
              <li key={h.pk8}>
                <b className={cn(name === h.pk8 && "[font-family:var(--mono)]")}>{name}</b>
                {name !== h.pk8 && <span className="ml-1 text-ink-2 [font-family:var(--mono)]">{h.pk8}</span>}
                <span className="text-ink-2"> · {h.km === null ? tr("position unknown") : tr`${fmt(h.km, 1)} km away`} · {tr`active ${pct(h.a)}`}</span>
              </li>
            );
          })}
        </ul>
      ) : <p className="text-ink-2">{e.tier === "reserved" ? tr("MeshCore keeps prefixes starting with 00 and FF for itself.") : tr("No relay within 80 km uses this first byte.")}</p>}
    </div>
  );
}

export function PrefixOverview({ X, nodes }: { X?: Prefixes; nodes: Node[] }) {
  const [picked, setPicked] = useState<string | null>(null);
  if (!X?.ok) return null;   // as before: no card without the prefix data
  const s = prefixSuggest(X, X.center[0], X.center[1], 8) as unknown as { all: Entry[]; counts: Record<string, number> };
  const shown = s.all.find((e) => e.prefix === picked);
  return (
    <Section title={tr("Prefix occupancy")}>
      <p className="mb-2 text-xs text-ink-2">
        {tr`At the centre of the region: ${s.counts.free} first bytes free, ${s.counts.low} low risk, ${s.counts.medium} medium, ${s.counts.high} taken nearby. Risk weighs each holder by its activity and the chance it is in reach (two hops included).`}{" "}
        <a href="#join" className="underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{tr("Pick a prefix for a given site")}</a>
      </p>
      <div role="group" aria-label={tr("All first bytes at this site")} className="my-2 grid grid-cols-16 gap-0.5">
        {s.all.map((e) => (
          <button key={e.prefix} type="button" title={cellTitle(e, nodes)} aria-pressed={e.prefix === picked} onClick={() => setPicked(e.prefix)}
            style={{ background: SWATCH[e.tier] }}
            className={cn("rounded-[3px] py-1.5 text-[0.66rem] leading-none font-semibold [font-family:var(--mono)] max-sm:py-1 max-sm:text-[0.56rem]",
              e.tier === "reserved" ? "text-ink-2" : "text-ink", "aria-pressed:outline-2 aria-pressed:outline-offset-1 aria-pressed:outline-ink")}>
            {e.prefix.toUpperCase()}
          </button>
        ))}
      </div>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {TIERS.map((t) => <li key={t}><i aria-hidden className="mr-1.5 inline-block size-2.5 align-[-1px]" style={{ background: SWATCH[t] }} />{tierName(t)}</li>)}
      </ul>
      <div aria-live="polite">{shown && <Detail e={shown} nodes={nodes} />}</div>
    </Section>
  );
}
