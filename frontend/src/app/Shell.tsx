// The frame around every view: the black band (mark, freshness, mode, languages, theme, menu), the
// view rail on a desk; on a phone a bottom bar of four views and "More", whose sheet holds the rest.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { DropdownMenu } from "radix-ui";
import { AnimatePresence, m } from "motion/react";
import { Check, Ellipsis, SunMoon, X } from "lucide-react";
import { locale, tr } from "@/lib/i18n";
import { ago, duration } from "@/lib/format";
import { nameOf, type Shell as ShellData } from "@/lib/report";
import { statusAt } from "@/lib/relays";
import { HAS_ASK, HAS_SUPPORT, useReport } from "@/lib/page";
import { Bubble } from "@/views/merle/Bubble";
import { setHidden, useHidden } from "@/views/ask/session";
import { freshness, lastReception, liveBadge } from "@/lib/logic/live.js";
import { cn } from "@/design/cn";
import { Segmented } from "@/design/ui/toggle-group";
import { Button } from "@/design/ui/button";
import { Sheet } from "@/design/ui/sheet";
import { StatusMark } from "@/design/StatusMark";
import { DUR, EASE, slideFrom, useCalm } from "@/design/motion";
import { ChirpFrame, ChirpMark } from "./Brand";
import { hashFor, useRoute, type ViewId } from "./route";
import { EXPERT_FAMILIES, PHONE_BAR, SIMPLE_NAV, VIEWS, present } from "./views";
import { Search } from "./Search";
import { notify, useNotice } from "./notice";
import { usePwa } from "./pwa";
import { page, showHeld, useHeld, useLive, useOutdated } from "./live";

type Props = { shell: ShellData; hasAreas?: boolean; children: React.ReactNode };

function useTheme() {
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme === "light" ? "light" : "dark");
  const flip = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    document.querySelector('meta[name="theme-color"]:not([data-fixed])')?.setAttribute("content", next === "light" ? "#e3e7e9" : "#000000");
    try { localStorage.setItem("mi-theme", next); } catch { /* private mode */ }
    setTheme(next);
  };
  return [theme, flip] as const;
}

let markAt: DOMRect | undefined;
/** The yellow edge of the view in use: it slides from the entry it leaves. */
function NavMark() {
  const mark = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const el = mark.current!;
    slideFrom(el, markAt);
    return () => { markAt = el.getBoundingClientRect(); };
  }, []);
  return <span ref={mark} className="absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-sun" />;
}

function NavLink({ view, label, onGo }: { view: ViewId; label: string; onGo?(): void }) {
  const route = useRoute();
  const active = route.view === view;
  const Icon = VIEWS[view].icon;
  return (
    <a href={hashFor(view)} aria-current={active ? "page" : undefined}
      onClick={(e) => { e.preventDefault(); onGo?.(); if (!active || route.node) route.navigate(view); }}
      className={cn(
        "relative flex min-h-10 items-center gap-3 rounded px-3 text-sm font-medium transition-colors duration-150 max-lg:min-h-11",
        active ? "bg-slab text-on-slab" : "text-ink-2 hover:bg-surface-2 hover:text-ink")}>
      {active && !onGo && <NavMark />}
      <Icon size={17} strokeWidth={1.75} aria-hidden className="shrink-0" />
      <span className="min-w-0 leading-tight">{label}</span>
    </a>
  );
}

const TAB = "flex min-h-12 min-w-0 flex-col items-center justify-center gap-0.5 rounded text-2xs font-medium text-ink-2 aria-[current=page]:font-bold aria-[current=page]:text-ink";
const TAB_ICON = "grid h-6 w-11 place-items-center rounded transition-colors duration-150";

/** The phone's bottom bar: four views and "More", lit when the open view is one of its sheet's. */
function PhoneBar({ onMore, moreOpen }: { onMore(): void; moreOpen: boolean }) {
  const route = useRoute();
  const inBar = PHONE_BAR.some((n) => n.view === route.view);
  return (
    <nav aria-label={tr("Main destinations")}
      className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 border-t border-ink bg-page px-1 pt-1 pb-[max(4px,env(safe-area-inset-bottom))] lg:hidden">
      {PHONE_BAR.map(({ view, label }) => {
        const Icon = VIEWS[view].icon, active = route.view === view;
        return (
          <a key={view} href={hashFor(view)} aria-current={active ? "page" : undefined} className={TAB}
            onClick={(e) => { e.preventDefault(); if (!active || route.node) route.navigate(view); }}>
            <span className={cn(TAB_ICON, active && "bg-sun text-on-sun")}><Icon size={20} strokeWidth={1.75} aria-hidden /></span>
            <span className="max-w-full truncate">{label()}</span>
          </a>
        );
      })}
      <button type="button" aria-haspopup="dialog" aria-expanded={moreOpen} aria-current={inBar ? undefined : "page"} onClick={onMore} className={TAB}>
        <span className={cn(TAB_ICON, !inBar && "bg-sun text-on-sun")}><Ellipsis size={20} aria-hidden /></span>
        <span>{tr("More")}</span>
      </button>
    </nav>
  );
}

function Rail({ hasAreas }: { hasAreas: boolean }) {
  const { mode } = useRoute();
  const keep = (view: ViewId) => present(view, hasAreas);
  return (
    <nav aria-label={tr("Dashboard views")} className="flex flex-col gap-1 p-3">
      {mode === "simple"
        ? SIMPLE_NAV.filter((n) => keep(n.view)).map((n) => <NavLink key={n.view} view={n.view} label={n.label()} />)
        : EXPERT_FAMILIES.map((family) => (
          <div key={family.views[0]} className="mb-3">
            <p className="type-title px-3 pb-1 pt-2 text-xs text-ink-2">{family.label()}</p>
            <div className="flex flex-col gap-0.5">
              {family.views.filter(keep).map((v) => <NavLink key={v} view={v} label={VIEWS[v].label()} />)}
            </div>
          </div>
        ))}
    </nav>
  );
}

/** Where the menu leads, on a desk (Menu) as on a phone (More): the guides, the network's own links, then the data. */
const menuLinks = (shell: ShellData) => [
  { href: "#join", label: tr("Join the mesh") },
  { href: "#help", label: tr("Help and glossary") },
  { href: "#method", label: tr("Method") },
  ...(HAS_SUPPORT ? [{ href: "#support", label: tr("Write to a person") }] : []),
  { href: shell.networkLink.href, label: shell.networkLink.label },
  ...shell.links,
];
const dataLinks = (shell: ShellData) => [
  { href: shell.apiPage, label: "API" }, { href: `${shell.apiPage}#mcp`, label: tr("Install MCP") },
  { href: "report.json", label: tr("Download report JSON"), download: true },
];

function Menu({ shell, onWatched }: { shell: ShellData; onWatched(): void }) {
  const item = "flex min-h-10 items-center rounded px-3 text-sm outline-none data-[highlighted]:bg-surface-2";
  const [pwa, app] = usePwa(), hidden = useHidden();
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger className="grid size-10 place-items-center rounded text-on-slab hover:bg-white/10" aria-label={tr("More")}>
        <Ellipsis size={18} aria-hidden />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={8}
          className="z-50 min-w-60 rounded border border-ink bg-page p-1.5 text-ink">
          {pwa.install && <DropdownMenu.Item className={item} onSelect={() => app.install()}>{tr("Install the app")}</DropdownMenu.Item>}
          {pwa.alerts && (
            <>
              <DropdownMenu.CheckboxItem className={cn(item, "gap-2")} checked={pwa.enabled} disabled={pwa.busy}
                onCheckedChange={() => app.toggleAlerts()}>
                {tr("Alerts")}<DropdownMenu.ItemIndicator className="ml-auto"><Check size={16} aria-hidden /></DropdownMenu.ItemIndicator>
              </DropdownMenu.CheckboxItem>
              <DropdownMenu.Item className={item} onSelect={onWatched}>{tr("My alerts")}</DropdownMenu.Item>
            </>
          )}
          {(pwa.install || pwa.alerts) && <DropdownMenu.Separator className="my-1 h-px bg-grid" />}
          {hidden && <DropdownMenu.Item className={item} onSelect={() => setHidden(false)}>{tr("Show the chat bubble")}</DropdownMenu.Item>}
          {menuLinks(shell).map((l) => <DropdownMenu.Item key={l.href} asChild className={item}><a href={l.href}>{l.label}</a></DropdownMenu.Item>)}
          <DropdownMenu.Separator className="my-1 h-px bg-grid" />
          {dataLinks(shell).map(({ label, ...l }) => <DropdownMenu.Item key={l.href} asChild className={item}><a {...l}>{label}</a></DropdownMenu.Item>)}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/** The phone's "More": every view the bar does not hold, then the display choices and the menu's links. */
function More({ shell, hasAreas, open, onOpenChange, onWatched, theme, flipTheme }: {
  shell: ShellData; hasAreas: boolean; open: boolean; onOpenChange(open: boolean): void; onWatched(): void; theme: string; flipTheme(): void;
}) {
  const route = useRoute();
  const [pwa, app] = usePwa(), hidden = useHidden();
  const close = () => onOpenChange(false);
  const rest = (v: ViewId) => present(v, hasAreas) && !PHONE_BAR.some((n) => n.view === v);
  const groups = route.mode === "simple" ? [{ label: null, items: SIMPLE_NAV.filter((n) => rest(n.view)) }]
    : EXPERT_FAMILIES.map((f) => ({ label: f.label(), items: f.views.filter(rest).map((view) => ({ view, label: VIEWS[view].label })) }));
  const head = "type-title mb-1 text-xs text-ink-2", row = "flex min-h-11 items-center text-sm underline decoration-ink/25 underline-offset-4";
  return (
    <Sheet open={open} onOpenChange={onOpenChange} side="bottom" title={tr("More")}>
      <nav aria-label={tr("Dashboard views")} className="grid gap-4">
        {groups.map((g, i) => (
          <div key={i}>
            {g.label && <p className={head}>{g.label}</p>}
            <div className="grid grid-cols-2 gap-1">{g.items.map((n) => <NavLink key={n.view} view={n.view} label={n.label()} onGo={close} />)}</div>
          </div>
        ))}
      </nav>
      <div className="mt-5 grid gap-3 border-t border-ink pt-4 text-sm md:hidden">
        <div className="flex items-center justify-between gap-3"><span>{tr("Display mode")}</span>
          <ModeSwitch tone="page" /></div>
        <div className="flex items-center justify-between gap-3"><span>{tr("Theme")}</span>
          <Segmented label={tr("Theme")} value={theme} onChange={flipTheme} options={[{ value: "light", label: tr("Light") }, { value: "dark", label: tr("Dark") }]} /></div>
        <div className="flex items-center justify-between gap-3"><span>{tr("Language")}</span>
          <span className="flex gap-1">{shell.languages.map((l) => (
            <a key={l.code} href={l.href + location.hash} hrefLang={l.code} lang={l.code} className="grid min-h-11 place-items-center rounded border border-axis px-3 font-semibold hover:bg-surface-2">{l.label}</a>
          ))}</span></div>
        {(pwa.install || pwa.alerts) && (
          <div className="flex flex-wrap gap-2">
            {pwa.install && <Button onClick={() => app.install()}>{tr("Install the app")}</Button>}
            {pwa.alerts && <Button aria-pressed={pwa.enabled} disabled={pwa.busy} onClick={() => app.toggleAlerts()}>{tr("Alerts")}{pwa.enabled && <Check size={16} aria-hidden />}</Button>}
            {pwa.alerts && <Button onClick={() => { close(); onWatched(); }}>{tr("My alerts")}</Button>}
          </div>
        )}
        {hidden && <Button className="justify-self-start" onClick={() => { setHidden(false); close(); }}>{tr("Show the chat bubble")}</Button>}
        <ul className="grid grid-cols-2 gap-x-4 border-t border-grid pt-2">
          {[...menuLinks(shell).filter((l) => l.href !== "#join" && l.href !== "#help"), ...dataLinks(shell)].map(({ label, ...l }) => (
            <li key={l.href}><a {...l} onClick={close} className={row}>{label}</a></li>
          ))}
        </ul>
      </div>
    </Sheet>
  );
}

function ModeSwitch({ tone }: { tone: "slab" | "page" }) {
  const route = useRoute();
  return (
    <Segmented tone={tone} label={tr("Display mode")} value={route.mode} onChange={(m) => route.setMode(m as "simple" | "expert")}
      options={[{ value: "simple", label: tr("Simple"), title: tr("Plain language, the essentials") },
        { value: "expert", label: tr("Expert"), title: tr("Every measurement and model") }]} />
  );
}

/** What waits for the reader's word: newer code, else a newer analysis held while they use the view (app/live.ts). */
function Waiting() {
  const held = useHeld(), outdated = useOutdated();
  if (!outdated && held === null) return null;
  const at = held === null ? "" : new Date(held * 1000).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
  return (
    <div className={BAR}>
      <span className="flex-1">{outdated ? tr("A new version of this page is ready.") : tr`New analysis of ${at}`}</span>
      <button className="h-9 rounded bg-sun px-3 font-semibold text-on-sun" onClick={outdated ? () => page.reload() : showHeld}>
        {outdated ? tr("Reload") : tr("Show")}
      </button>
    </div>
  );
}

const BAR = "fixed inset-x-4 bottom-[calc(5rem+var(--bubble,0px))] z-[60] pointer-events-auto mx-auto flex max-w-lg items-center gap-3 rounded bg-slab py-2 pl-4 pr-2 text-sm text-on-slab lg:bottom-6";

/** One message at a time at the foot of the page: the Expert switch or what an action did; gone after 9 s. */
function Notice() {
  const route = useRoute();
  const text = useNotice();
  const expert = route.notice === "expert-switched";
  const dismiss = useRef(route.dismissNotice);
  dismiss.current = route.dismissNotice;
  const close = () => { dismiss.current(); notify(null); };
  useEffect(() => {
    if (!text && !expert) return;
    const timer = setTimeout(close, 9000);
    return () => clearTimeout(timer);
  }, [text, expert]);
  // the region stands before the message does: a modal panel opened meanwhile (Merle on a phone) then leaves it to screen readers
  return (
    <div role="status" aria-live="polite">
    {!text && !expert && <Waiting />}
    <AnimatePresence>
      {(text || expert) && (
        <m.div key={text || "expert"} initial={{ y: 16, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 16, opacity: 0 }}
          transition={{ duration: DUR.base, ease: EASE }}
          className={BAR}>
          <span className="flex-1">{text || tr("This view is part of Expert mode, now switched on.")}</span>
          {!text && (
            <button className="h-9 rounded bg-sun px-3 font-semibold text-on-sun" onClick={() => route.setMode("simple")}>
              {tr("Back to Simple mode")}
            </button>
          )}
          <button className="grid size-9 place-items-center rounded hover:bg-white/10" aria-label={tr("Close")} onClick={close}>
            <X size={16} aria-hidden />
          </button>
        </m.div>
      )}
    </AnimatePresence>
    </div>
  );
}

/** The watched repeaters with their latest state, and a way to stop each watch (old "My alerts" dialog). */
function Watched({ open, onOpenChange }: { open: boolean; onOpenChange(open: boolean): void }) {
  const [pwa, app] = usePwa();
  useEffect(() => { if (open) app.loadStates(); }, [open, app]);
  return (
    <Sheet open={open} onOpenChange={onOpenChange} title={tr("My alerts")}>
      {pwa.watch.length ? (
        <ul className="grid gap-1 text-sm">
          {pwa.watch.map((pk: string) => {
            const state = pwa.states[pk]?.[0] ?? statusAt(pk);
            return (
              <li key={pk} className="flex min-h-11 items-center gap-3 border-b border-grid">
                {state && <StatusMark status={state} />}
                <a href={"#node=" + encodeURIComponent(pk)} onClick={() => onOpenChange(false)} className="min-w-0 flex-1 truncate underline decoration-ink/30 underline-offset-2">{nameOf(pk)}</a>
                <button type="button" className="h-10 rounded border border-axis px-3 font-semibold hover:bg-surface-2"
                  aria-label={tr`Stop alerts for ${nameOf(pk)}`} onClick={() => app.toggleWatch(pk)}>{tr("Remove")}</button>
              </li>
            );
          })}
        </ul>
      ) : <p className="text-sm text-ink-2">{tr("No repeater watched yet. Open a repeater and choose “Alert me if it goes down”.")}</p>}
    </Sheet>
  );
}

const DOT = { none: "bg-slab-critical", delayed: "bg-slab-critical", awaiting: "bg-slab-warning", current: "bg-slab-good" } as const;

/** How old the snapshot is. Every figure of the page is the analysis's: live packets say the feed works,
 *  they do not make the figures newer, so they come back apart (lastPacket). */
function useFreshness() {
  const report = useReport();
  const live = useLive();
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now() / 1000), 15000);
    return () => clearInterval(timer);
  }, []);
  const gen = lastReception(report.meta) as number | null;
  return { analysed: gen === null ? null : report.meta.generated, lastPacket: live.latest || null, now, live,
    ...freshness(gen, (report.meta.counts as { observations?: number } | undefined)?.observations, now) };
}

function Freshness({ shell, state }: { shell: ShellData; state: ReturnType<typeof useFreshness> }) {
  const calm = useCalm();
  const label = { none: tr("No receptions"), delayed: tr("Data delayed"), awaiting: tr("Awaiting new data"), current: tr("Data current") }[state.kind as "none"];
  const date = state.analysed !== null ? new Date(state.analysed * 1000) : null;
  const packet = state.lastPacket !== null ? new Date(state.lastPacket * 1000) : null;
  return (
    <div className="ml-1 flex min-w-0 items-center gap-3 text-xs">
      {liveBadge(state.live, state.now) && (
        <a href="#packets?part=live" className="hidden items-center gap-1.5 rounded px-1.5 py-1 font-semibold text-on-slab hover:bg-white/10 sm:flex">
          <span className="size-2 rounded-full bg-slab-good" aria-hidden />{tr("Live")}
        </a>
      )}
      <p className="flex items-center gap-2 text-on-slab/70">
        <span aria-live="polite" className="flex items-center gap-1.5 text-on-slab">
          {/* its colour is the analysis's age; it blinks once for each live reception */}
          <m.span key={calm ? 0 : state.lastPacket ?? 0} className={cn("size-2 shrink-0 rounded-full", DOT[state.kind as "none"])} aria-hidden
            initial={calm ? false : { scale: 1.8 }} animate={{ scale: 1 }} transition={{ duration: DUR.slow, ease: EASE }} />
          <span className="sr-only xl:not-sr-only">{label}</span>
        </span>
        {/* a phone has no room for the date: how old the analysis is says the same */}
        {date && <span className="whitespace-nowrap tabular-nums max-[359px]:hidden lg:hidden">{duration(state.now - date.getTime() / 1000)}</span>}
        <span className="hidden lg:inline">
          {tr("Analysis of")}{" "}
          <time dateTime={date?.toISOString() ?? shell.generatedIso} title={date?.toISOString()} className="text-on-slab">
            {date ? date.toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" }) : shell.generated}
          </time>
          {packet && <span className="hidden xl:inline"> · {tr("Last packet")}{" "}
            <time dateTime={packet.toISOString()} className="text-on-slab">{packet.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" })}</time></span>}
        </span>
      </p>
    </div>
  );
}

/** The notice's height, as --notice: the map and the page are as tall as what is left of the screen. */
function measureNotice(el: HTMLElement | null) {
  if (!el) return;
  const root = document.documentElement.style, watch = new ResizeObserver(() => root.setProperty("--notice", `${el.offsetHeight}px`));
  watch.observe(el);
  return () => { watch.disconnect(); root.removeProperty("--notice"); };
}

export function Shell({ shell, hasAreas = true, children }: Props) {
  const [theme, flipTheme] = useTheme();
  const [watched, setWatched] = useState(false), [more, setMore] = useState(false);
  const fresh = useFreshness();
  return (
    <div className="grid min-h-dvh grid-rows-[auto_1fr] lg:grid-cols-[15rem_1fr]">
      <a href="#content" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-[60] focus:rounded focus:bg-sun focus:px-3 focus:py-2 focus:text-on-sun">
        {tr("Skip to content")}
      </a>
      <header className="col-span-full flex h-14 items-center gap-2 bg-slab pl-3 pr-2 text-on-slab sm:gap-3 sm:pl-4">
        <a href={hashFor("overview")} className="flex min-h-11 items-center gap-2.5 rounded pr-2" aria-label={shell.brand}>
          <ChirpMark size={28} />
          <span className="flex flex-col">
            <strong className="type-place text-base leading-none max-sm:text-sm">{shell.brand}</strong>
            <ChirpFrame className="mt-1 hidden h-2 w-full text-sun sm:block" />
          </span>
        </a>
        <Freshness shell={shell} state={fresh} />
        <div className="flex-1" />
        <Search />
        {(HAS_ASK || HAS_SUPPORT) && <Bubble />}
        <div className="flex items-center gap-2 max-md:hidden">
          <ModeSwitch tone="slab" />
          <div className="flex items-center">
            {shell.languages.map((l) => (
              <a key={l.code} href={l.href + location.hash} hrefLang={l.code} lang={l.code} aria-label={`${l.code.toUpperCase()} – ${l.label}`}
                className="grid h-10 min-w-10 place-items-center rounded px-2 text-xs font-semibold text-on-slab/80 hover:bg-white/10 hover:text-on-slab">
                {l.code.toUpperCase()}
              </a>
            ))}
          </div>
          <button type="button" onClick={flipTheme} aria-label={theme === "dark" ? tr("Light theme") : tr("Dark theme")}
            title={tr("Toggle light and dark theme")} className="grid size-10 place-items-center rounded hover:bg-white/10">
            <SunMoon size={18} aria-hidden />
          </button>
          <Menu shell={shell} onWatched={() => setWatched(true)} />
        </div>
      </header>

      <aside className="hidden border-r border-grid bg-page lg:block">
        <div className="sticky top-0 max-h-[calc(100dvh-3.5rem)] overflow-y-auto"><Rail hasAreas={hasAreas} /></div>
      </aside>

      <main id="content" tabIndex={-1} className="relative min-w-0 pb-[calc(4rem+var(--bubble,0px))] outline-none lg:pb-0">
        {fresh.stale && (
          <p ref={measureNotice} role="status" className="relative z-20 border-b border-ink bg-page px-4 py-2 text-sm lg:px-8">
            {fresh.kind === "none" ? tr("The analysis window contains no receptions.")
              : tr`The latest reception is ${ago(fresh.hours)} old. This dashboard reflects the mesh as it was then.`}
            {liveBadge(fresh.live, fresh.now) && " " + tr("Only the live packets are current.")}
          </p>
        )}
        {children}
      </main>

      <PhoneBar onMore={() => setMore(true)} moreOpen={more} />
      <More shell={shell} hasAreas={hasAreas} open={more} onOpenChange={setMore} onWatched={() => setWatched(true)} theme={theme} flipTheme={flipTheme} />
      <Notice />
      <Watched open={watched} onOpenChange={setWatched} />
    </div>
  );
}
