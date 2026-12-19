// Free prefixes: prefixSuggest (models.js) runs on report.prefixes in this browser, so the site picked
// on the map is neither sent anywhere nor written into the address. PrefixPanel sits in Join;
// PrefixOverview is the Expert reading at the centre of the region (Data quality).
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { haversineKm, prefixRisks, prefixSuggest } from "@/lib/logic/models.js";
import { esc } from "@/lib/engines/shared.js";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { cn } from "@/design/cn";
import { useMiniMap } from "@/design/MiniMap";
import { Button } from "@/design/ui/button";
import { Section } from "@/design/ViewPage";

type Holder = { pk8: string; km: number | null; a: number; name?: string | null };
type Entry = { prefix: string; risk: number; holders: Holder[]; tier: Tier; reserved: boolean };
type Suggestion = { all: Entry[]; twoByte: { prefix: string; first: string; firstTier: Tier }[]; counts: Record<"free" | "low" | "medium" | "high", number> };
type Prefixes = { ok: boolean; center: [number, number]; max_site_km: number; occupants: [string, number | null, number | null, ...unknown[]][] };
type Tier = "free" | "low" | "medium" | "high" | "reserved";

const tierName = (t: Tier) => ({
  free: tr("Free"), low: tr("Low risk"), medium: tr("Medium risk"), high: tr("Taken nearby"), reserved: tr("Reserved by MeshCore"),
})[t];
const TIERS: Tier[] = ["free", "low", "medium", "high", "reserved"];
const TIER_BG: Record<Tier, string> = {
  free: "bg-[color-mix(in_srgb,var(--good)_48%,var(--surface))]",
  low: "bg-[color-mix(in_srgb,var(--good)_18%,var(--surface))]",
  medium: "bg-[color-mix(in_srgb,var(--warning)_35%,var(--surface))]",
  high: "bg-[color-mix(in_srgb,var(--critical)_45%,var(--surface))]",
  // a hatch, so reserved reads without colour
  reserved: "text-ink-2 bg-[repeating-linear-gradient(45deg,var(--surface-2)_0_3px,var(--grid)_3px_6px)]",
};

const prefixData = (report: Report) => {
  const X = report.prefixes as Prefixes | undefined;
  return X && X.ok ? X : null;
};
// the holder's name: carried for relays near the region, else from the report's nodes, else its key
const holderName = (report: Report, h: Holder) => h.name || report.nodes.find((n) => n.pk.startsWith(h.pk8))?.name || h.pk8;

function cellTitle(report: Report, e: Entry) {
  const who = e.holders[0];
  if (e.tier === "reserved") return `${e.prefix.toUpperCase()}: ${tierName("reserved")}`;
  if (!who) return `${e.prefix.toUpperCase()}: ${tr("nobody holds it within 80 km")}`;
  return `${e.prefix.toUpperCase()}: ${tierName(e.tier)} · ${holderName(report, who)}${who.km === null ? "" : ` (${fmt(who.km, 1)} km)`}${e.holders.length > 1 ? ` +${e.holders.length - 1}` : ""}`;
}

/** Who holds one first byte near the site. */
export function PrefixDetail({ report, entry }: { report: Report; entry: Entry | undefined }) {
  if (!entry) return null;
  const e = entry;
  return (
    <div className="grid gap-1 text-sm">
      <p>
        <b className="[font-family:var(--mono)]">{e.prefix.toUpperCase()}</b> · {tierName(e.tier)}
        {e.tier === "reserved" ? "" : ` · ${tr`risk ${pct(e.risk, e.risk > 0 && e.risk < 0.01 ? 1 : 0)}`}`}
      </p>
      {e.holders.length ? (
        <ul className="grid gap-0.5">
          {e.holders.slice(0, 5).map((h) => {
            const name = holderName(report, h);
            return (
              <li key={h.pk8}>
                <b className={cn(name === h.pk8 && "[font-family:var(--mono)]")}>{name}</b>
                {name !== h.pk8 && <> <span className="[font-family:var(--mono)] text-ink-2">{h.pk8}</span></>}{" "}
                <span className="text-ink-2">· {h.km === null ? tr("position unknown") : tr`${fmt(h.km, 1)} km away`} · {tr`active ${pct(h.a)}`}</span>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="text-ink-2">{e.tier === "reserved" ? tr("MeshCore keeps prefixes starting with 00 and FF for itself.") : tr("No relay within 80 km uses this first byte.")}</p>
      )}
    </div>
  );
}

/** The 16 × 16 first bytes, coloured by tier; a press shows who holds one. */
export function PrefixGrid({ report, s, picked, onPick }: { report: Report; s: Suggestion; picked: string | null; onPick(prefix: string): void }) {
  return (
    <div>
      <div role="group" aria-label={tr("All first bytes at this site")} className="my-2 grid grid-cols-16 gap-0.5">
        {s.all.map((e) => (
          <button key={e.prefix} type="button" title={cellTitle(report, e)} aria-pressed={e.prefix === picked} onClick={() => onPick(e.prefix)}
            className={cn("min-h-7 rounded-sm py-1.5 text-[0.66rem] font-semibold leading-none [font-family:var(--mono)] aria-pressed:outline-2 aria-pressed:outline-offset-1 aria-pressed:outline-ink", TIER_BG[e.tier])}>
            {e.prefix.toUpperCase()}
          </button>
        ))}
      </div>
      <ul className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
        {TIERS.map((t) => <li key={t} className="flex items-center gap-1.5"><i aria-hidden className={cn("inline-block size-3 rounded-sm", TIER_BG[t])} />{tierName(t)}</li>)}
      </ul>
    </div>
  );
}

/** Expert, Data quality: first bytes around the centre of the region. */
export function PrefixOverview({ report }: { report: Report }) {
  const X = prefixData(report);
  const s = useMemo(() => X && (prefixSuggest(X, X.center[0], X.center[1], 8) as unknown as Suggestion), [X]);
  const [picked, setPicked] = useState<string | null>(null);
  if (!X || !s) return null;
  return (
    <Section title={tr("Prefix occupancy")}>
      <p className="text-xs text-ink-2">
        {tr`At the centre of the region: ${s.counts.free} first bytes free, ${s.counts.low} low risk, ${s.counts.medium} medium, ${s.counts.high} taken nearby. Risk weighs each holder by its activity and the chance it is in reach (two hops included).`}{" "}
        <a className="underline" href="#join">{tr("Pick a prefix for a given site")}</a>
      </p>
      <PrefixGrid report={report} s={s} picked={picked} onPick={setPicked} />
      <div aria-live="polite"><PrefixDetail report={report} entry={s.all.find((e) => e.prefix === picked)} /></div>
    </Section>
  );
}

// the site and the byte picked last, kept while the page lives: coming back to Join shows them again
let last: { site: [number, number] | null; picked: string | null } = { site: null, picked: null };

function Chip({ p }: { p: Suggestion["twoByte"][number] }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => { try { await navigator.clipboard.writeText(p.prefix.toUpperCase()); setCopied(true); } catch { /* the prefix stays on screen */ } };
  return (
    <button type="button" title={tr("Copy")} onClick={copy}
      className={cn("grid w-full gap-0.5 rounded border bg-surface-2 px-3 py-2.5 text-left hover:border-ink", copied ? "border-good" : "border-grid")}>
      <b className="text-xl tracking-[0.06em] [font-family:var(--mono)]">{p.prefix.toUpperCase()}</b>
      <span className="text-xs text-ink-2">
        {copied ? tr("Copied") : p.firstTier === "free" ? tr`first byte ${p.first.toUpperCase()}: nobody within 60 km` : tr`first byte ${p.first.toUpperCase()}: ${tierName(p.firstTier).toLowerCase()}`}
      </span>
    </button>
  );
}

function OwnKey({ report, X, site, s }: { report: Report; X: Prefixes; site: [number, number]; s: Suggestion }) {
  const [out, setOut] = useState<React.ReactNode>(null);
  const check = (ev: FormEvent<HTMLFormElement>) => {
    ev.preventDefault();
    const v = String(new FormData(ev.currentTarget).get("key") || "").trim().toLowerCase();
    if (!/^[0-9a-f]{2,64}$/.test(v)) { setOut(<p className="text-ink-2">{tr("Type at least the first two hexadecimal characters of the public key.")}</p>); return; }
    const two = v.length >= 4 ? (prefixRisks(X, site[0], site[1], 2) as Map<string, Entry>).get(v.slice(0, 4)) : null;
    setOut(
      <div className="grid gap-1 border-l-2 border-ink pl-3">
        <PrefixDetail report={report} entry={s.all.find((x) => x.prefix === v.slice(0, 2))} />
        {v.length >= 4 && <p className="text-sm text-ink-2">{two
          ? tr`With 2-byte paths, ${two.holders.length} other known relay(s) share ${v.slice(0, 4).toUpperCase()}.`
          : tr`With 2-byte paths, no other known relay shares ${v.slice(0, 4).toUpperCase()}.`}</p>}
      </div>,
    );
  };
  return (
    <>
      <form onSubmit={check} autoComplete="off" className="mt-3 grid gap-1 text-sm">
        <label htmlFor="px-own">{tr("Check a key you already have")}</label>
        <span className="flex gap-1.5">
          <input id="px-own" name="key" maxLength={64} spellCheck={false} placeholder="a1b2…"
            className="h-11 min-w-0 flex-1 rounded border border-ink/80 bg-surface px-2 [font-family:var(--mono)]" />
          <Button type="submit" size="touch">{tr("Check")}</Button>
        </span>
      </form>
      <div aria-live="polite" className="mt-2">{out}</div>
    </>
  );
}

/** Join's « Pick a free prefix for a new repeater »: none without report.prefixes. */
export function PrefixPanel({ report }: { report: Report }) {
  const X = prefixData(report);
  const R = report.meta.region as { lat: number; lon: number; radius_km: number };
  const [site, setSite] = useState<[number, number]>(() => last.site || [R.lat, R.lon]);
  const [picked, setPicked] = useState(last.picked);
  const [note, setNote] = useState<string | null>(null);
  const [box, map] = useMiniMap({ region: R, onPoint: (lat, lon) => { setNote(null); setSite([lat, lon]); }, className: "h-[300px]" });

  const km = X ? haversineKm(X.center[0], X.center[1], site[0], site[1]) as number : 0;
  const far = !!X && km > X.max_site_km;
  const s = useMemo(() => (X && !far ? prefixSuggest(X, site[0], site[1], 8) as unknown as Suggestion : null), [X, far, site]);
  const entry = s?.all.find((e) => e.prefix === picked);
  useEffect(() => { last = { site, picked }; }, [site, picked]);

  useEffect(() => {
    if (!map) return;
    map.ready.then(() => map.center(R.lat, R.lon, 10));
  }, [map]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    map?.set("site", [{ type: "point", lat: site[0], lon: site[1], radius: 8, color: "--surface", weight: 3, fill: "--s1", fillOpacity: 1 }]);
  }, [map, site]);
  useEffect(() => {
    if (!map || !X) return;
    map.set("holders", (entry ? entry.holders : []).flatMap((h) => {
      const o = X.occupants.find((x) => x[0] === h.pk8);
      if (!o || o[1] === null) return [];
      return [{ type: "point" as const, lat: o[1], lon: o[2]!, radius: 6, color: "--surface", weight: 2, fill: "--critical", fillOpacity: 0.9,
        tip: `<b>${esc(holderName(report, h))}</b><br>${esc(entry!.prefix.toUpperCase())} · ${h.km === null ? "" : fmt(h.km, 1) + " km"}` }];
    }));
  }, [map, X, entry, report]);

  function locate() {
    if (!navigator.geolocation) { setNote(tr("This browser cannot give your position. Tap the map instead.")); return; }
    navigator.geolocation.getCurrentPosition((pos) => {
      const { latitude: lat, longitude: lon } = pos.coords;
      map?.center(lat, lon, 12);
      setNote(null);
      setSite([lat, lon]);
    }, () => setNote(tr("Your position is not available (permission refused or no signal). Tap the map instead.")),
    { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  }

  if (!X) return null;
  return (
    <section id="join-prefix" aria-labelledby="join-prefix-title" className="min-w-0 scroll-mt-20">
      <h2 id="join-prefix-title" className="type-title mb-2 text-lg">{tr("Pick a free prefix for a new repeater")}</h2>
      <p className="max-w-[80ch] text-sm text-ink-2">{tr("On the air, each repeater is known by the first bytes of its public key. When two repeaters in reach of each other share them, direct messages are relayed twice and nobody can tell which of the two relayed. A new repeater can choose its prefix: pick it before installing.")}</p>
      <div className="mt-3 grid items-start gap-4 md:grid-cols-2">
        <div role="region" aria-label={tr("Map: click where the repeater will stand")}>
          {box}
          <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
            <Button id="px-locate" size="touch" onClick={locate}>{tr("Use my position")}</Button>
            <span className="text-xs text-ink-2">{tr("Click the map where the repeater will stand. The position stays in your browser.")}</span>
          </p>
        </div>
        <div aria-live="polite">
          {note ? <p className="text-sm text-ink-2">{note}</p> : far ? (
            <p className="border-l-2 border-serious pl-2 text-sm">{tr`This site is ${fmt(km, 0)} km from the centre of the region. Prefixes are only checked up to ${fmt(X.max_site_km, 0)} km, where the repeaters around are known.`}</p>
          ) : s && (
            <>
              <h3 className="type-title text-base">{tr("Suggested prefixes for this site")}</h3>
              <ul className="my-2 grid grid-cols-2 gap-2">{s.twoByte.slice(0, 4).map((p) => <li key={p.prefix}><Chip p={p} /></li>)}</ul>
              <p className="text-xs text-ink-2">{tr`Here, ${s.counts.free} of the 254 usable first bytes are free and ${s.counts.low} more carry a low risk. Each suggestion is 2 bytes: its first byte is also free, for the repeaters and apps still on 1-byte paths.`}</p>
              <OwnKey key={site.join()} report={report} X={X} site={site} s={s} />
            </>
          )}
        </div>
      </div>
      {s && (
        <details className="mt-3 border-t border-grid pt-2">
          <summary className="min-h-11 cursor-pointer py-2 text-sm font-semibold">{tr("All 256 first bytes at this site")}</summary>
          <PrefixGrid report={report} s={s} picked={picked} onPick={setPicked} />
          <div aria-live="polite" className="mt-2"><PrefixDetail report={report} entry={entry} /></div>
        </details>
      )}
      <h3 className="type-title mt-5 text-base">{tr("Give the repeater this prefix")}</h3>
      <ol className="mt-2 grid list-decimal gap-2.5 pl-5">
        <li><b className="block">{tr("Generate a key")}</b><span className="text-sm text-ink-2">{tr("Open the vanity key generator on config.meshcore.io, enter the prefix and let it search. Each extra character makes the search about 16 times longer.")}</span></li>
        <li><b className="block">{tr("Load it into the repeater")}</b><span className="text-sm text-ink-2">{tr("Apply it from that page over USB, or type “set prv.key” followed by the private key in the repeater’s command line, then reboot.")}</span></li>
        <li><b className="block">{tr("Check")}</b><span className="text-sm text-ink-2">{tr("The command “get public.key” must show a key starting with the prefix. Send an advert: the repeater appears here at the next update.")}</span></li>
      </ol>
      <p className="mt-3 border-l-2 border-serious pl-2 text-sm">{tr("A new key is a new identity. Change it before the repeater is in use: contacts and logins tied to the old key do not follow. Keep the private key to yourself.")}</p>
      <p className="mt-2 text-xs text-ink-2">
        {tr("Sources: MeshCore command reference and configuration tool.")}{" "}
        <a className="underline" href="https://docs.meshcore.io/cli_commands" target="_blank" rel="noopener noreferrer">docs.meshcore.io ↗</a>{" "}
        <a className="underline" href="https://config.meshcore.io/" target="_blank" rel="noopener noreferrer">config.meshcore.io ↗</a>
      </p>
    </section>
  );
}
