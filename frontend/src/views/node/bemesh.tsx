// The #BEmesh check (report.bemesh.nodes[pk], bemesh.py): each Belgian community setting as the
// repeater's own packets show it, with the command that fixes a warning (old web/js/70-node.js).
import { useState } from "react";
import { fmt } from "@/lib/format";
import { tr } from "@/lib/i18n";
import { REPORT } from "@/lib/page";
import { clockLabel } from "@/design/ClockCell";
import { Button } from "@/design/ui/button";
import { StatusMark } from "@/design/StatusMark";

type Check = [state: string, value: unknown];
export type Bemesh = { state?: string; checks: Record<string, Check> };
type Rule = [label: string, fix: string | null, why: (state: string, value: unknown) => string];

const RULES = (): Record<string, Rule> => ({
  path_hash: [tr("Path hashes"), "set path.hash.mode 1", (s, v) => (s === "unknown" ? tr("No flood advert in 7 days") : tr`${v}-byte hashes in its adverts`)],
  advert_interval: [tr("Flood advert interval"), "set flood.advert.interval 47", (s, v) => (s === "unknown" ? tr("Fewer than 3 flood adverts in 7 days") : tr`About every ${fmt(v as number, 0)} h (23 h minimum)`)],
  zero_hop: [tr("Zero-hop adverts"), "set advert.interval 0", (s, v) => (s === "unknown" ? tr("No observer hears it directly") : tr`${v} in 7 days`)],
  scope: [tr("Region scope"), null, (s, v) => (s === "unknown" ? tr("No flood advert in 7 days") : s === "ok" ? tr`Its adverts carry the ${v} scope` : v ? tr("Its adverts carry a scope from outside Belgium") : tr("Its adverts carry no scope: set be, then the province"))],
  flood_max: [tr("Unscoped flood limit"), "set flood.max.unscoped 4", (s, v) => (s === "unknown" ? tr("No unscoped flood relayed in 24 h") : tr`${(v as number[])[0]} of ${(v as number[])[1]} unscoped floods relayed past 4 hops`)],
  location: [tr("Position"), null, (s) => (s === "ok" ? tr("In its advert") : tr("Its advert carries no position"))],
  prefix: [tr("Key prefix"), null, (s, v) => (s === "ok" ? tr("No nearby repeater shares its first 2 bytes") : tr`A nearby repeater also starts with ${v}`)],
  clock: [tr("Clock"), null, (s, v) => (s === "unknown" ? tr("No signed advert in 7 days") : clockLabel(String(v)))],
});
const STATE = (): Record<string, [string, string]> => ({ ok: [tr("follows the rule"), "up"], warn: [tr("to fix"), "uncertain"], unknown: [tr("not measured"), "idle"] });

export const bemeshOf = (pk: string, report = REPORT) => (report as { bemesh?: { nodes?: Record<string, Bemesh> } }).bemesh?.nodes?.[pk];

// clock and flood_max are shown but stay out of the verdict (bemesh.py), so out of the count too
export const bemeshWarnings = (b: Bemesh | undefined) => {
  const rules = RULES();
  return Object.entries(b?.checks || {}).filter(([k, c]) => c[0] === "warn" && k !== "clock" && k !== "flood_max").map(([k]) => rules[k]?.[0] || k);
};

function CopyCommand({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  const copy = async () => { try { await navigator.clipboard.writeText(text); setDone(true); } catch { /* the command stays on screen to be selected */ } };
  return (
    <span className="mt-1 flex flex-wrap items-center gap-2">
      <code className="font-mono text-xs select-all">{text}</code>
      <Button size="sm" className="max-sm:h-11" aria-label={tr`Copy ${text}`} onClick={copy}>{done ? tr("Copied") : tr("Copy")}</Button>
    </span>
  );
}

/** What is to fix, with its command; what is right or not measured waits behind one line. */
export function BemeshCheck({ check: b }: { check: Bemesh | undefined }) {
  if (!b) return null;
  const rules = RULES(), states = STATE();
  const all = Object.entries(b.checks), toFix = all.filter(([, c]) => c[0] === "warn"), rest = all.filter(([, c]) => c[0] !== "warn");
  const list = (rows: [string, Check][]) => (
    <dl className="grid gap-2 text-sm">
      {rows.map(([key, [state, value]]) => {
        const [label, fix, why] = rules[key] || [key, null, () => ""];
        const [stateText, mark] = states[state] || states.unknown;
        return (
          <div key={key} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-3 border-b border-grid pb-2">
            <dt className="flex items-baseline gap-1.5">
              <StatusMark status={mark} decorative />
              <span className="sr-only">{stateText}: </span>{label}
            </dt>
            <dd className="text-ink-2">{why(state, value)}{state === "warn" && fix && <CopyCommand text={fix} />}</dd>
          </div>
        );
      })}
    </dl>
  );
  return (
    <section id="node-settings">
      <h3 className="type-title mb-2 text-base">{tr("Its settings")}</h3>
      <p className="mb-3 text-sm text-ink-2">
        {toFix.length ? tr("Its packets show these differences from the Belgian community settings.") : tr("No Belgian community setting to fix among those its packets show.")}{" "}
        <a href="#join?part=repeater" className="underline">{tr("Recommended settings")}</a>
      </p>
      {toFix.length > 0 && list(toFix)}
      {rest.length > 0 && (
        <details className="mt-3">
          <summary className="cursor-pointer text-sm text-ink-2 max-lg:py-2">{tr`Right or not measured: ${rest.length}`}</summary>
          <div className="mt-2">{list(rest)}</div>
        </details>
      )}
    </section>
  );
}
