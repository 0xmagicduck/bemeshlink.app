// How to join the mesh, from what the analysis measured: the radio profile the region's receptions
// use, how its repeaters are named, which prefixes are free and how far 2-byte path hashes have spread.
import { useEffect, useState } from "react";
import { REPORT } from "@/lib/page";
import { fmt, pct } from "@/lib/format";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Term } from "@/design/Term";
import { Button } from "@/design/ui/button";
import { Section, ViewPage } from "@/design/ViewPage";
import { PrefixPanel } from "@/views/prefixes/Prefixes";
import { Film } from "./Film";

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
  const { params } = useRoute();
  useEffect(() => { const id = { repeater: "bemesh-settings", prefix: "join-prefix" }[params.part ?? ""]; if (id) document.getElementById(id)?.scrollIntoView?.(); }, [params.part]);
  const R = report.meta.radio as Radio | undefined;
  const P: Preset | null = R ? R.preset || { mhz: null, bw_khz: R.bw_khz, sf: R.sf, cr: R.cr, cr_share: null } : null;
  const freq = P?.mhz ? `${fmt(P.mhz, 3)} MHz` : "—";
  const line = P ? `${freq} · ${fmt(P.bw_khz, 1)} kHz · SF${P.sf} · CR${P.cr}` : "—";

  const reg = report.nodes.filter((n) => n.region && n.status !== "retired");
  const named = reg.filter((n) => /^BE-[A-Z0-9]+-/i.test(n.name || ""));
  const example = (named.filter((n) => /^BE-BRU-/i.test(n.name || "")).sort((a, b) => Number(b.importance) - Number(a.importance))[0] || named[0])?.name;
  const hs = ((report.traffic as { hash_size_mix?: Record<string, number> } | undefined)?.hash_size_mix || {}) as Record<string, number>;
  const total = (hs["1"] || 0) + (hs["2"] || 0) + (hs["3"] || 0);
  const multi = total ? ((hs["2"] || 0) + (hs["3"] || 0)) / total : null;
  const [hashBefore, hashAfter] = tr("{0}: 1 or 2 bytes?").split("{0}");

  const step = (n: number, title: string, body: React.ReactNode) => (
    <li className="grid grid-cols-[2rem_minmax(0,1fr)] gap-x-2 border-t border-ink pt-4 first:border-t-0 first:pt-0 sm:grid-cols-[3rem_minmax(0,1fr)]">
      <b aria-hidden className="type-place text-2xl leading-none">{n}</b>
      <div className="max-w-[70ch] min-w-0"><h2 className="type-title mb-2 text-lg">{title}</h2>{body}</div>
    </li>
  );

  return (
    <ViewPage title={tr("Join")} lede={tr("Three steps, from the box to your first message.")}>
      <section aria-labelledby="what-is">
        <div className="max-w-[70ch]">
          <h2 id="what-is" className="type-title mb-2 text-lg">{tr("What is MeshCore?")}</h2>
          <p className="text-base text-pretty">{tr("MeshCore lets people write to each other by radio, without internet, a phone plan or a mobile mast. A small radio paired with your phone sends the message; repeaters on roofs pass it on, from one to the next, until it arrives.")}</p>
          <p className="mt-2 text-sm text-ink-2">{tr("It is free, needs no licence, and works because volunteers put up the repeaters. It carries short texts, not calls, photos or the web.")}</p>
        </div>
        <Film />
      </section>
      <ol className="grid gap-8">
        {step(1, tr("Get a radio"), <>
          <dl className="grid gap-3 text-sm sm:grid-cols-2 sm:gap-6">
            <div><dt className="font-semibold">{tr("To send messages")}</dt><dd className="mt-1 text-ink-2">{tr("A small LoRa radio for 868 MHz that MeshCore supports. It pairs with the app on your phone: this is where to start.")}</dd></div>
            <div><dt className="font-semibold">{tr("To extend the mesh")}</dt><dd className="mt-1 text-ink-2">{tr("A repeater, outdoors and as high as possible. It passes on everyone’s messages, day and night.")}</dd></div>
          </dl>
          <p className="mt-4"><Button size="touch" asChild className="h-auto min-h-11 whitespace-normal py-2 text-left"><a href="#map?reach=1">{tr("Check that the mesh reaches you")}</a></Button></p>
        </>)}
        {step(2, tr("Set it up"), <>
          <p className="text-sm">{tr("Install MeshCore from its web flasher: the companion firmware for a phone, the repeater firmware for a fixed site.")}{" "}
            <a className={link} href="https://docs.meshcore.io/" target="_blank" rel="noopener noreferrer">docs.meshcore.io ↗</a></p>
          <h3 className="mt-4 mb-2 text-sm font-semibold">{tr("Then enter these four settings")}</h3>
          {P ? (
            <>
              <dl aria-label={tr("Radio settings used in the region")} className="grid grid-cols-2 gap-x-4 border-y border-grid sm:grid-cols-[1.4fr_1fr_1fr_1fr]">
                {([[tr("Frequency"), freq], [tr("Bandwidth"), `${fmt(P.bw_khz, 1)} kHz`], [tr("Spreading factor"), `SF${P.sf}`], [tr("Coding rate"), `CR${P.cr}`]] as const).map(([k, v]) => (
                  <div key={k} className="flex flex-col justify-between py-2.5 pr-3">
                    <dt className="text-xs text-ink-2">{k}</dt>
                    <dd className="type-title mt-0.5 text-lg whitespace-nowrap tabular-nums max-[22rem]:text-base">{v}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1">
                <CopyButton text={line} label={tr("Copy the settings")} failed={line} />
                <span className="text-xs text-ink-2">{tr("Frequency, bandwidth and spreading factor must match exactly, or the radio hears nothing.")}{P.cr_share ? " " + tr`Measured on ${pct(P.cr_share)} of the receptions in the window.` : ""}</span>
              </p>
            </>
          ) : <p className="text-sm text-ink-2">{tr("The radio settings are not in this snapshot yet.")}</p>}
          <p className="mt-4 text-sm text-ink-2">{named.length >= reg.length / 3 && example
            ? tr`Name a repeater BE-AREA-NAME, like ${example}: ${named.length} of the ${reg.length} repeaters in the region do, and others can place it.`
            : tr("Pick a name that says where the node is, so others can place it.")}</p>
        </>)}
        {step(3, tr("Check that you are heard"), <>
          <p className="text-sm">{tr("Send an advert from the app: it announces your radio to the others. This site shows who hears it, and how well.")}</p>
          <p className="mt-4"><Button variant="solid" size="touch" asChild><a href="#heard">{tr("Am I heard?")}</a></Button></p>
        </>)}
      </ol>

      <h2 className="type-place mt-4 border-t border-ink pt-6 text-xl">{tr("If you install a repeater")}</h2>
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

      <Section id="bemesh-settings" title={tr("#BEmesh repeater settings")}>
        <p className="max-w-[80ch] text-sm text-ink-2">{tr("The settings the Belgian community agreed on in 2026 (#BEmesh, NodeNet.be, Radio-Actief). Type them in the repeater’s command line, then reboot it. Firmware 1.16 or later.")}</p>
        <pre className="my-3 overflow-x-auto rounded bg-surface-2 px-3 py-2 text-xs leading-relaxed select-all font-mono">{CLI}</pre>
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
