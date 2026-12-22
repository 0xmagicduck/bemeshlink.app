import { Component, Suspense, useEffect, useRef, type ReactNode } from "react";
import { tr } from "@/lib/i18n";
import { AnimatePresence, LazyMotion, MotionConfig, domAnimation, m } from "motion/react";
import { HAS_AREAS, SHELL, useReportVersion, useSections } from "@/lib/page";
import { nameOf, nodeOf } from "@/lib/report";
import { stateOf, type Repeater } from "@/lib/relays";
import { TooltipProvider } from "@/design/ui/tooltip";
import { DUR, EASE, useCalm } from "@/design/motion";
import { RouteProvider, surfaceOf, useRoute } from "./route";
import { Shell } from "./Shell";
import { VIEWS, viewComponent, waitsForSections } from "./views";
import { SectionsNote } from "@/design/SectionsNote";
import { ViewPage } from "@/design/ViewPage";
import { AtlasStage } from "@/views/map/Atlas";
import { NodeSheet } from "@/views/node/NodeSheet";
import { Home } from "@/views/home/Home";
import { Heard } from "@/views/heard/Heard";
import { Ask } from "@/views/ask/Ask";
import { bootLive } from "@/views/wardrive/live";
import { enterView, startLive } from "./live";

const HOME_TITLE = document.title;   // render.py's, with the region

// one broken view must not blank the page: the shell and its navigation stay usable
class ViewBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <p role="alert" className="pointer-events-auto m-4 max-w-md border border-ink bg-surface px-3 py-2 text-sm">
        {tr("This view could not be drawn.")} <a href="#overview" className="underline">{tr("Back to the map")}</a>
      </p>
    );
  }
}

// the page's first view keeps the browser's focus; after that a new view takes it on its title, so
// a keyboard or screen reader user lands on what the link opened instead of the top of the page
function FocusTitle({ skip }: { skip: boolean }) {
  const mark = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (skip) return;
    const title = mark.current?.parentElement?.querySelector("h1");
    if (!title) return;
    if (!title.hasAttribute("tabindex")) title.setAttribute("tabindex", "-1");
    title.focus({ preventScroll: true });
  }, []);
  return <span ref={mark} hidden />;
}

// the tab, the history and a bookmark name what is open
function useTitle() {
  const { view, mode, node } = useRoute();
  const version = useReportVersion();
  useEffect(() => {
    const n = node ? nodeOf(node) : undefined;
    document.title = node ? [nameOf(node), n && stateOf(n as Repeater).label, SHELL.brand].filter(Boolean).join(" · ")
      : view === "overview" && mode === "simple" ? HOME_TITLE : `${VIEWS[view].label()} · ${SHELL.brand}`;
  }, [view, mode, node, version]);
}

function Workspace() {
  const { view, mode } = useRoute();
  useTitle();
  const View = viewComponent(view, mode);
  const sheet = surfaceOf(view, mode) === "sheet";
  // a newer report redraws a view from scratch; the home keeps its figures (they glide to the new
  // values), « Am I heard? » keeps listening and Ask keeps the question being typed
  const version = useReportVersion();
  const keep = View === Home || View === Heard || View === Ask;
  const calm = useCalm();   // reduced motion: views change at once, no fade either
  const key = `${view}:${mode}`;
  const first = useRef(key);
  if (first.current !== key) first.current = "";
  const sections = useSections();
  const waiting = sections !== "ready" && waitsForSections(view, mode);
  useEffect(() => enterView(keep), [key, keep]);
  // the wardriving session's clock runs from page load, wherever the reader is
  useEffect(() => { if (sections === "ready") bootLive(); }, [sections]);
  return (
    <div className="relative min-h-[calc(100dvh-3.5rem-var(--notice,0px))]">
      <AtlasStage>
        <AnimatePresence mode="popLayout" initial={false}>
          <m.div key={key} className={sheet ? "relative z-10 min-h-full bg-page" : "pointer-events-none relative z-10 lg:absolute lg:inset-0"}
            initial={calm ? false : { opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={calm ? undefined : { opacity: 0 }}
            transition={{ duration: calm ? 0 : DUR.base, ease: EASE }}>
            <FocusTitle key={String(waiting)} skip={first.current === key} />
            <ViewBoundary key={keep ? 0 : version}>
              {waiting ? <ViewPage title={VIEWS[view].label()}><SectionsNote /></ViewPage> : <Suspense fallback={null}>{View && <View />}</Suspense>}
            </ViewBoundary>
          </m.div>
        </AnimatePresence>
        <NodeSheet />
      </AtlasStage>
    </div>
  );
}

export function App() {
  useEffect(() => { startLive(); }, []);
  return (
    <LazyMotion features={domAnimation} strict><MotionConfig reducedMotion="user">
      <TooltipProvider>
        <RouteProvider hasAreas={HAS_AREAS}>
          <Shell shell={SHELL} hasAreas={HAS_AREAS}><Workspace /></Shell>
        </RouteProvider>
      </TooltipProvider>
    </MotionConfig></LazyMotion>
  );
}
