// The search palette (old web/js/80-search.js) on cmdk: Ctrl+K (⌘K), / or the header button. Repeaters
// by name or key prefix, observers, views, and packets by hash once packets.json is in. It ranks as
// the old one did: a name or key that starts with the query first, the region's busiest repeaters first.
// Every word typed must be in the name, in any order.
import { useEffect, useState } from "react";
import { Command } from "cmdk";
import { Dialog } from "radix-ui";
import { Search as SearchIcon, X } from "lucide-react";
import { REPORT, HAS_AREAS, HAS_ASK, HAS_SUPPORT, MERLE } from "@/lib/page";
import { send } from "@/views/ask/session";
import { supportPage } from "@/views/support/threads";
import { nodePage, privacyPage } from "@/views/merle/panel";
import { tr } from "@/lib/i18n";
import { nodeOf, type Report } from "@/lib/report";
import { areaName, holds, plain, searchKey, stateOf, type Repeater } from "@/lib/relays";
import { clockTime, loadPackets, packetsLoaded, packetType } from "@/lib/packets";
import { EXPERT_ONLY, VIEW_IDS, useRoute, type ViewId } from "./route";
import { EXPERT_FAMILIES, SIMPLE_NAV, VIEWS, present } from "./views";

type Entry = { kind: "view" | "link" | "area" | "node" | "observer" | "packet"; id: string; name: string; sub?: string; rank?: number; /** Other words that find it. */ also?: string };

function entries(report: Report, mode: string): Entry[] {
  // views of the current mode first, under the names its navigation gives them; the others stay findable
  const nav = mode === "simple" ? SIMPLE_NAV.map((n) => ({ view: n.view, label: n.label() }))
    : EXPERT_FAMILIES.flatMap((f) => f.views).map((v) => ({ view: v, label: VIEWS[v].label() }));
  const seen = new Set<ViewId>();
  const views: Entry[] = [...nav, ...VIEW_IDS.map((v) => ({ view: v, label: VIEWS[v].label() }))]
    .filter((v) => present(v.view, HAS_AREAS) && !seen.has(v.view) && !!seen.add(v.view))
    .map((v, i) => ({ kind: "view", id: v.view, name: v.label,
      sub: i < nav.length || !EXPERT_ONLY.has(v.view) ? undefined : tr("View · Expert mode") }));
  const nodes = (report.nodes as Repeater[]).map((n): Entry => ({ kind: "node", id: n.pk, name: n.name,
    sub: `${stateOf(n).label} · ${n.pk.slice(0, 8)}${n.region ? "" : " · " + tr("outside the region")}`, rank: (n.region ? 2 : 1) + n.importance }));
  const observers = (report.observers || []).filter((o) => !nodeOf(o.id)).map((o): Entry => ({ kind: "observer", id: o.id, name: o.name || o.id.slice(0, 8),
    sub: tr("Observer") + " · " + o.id.slice(0, 8), rank: 0.5 }));
  const P = packetsLoaded();
  const packets = P?.packets ? P.packets.map((p): Entry => ({ kind: "packet", id: p.h, name: `${packetType(p.type)} · ${clockTime(p.t)}`, sub: tr("Packet") + " · " + p.h.slice(0, 12), rank: 0 })) : [];
  const areas = Object.keys(report.areas ?? {}).map((code): Entry => ({ kind: "area", id: code, name: areaName(code, report.areas), sub: tr("Its repeaters"), rank: 4 }));
  // the pages beside the dashboard, under the words people look for
  const links: Entry[] = [
    ...((report.meta.region as { node_page?: boolean }).node_page ? [{ kind: "link" as const, id: nodePage(), name: tr("My node"), sub: tr("Hide it, export or erase its data"), also: tr("hide delete erase remove export my node repeater data") }] : []),
    { kind: "link", id: privacyPage(), name: tr("Privacy"), sub: tr("What this site keeps, and your rights"), also: tr("personal data gdpr cookies legal notice") },
    ...(HAS_SUPPORT ? [{ kind: "link" as const, id: supportPage(), name: tr("Support"), sub: tr("A question, a mistake, a problem"), also: tr("contact help support email human message") }] : []),
  ];
  return [...views, ...links, ...areas, ...nodes, ...observers, ...packets];
}

function hits(all: Entry[], query: string) {
  const q = plain(query), key = searchKey(query.trim());
  const score = (e: Entry) => {
    if (!q) return e.kind === "view" ? 1 : 0;
    if (plain(e.name).startsWith(q) || (e.kind !== "link" && e.id.startsWith(key))) return 3 + (e.rank || 0);
    if (holds(e.name, q)) return 2 + (e.rank || 0);
    if (e.also && holds(`${e.name} ${e.also}`, q)) return 2.5;
    return 0;
  };
  return all.map((e) => [score(e), e] as const).filter(([v]) => v > 0).sort((a, b) => b[0] - a[0]).slice(0, 12).map(([, e]) => e);
}

const editable = (el: EventTarget | null) => el instanceof HTMLElement && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

export function Search({ report = REPORT }: { report?: Report }) {
  const { mode, navigate, openNode } = useRoute();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [, setArrived] = useState(0);
  const [chosen, setChosen] = useState<Entry | null>(null);

  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      const k = ev.key.toLowerCase() === "k" && (ev.ctrlKey || ev.metaKey);
      const slash = ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey && !editable(ev.target);
      if (!k && !slash) return;
      ev.preventDefault();
      setQuery("");
      setOpen(true);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  // a packet hash: the packet list is fetched on demand, then the search runs again
  useEffect(() => {
    if (open && !packetsLoaded() && /^[0-9a-f]{6,}$/.test(searchKey(query.trim()))) loadPackets().then(() => packetsLoaded() && setArrived((n) => n + 1));
  }, [open, query]);

  const found = open ? hits(entries(report, mode), query) : [];
  const key = (e: Entry) => `${e.kind}:${e.id}`;
  const choose = (e: Entry) => {
    setChosen(e);
    setOpen(false);
    if (e.kind === "view") navigate(e.id as ViewId);
    else if (e.kind === "link") location.assign(e.id);
    else if (e.kind === "area") navigate("repeaters", { area: e.id });
    else if (e.kind === "packet") navigate("packets", { h: e.id });
    else openNode(e.id);
  };

  return (
    <Dialog.Root open={open} onOpenChange={(o) => { setOpen(o); if (o) { setQuery(""); setChosen(null); } }}>
      <Dialog.Trigger aria-label={tr("Search a repeater or a view")} title={tr("Search (Ctrl+K)")} aria-keyshortcuts="Control+K"
        className="flex h-10 items-center gap-2 rounded px-2.5 text-sm text-on-slab hover:bg-white/10 max-lg:size-11 max-lg:justify-center sm:border sm:border-white/25">
        <SearchIcon size={16} aria-hidden />
        <span className="hidden lg:inline">{tr("Search")}</span>
        <kbd aria-hidden className="hidden rounded-sm border border-white/25 px-1 text-[10px] text-on-slab/70 lg:inline">{tr("Ctrl K")}</kbd>
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-50 bg-backdrop" />
        <Dialog.Content aria-describedby={undefined}
          // what was chosen takes the focus itself (a sheet, or a new view on its title): the button has it back only otherwise
          onCloseAutoFocus={(ev) => {
            if (!chosen) return;
            ev.preventDefault();
            if (document.activeElement === document.body) document.querySelector<HTMLElement>("#content h1[tabindex]")?.focus({ preventScroll: true });   // the view already open
          }}
          className="fixed inset-x-3 top-[10dvh] z-50 mx-auto max-w-xl rounded border border-ink bg-page text-ink">
          <Dialog.Title className="sr-only">{tr("Search")}</Dialog.Title>
          <Command label={tr("Search")} shouldFilter={false} loop>
            <div className="flex items-center border-b border-grid">
            <Command.Input value={query} onValueChange={setQuery} aria-label={tr("Search")} autoComplete="off" spellCheck={false}
              placeholder={tr("Repeater name, key prefix or view…")}
              className="h-12 min-w-0 flex-1 bg-transparent px-4 text-base text-ellipsis outline-none placeholder:text-ink-2" />
              <Dialog.Close aria-label={tr("Close")} className="hidden size-11 shrink-0 place-items-center rounded pointer-coarse:grid"><X size={18} aria-hidden /></Dialog.Close>
            </div>
            <Command.List label={tr("Results")} className="max-h-[50dvh] overflow-y-auto p-1.5">
              <Command.Empty className="px-3 py-2 text-ink-2">{tr("No results")}</Command.Empty>
              {found.map((e) => (
                <Command.Item key={key(e)} value={key(e)} onSelect={() => choose(e)}
                  className="flex min-h-11 cursor-pointer flex-col justify-center rounded px-3 py-1.5 data-[selected=true]:bg-surface-2">
                  <b className="font-semibold">{e.name}</b>
                  {e.sub && <span className="text-xs text-ink-2">{e.sub}</span>}
                </Command.Item>
              ))}
              {HAS_ASK && query.trim().length > 2 && (
                <Command.Item value="ask" onSelect={() => { setOpen(false); send(query); navigate("ask"); }}
                  className="flex min-h-11 cursor-pointer flex-col justify-center rounded px-3 py-1.5 data-[selected=true]:bg-surface-2">
                  <b className="font-semibold">{tr`Ask: ${query.trim()}`}</b>
                  <span className="text-xs text-ink-2">{tr`${MERLE} answers from this site’s figures`}</span>
                </Command.Item>
              )}
            </Command.List>
          </Command>
          <p className="border-t border-grid px-4 py-2 text-xs text-ink-2 pointer-coarse:hidden">{tr("↑ ↓ to choose · Enter to open · Esc to close")}</p>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
