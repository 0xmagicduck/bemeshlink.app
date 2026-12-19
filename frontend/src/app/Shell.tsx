// The frame around every view: the black band (mark, freshness, mode, languages, theme, menu), the
// view rail on a desk, a bottom bar (Simple) or a scrolling strip (Expert) on a phone.
import { useState } from "react";
import { DropdownMenu } from "radix-ui";
import { AnimatePresence, motion } from "motion/react";
import { Ellipsis, SunMoon, X } from "lucide-react";
import { tr } from "@/lib/i18n";
import type { Shell as ShellData } from "@/lib/report";
import { cn } from "@/design/cn";
import { Segmented } from "@/design/ui/toggle-group";
import { DUR, EASE } from "@/design/motion";
import { ChirpFrame, ChirpMark } from "./Brand";
import { hashFor, useRoute, type ViewId } from "./route";
import { EXPERT_FAMILIES, PHONE_BAR, SIMPLE_NAV, VIEWS } from "./views";
import { Search } from "./Search";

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

function NavLink({ view, label, compact = false }: { view: ViewId; label: string; compact?: boolean }) {
  const route = useRoute();
  const active = route.view === view;
  const Icon = VIEWS[view].icon;
  return (
    <a href={hashFor(view)} aria-current={active ? "page" : undefined}
      onClick={(e) => { e.preventDefault(); if (!active || route.node) route.navigate(view); }}
      className={cn(
        "relative flex items-center gap-3 rounded text-sm font-medium transition-colors duration-150",
        compact ? "min-h-11 flex-col justify-center gap-0.5 px-1 text-[11px]" : "min-h-10 px-3",
        active ? "bg-slab text-on-slab" : "text-ink-2 hover:bg-surface-2 hover:text-ink")}>
      {active && !compact && <motion.span layoutId="nav-mark" className="absolute inset-y-1.5 left-0 w-[3px] rounded-full bg-sun"
        transition={{ duration: DUR.base, ease: EASE }} />}
      <Icon size={compact ? 20 : 17} strokeWidth={1.75} aria-hidden />
      <span className={cn(!compact && "truncate")}>{label}</span>
    </a>
  );
}

function Rail({ hasAreas }: { hasAreas: boolean }) {
  const { mode } = useRoute();
  const keep = (view: ViewId) => view !== "regions" || hasAreas;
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

function Menu({ shell }: { shell: ShellData }) {
  const item = "flex min-h-10 items-center rounded px-3 text-sm outline-none data-[highlighted]:bg-surface-2";
  const links = [
    { href: "#join", label: tr("Join the mesh") },
    { href: "#help", label: tr("Help and glossary") },
    { href: "#method", label: tr("Method") },
    { href: shell.networkLink.href, label: shell.networkLink.label },
    ...shell.links,
  ];
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger className="grid size-10 place-items-center rounded text-on-slab hover:bg-white/10" aria-label={tr("More")}>
        <Ellipsis size={18} aria-hidden />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={8}
          className="z-50 min-w-60 rounded border border-ink bg-page p-1.5 text-ink">
          {links.map((l) => <DropdownMenu.Item key={l.href} asChild className={item}><a href={l.href}>{l.label}</a></DropdownMenu.Item>)}
          <DropdownMenu.Separator className="my-1 h-px bg-grid" />
          <DropdownMenu.Item asChild className={item}><a href={shell.apiPage}>API</a></DropdownMenu.Item>
          <DropdownMenu.Item asChild className={item}><a href={`${shell.apiPage}#mcp`}>{tr("Install MCP")}</a></DropdownMenu.Item>
          <DropdownMenu.Item asChild className={item}><a href="report.json" download>{tr("Download report JSON")}</a></DropdownMenu.Item>
          <DropdownMenu.Separator className="my-1 h-px bg-grid" />
          {shell.languages.map((l) => (
            <DropdownMenu.Item key={l.code} asChild className={item}>
              <a href={l.href + location.hash} hrefLang={l.code} lang={l.code}>{l.label}</a>
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

function Notice() {
  const route = useRoute();
  return (
    <AnimatePresence>
      {route.notice && (
        <motion.div role="status" initial={{ y: 16, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 16, opacity: 0 }}
          transition={{ duration: DUR.base, ease: EASE }}
          className="fixed inset-x-4 bottom-20 z-50 mx-auto flex max-w-lg items-center gap-3 rounded bg-slab py-2 pl-4 pr-2 text-sm text-on-slab lg:bottom-6">
          <span className="flex-1">{tr("This view is part of Expert mode, now switched on.")}</span>
          <button className="h-9 rounded bg-sun px-3 font-semibold text-on-sun" onClick={() => route.setMode("simple")}>
            {tr("Back to Simple mode")}
          </button>
          <button className="grid size-9 place-items-center rounded hover:bg-white/10" aria-label={tr("Close")} onClick={route.dismissNotice}>
            <X size={16} aria-hidden />
          </button>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export function Shell({ shell, hasAreas = true, children }: Props) {
  const route = useRoute();
  const [theme, flipTheme] = useTheme();
  return (
    <div className="grid min-h-dvh grid-rows-[auto_1fr] lg:grid-cols-[15rem_1fr]">
      <a href="#content" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-[60] focus:rounded focus:bg-sun focus:px-3 focus:py-2 focus:text-on-sun">
        {tr("Skip to content")}
      </a>
      <header className="col-span-full flex h-14 items-center gap-2 bg-slab pl-3 pr-2 text-on-slab sm:gap-3 sm:pl-4">
        <a href={hashFor("overview")} className="flex items-center gap-2.5 rounded pr-2" aria-label={shell.brand}>
          <ChirpMark size={28} />
          <span className="hidden flex-col sm:flex">
            <strong className="type-place text-base leading-none">{shell.brand}</strong>
            <ChirpFrame className="mt-1 hidden h-2 w-full text-sun sm:block" />
          </span>
        </a>
        <p className="ml-2 hidden text-xs text-on-slab/70 md:block">
          {tr("Last packet")} <time dateTime={shell.generatedIso} className="text-on-slab">{shell.generated}</time>
        </p>
        <div className="flex-1" />
        <Search />
        <Segmented tone="slab" label={tr("Display mode")} value={route.mode} onChange={(m) => route.setMode(m as "simple" | "expert")}
          options={[{ value: "simple", label: tr("Simple"), title: tr("Plain language, the essentials") },
            { value: "expert", label: tr("Expert"), title: tr("Every measurement and model") }]} />
        <div className="hidden items-center sm:flex">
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
        <Menu shell={shell} />
      </header>

      <aside className="hidden border-r border-grid bg-page lg:block">
        <div className="sticky top-0 max-h-[calc(100dvh-3.5rem)] overflow-y-auto"><Rail hasAreas={hasAreas} /></div>
      </aside>

      <main id="content" tabIndex={-1} className={cn("relative min-w-0 outline-none", route.mode === "simple" && "pb-16 lg:pb-0")}>
        {route.mode === "expert" && (
          <nav aria-label={tr("Expert views")} className="flex gap-1 overflow-x-auto border-b border-grid bg-page px-2 py-1.5 lg:hidden">
            {EXPERT_FAMILIES.flatMap((f) => f.views).filter((v) => v !== "regions" || hasAreas).map((v) => (
              <a key={v} href={hashFor(v)} aria-current={route.view === v ? "page" : undefined}
                ref={(el) => { if (el && route.view === v) el.scrollIntoView?.({ block: "nearest", inline: "nearest" }); }}
                onClick={(e) => { e.preventDefault(); route.navigate(v); }}
                className={cn("shrink-0 rounded px-3 py-2 text-xs font-semibold",
                  route.view === v ? "bg-slab text-on-slab" : "text-ink-2 hover:bg-surface-2")}>
                {VIEWS[v].label()}
              </a>
            ))}
          </nav>
        )}
        {children}
      </main>

      {route.mode === "simple" && (
        <nav aria-label={tr("Main destinations")}
          className="fixed inset-x-0 bottom-0 z-30 grid grid-cols-5 gap-1 border-t border-grid bg-page px-1 pt-1 pb-[max(4px,env(safe-area-inset-bottom))] lg:hidden">
          {PHONE_BAR.map((n) => <NavLink key={n.view} view={n.view} label={n.label()} compact />)}
        </nav>
      )}
      <Notice />
    </div>
  );
}
