// How to join the mesh, from what the analysis measured: the radio profile the region's receptions
// use, how its repeaters are named, which prefixes are free and how far 2-byte path hashes have spread.
import { useState } from "react";
import { REPORT } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { useCalm } from "@/design/motion";
import { Term } from "@/design/Term";
import { Button } from "@/design/ui/button";
import { Section, ViewPage } from "@/design/ViewPage";
import { PrefixPanel } from "@/views/prefixes/Prefixes";

type Preset = { mhz: number | null; bw_khz: number; sf: number; cr: number; cr_share: number | null };
type Radio = { bw_khz: number; sf: number; cr: number; preset?: Preset };

// #BEmesh repeater settings (2026): EU/UK Narrow, 2-byte path hashes, 17 dBm, 10 % duty cycle,
// flood adverts every 47 h, no zero-hop advert, unscoped floods kept to 4 hops
const CLI = ["set radio 869.618,62.5,8,8", "set path.hash.mode 1", "set tx 17", "set dutycycle 10", "set loop.detect moderate",
  "set flood.advert.interval 47", "set advert.interval 0", "set flood.max.unscoped 4"].join("\n");

function CopyButton({ text, label, failed }: { text: string; label: string; failed: string }) {
  const [said, setSaid] = useState(label);
  const copy = async () => { try { await navigator.clipboard.writeText(text); setSaid(tr("Copied")); } catch { setSaid(failed); } };
  return <Button size="touch" onClick={copy}>{said}</Button>;
}

const link = "underline decoration-ink/30 underline-offset-2 hover:decoration-ink";

export function Join({ report = REPORT }: { report?: Report }) {
  const calm = useCalm();
  const R = report.meta.radio as Radio | undefined;
  const P: Preset | null = R ? R.preset || { mhz: null, bw_khz: R.bw_khz, sf: R.sf, cr: R.cr, cr_share: null } : null;
  const freq = P?.mhz ? `${fmt(P.mhz, 3)} MHz` : "—";
  const line = P ? `${freq} · ${fmt(P.bw_khz, 1)} kHz · SF${P.sf} · CR${P.cr}` : "—";
  const hasPrefixes = !!(report.prefixes as { ok?: boolean } | undefined)?.ok;

  const reg = report.nodes.filter((n) => n.region && n.status !== "retired");
  const named = reg.filter((n) => /^BE-[A-Z0-9]+-/i.test(n.name || ""));
  const example = (named.filter((n) => /^BE-BRU-/i.test(n.name || "")).sort((a, b) => Number(b.importance) - Number(a.importance))[0] || named[0])?.name;
  const hs = ((report.traffic as { hash_size_mix?: Record<string, number> } | undefined)?.hash_size_mix || {}) as Record<string, number>;
  const total = (hs["1"] || 0) + (hs["2"] || 0) + (hs["3"] || 0);
  const multi = total ? ((hs["2"] || 0) + (hs["3"] || 0)) / total : null;
  const [hashBefore, hashAfter] = tr("{0}: 1 or 2 bytes?").split("{0}");

  const toPrefix = () => {
    document.getElementById("join-prefix")?.scrollIntoView({ behavior: calm ? "auto" : "smooth" });
    document.getElementById("px-locate")?.focus({ preventScroll: true });
  };
  const steps: [string, React.ReactNode][] = [
    [tr("Get a radio"), <>{tr("A LoRa radio for the 868 MHz band that MeshCore supports. To chat from your phone, a small companion radio. To extend the mesh, a repeater installed outdoors and as high as possible.")}{" "}
      <a className={link} href="#map?reach=1">{tr("Check first whether a handheld works where you live")}</a></>],
    [tr("Install MeshCore"), <>{tr("Use the official web flasher, linked from the MeshCore documentation: the companion firmware for a phone, the repeater firmware for a fixed site.")}{" "}
      <a className={link} href="https://docs.meshcore.io/" target="_blank" rel="noopener noreferrer">docs.meshcore.io ↗</a></>],
    [tr("Set the radio"), tr`Enter the settings above (${line}) in the app or in the repeater settings.`],
    [tr("Choose a name"), named.length >= reg.length / 3 && example
      ? tr`${named.length} of the ${reg.length} repeaters in the region follow the BE-AREA-NAME pattern, for example ${example}. Following it makes your node easy to place.`
      : tr("Pick a name that says where the node is, so others can place it.")],
    [tr("Repeaters: pick a free prefix"), <>{tr("Before installing a repeater, give it a key whose first bytes no repeater nearby uses.")}
      {hasPrefixes && <>{" "}<button type="button" className={link} onClick={toPrefix}>{tr("Pick a prefix below")}</button></>}</>],
    [tr("Check that you are heard"), <>{tr("Send an advert. If an observer hears it, your node appears here at the next update (every 15 minutes): search for it with the magnifier (Ctrl+K).")}{" "}
      <a className={link} href="#heard">{tr("Or follow it live: Am I heard?")}</a></>],
  ];

  return (
    <ViewPage title={tr("Join")}>
      <Section title={tr("Radio settings used in the region")}>
        {P ? (
          <>
            <p className="mb-3 text-sm text-ink-2">{tr("Every radio of the mesh must use exactly these values, or it will hear nothing.")}</p>
            <dl className="grid grid-cols-[repeat(auto-fit,minmax(min(140px,100%),1fr))] gap-2.5">
              {([[tr("Frequency"), freq], [tr("Bandwidth"), `${fmt(P.bw_khz, 1)} kHz`], [tr("Spreading factor"), `SF${P.sf}`], [tr("Coding rate"), `CR${P.cr}`]] as const).map(([k, v]) => (
                <div key={k} className="rounded border border-grid bg-surface-2 px-3 py-2.5">
                  <dt className="text-xs text-ink-2">{k}</dt>
                  <dd className="type-title mt-0.5 text-xl tabular-nums">{v}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
              <CopyButton text={line} label={tr("Copy the settings")} failed={line} />
              {P.cr_share ? <span className="text-xs text-ink-2">{tr`Measured on ${pct(P.cr_share)} of the receptions in the window.`}</span> : null}
            </p>
          </>
        ) : <p className="text-sm text-ink-2">{tr("The radio settings are not in this snapshot yet.")}</p>}
      </Section>

      <Section title={tr("Join in six steps")}>
        <ol className="grid max-w-[80ch] list-decimal gap-2.5 pl-5">
          {steps.map(([title, body]) => <li key={title}><b className="block">{title}</b><span className="text-sm text-ink-2">{body}</span></li>)}
        </ol>
      </Section>

      <PrefixPanel report={report} />

      <Section title={<>{hashBefore}<Term id="path_hash">{tr("Path hashes")}</Term>{hashAfter}</>}>
        {multi !== null && (
          <p className="mb-2"><b className="type-title mr-1 text-2xl tabular-nums">{pct(multi)}</b> {tr("of the region’s floods already use 2- or 3-byte path hashes.")}</p>
        )}
        <ul className="grid max-w-[80ch] list-disc gap-1 pl-5 text-sm">
          <li>{tr("With 1 byte, many repeaters share the same address, so routes are ambiguous. 2 bytes remove almost all of the confusion.")}</li>
          <li>{tr("MeshCore 1.14 and later relay 2- and 3-byte path hashes; older repeaters drop those packets. Repeater owners: update first.")}</li>
          <li>{tr("The sender chooses the size. In the companion app, the preferred path hash size is in the experimental settings. On a repeater, the command set path.hash.mode 1 makes its own adverts use 2 bytes.")}</li>
        </ul>
        <p className="mt-2 text-xs text-ink-2">
          {tr("Source: MeshCore blog, “Path diagnostics improvements”, March 2026.")}{" "}
          <a className={link} href="https://blog.meshcore.io/2026/03/06/path-diagnostics-improvements" target="_blank" rel="noopener noreferrer">blog.meshcore.io ↗</a>
        </p>
      </Section>

      <Section title={tr("#BEmesh repeater settings")}>
        <p className="max-w-[80ch] text-sm text-ink-2">{tr("The settings the Belgian community agreed on in 2026 (#BEmesh, NodeNet.be, Radio-Actief). Type them in the repeater’s command line, then reboot it. Firmware 1.16 or later.")}</p>
        <pre className="my-3 overflow-x-auto rounded bg-surface-2 px-3 py-2 text-xs leading-relaxed select-all [font-family:var(--mono)]">{CLI}</pre>
        <CopyButton text={CLI} label={tr("Copy the commands")} failed={tr("Select the commands above to copy them")} />
        <p className="mt-3 max-w-[80ch] text-xs text-ink-2">{tr("Then give the repeater the region scope be, with its province below it (be-vwv, be-bru…), as the Radio-Actief guide explains. Each repeater’s detail shows what its packets reveal of these settings.")}</p>
        <h3 className="type-title mt-5 text-base">{tr("Community")}</h3>
        <ul className="mt-2 grid gap-1 text-sm">
          {[["https://radio-actief.be/meshcore/", "Radio-Actief #BEmesh ↗"], ["https://meshmap.radio-actief.be", tr("Node map and claims ↗")],
            ["https://meshconfigurator.radio-actief.be", tr("Configurator ↗")], ["https://nodenet.be/instellingen/repeater-instellingen/", tr("NodeNet repeater guide ↗")],
            ["https://meshpot.be/en/resources", tr("meshpot resources ↗")], ["https://analyzer.on8ar.eu", tr("ON8AR analyzer ↗")]].map(([href, label]) => (
            <li key={href}><a className={link} href={href} target="_blank" rel="noopener noreferrer">{label}</a></li>
          ))}
        </ul>
      </Section>
    </ViewPage>
  );
}
