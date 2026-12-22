// The map ground: one atlas engine for the app's lifetime, under every view (hidden behind sheet
// views), and the radio relief over it on home when the reader picks it. Views reach both through
// useAtlas(): camera, motion, focus and filter, and projectNode for animations that start on a node.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createAtlas, webglAvailable } from "@/lib/engines/atlas";
import { REPORT, useReportVersion, useSections } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { LoadFailed } from "@/design/LoadFailed";
import { surfaceOf, useRoute } from "@/app/route";
import { useCalm } from "@/design/motion";
import { Minus, Pause, Play, Plus, RotateCcw } from "lucide-react";
import { Relief, type ReliefHandle } from "./Relief";
import { AtlasLegend } from "./AtlasLegend";
import { Segmented } from "@/design/ui/toggle-group";

type Stage = "plan" | "relief";
type Reach = { point: [number, number]; p: number; label: string; best: { p: number; lat: number; lon: number }[] } | null;

export type AreaFill = { /** 1 to 4 on the score's earths, 0 when nobody measured. */ step: number; name: string; text: string; at: [number, number]; from: boolean };

export interface AtlasHandle {
  ready: Promise<void>;
  show(state: { view: string; mode: string; params: Record<string, string> }): void;
  hide(): void;
  focus(pk: string | null): void;
  filter(pks: Set<string> | null): void;
  /** Rings repeaters over a veiled map and brings them in view (fit: false leaves the camera); null lets go. */
  highlight(pks: Iterable<string> | null, opts?: { fit?: boolean }): void;
  /** A repeater with what its failure cuts off (report.resilience.impact); null lets go. */
  cut(pk: string | null): void;
  /** The provinces as one figure over the map; null lets go. */
  areas(fills: Record<string, AreaFill> | null): void;
  /** Replays an hour: pk → the letter of history.json ("U", "Q", "L", "D", "I", "R"; "l", "d" for an outage already over a day old); null is now. Another view starts from the present. */
  at(codes: Record<string, string> | null): void;
  hover(pk: string | null): void;
  center(lat: number, lon: number, zoom: number): void;
  reach(r: Reach): void;
  fit(animate?: boolean): void;
  zoomIn(): void;
  zoomOut(): void;
  setPaused(on: boolean): void;
  refresh(report: unknown): Promise<void>;
  setTheme(): Promise<void>;
  project(pk: string): { x: number; y: number } | null;
  destroy(): void;
}

interface AtlasApi {
  stage: Stage;
  setStage(stage: Stage): void;
  /** Whether the relief can be drawn at all (it needs the coverage grid). */
  canRelief: boolean;
  paused: boolean;
  setPaused(on: boolean): void;
  closer(): void;
  farther(): void;
  recenter(): void;
  limits: { closer: boolean; farther: boolean };
  /** The engine, for focus, filter, hover, center and reach; null until built or without WebGL. */
  atlas(): AtlasHandle | null;
  /** A repeater's point in the viewport, or null when the map does not show it. */
  projectNode(pk: string): { x: number; y: number } | null;
  /** Called with the point clicked on an empty part of the map view. */
  onPoint: { current: ((lat: number, lon: number) => void) | null };
  /** Called with the province clicked while areas() fills them. */
  onArea: { current: ((code: string) => void) | null };
}

const AtlasContext = createContext<AtlasApi | null>(null);
export const useAtlas = () => useContext(AtlasContext);

const stored = (key: string) => { try { return localStorage.getItem(key); } catch { return null; } };
const store = (key: string, value: string) => { try { localStorage.setItem(key, value); } catch { /* private mode */ } };

export function AtlasStage({ children }: { children?: ReactNode }) {
  const { view, mode, params, openNode } = useRoute();
  const atlasView = surfaceOf(view, mode) === "map" ? (view === "overview" ? "home" : view) : null;
  const [available] = useState(webglAvailable);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);   // each retry builds a new engine
  const canRelief = !!(REPORT as { coverage?: { ok?: boolean } }).coverage?.ok;
  const [stage, setStageState] = useState<Stage>(() => (canRelief && stored("mi-stage") === "relief" ? "relief" : "plan"));
  const [paused, setPausedState] = useState(() => stored("mi-motion") === "paused");
  const [near, setNear] = useState(false);   // close enough for ripples (lib/engines/atlas.js)
  const [codes, setCodes] = useState<Record<string, string> | null>(null);   // the hour replayed, for the key
  const [limits, setLimits] = useState({ closer: true, farther: true });
  const [theme, setTheme] = useState(() => document.documentElement.dataset.theme);
  const ground = useRef<HTMLDivElement>(null);
  const engine = useRef<AtlasHandle | null>(null);
  const relief = useRef<ReliefHandle | null>(null);
  const onPoint = useRef<((lat: number, lon: number) => void) | null>(null);
  const onArea = useRef<((code: string) => void) | null>(null);
  const live = useRef({ openNode, paused });
  live.current = { openNode, paused };

  // layout effects, so the engine exists and shows the new view before that view's own effects call it:
  // a view may highlight() or at() as it mounts
  useLayoutEffect(() => {
    if (!available || !ground.current) return;
    const atlas = createAtlas(ground.current, {
      report: REPORT, paused: live.current.paused, onNode: (pk: string) => live.current.openNode(pk),
      onPoint: (lat: number, lon: number) => onPoint.current?.(lat, lon), onNear: setNear, onAt: setCodes, onArea: (code: string) => onArea.current?.(code), onError: () => setFailed(true),
    }) as AtlasHandle;
    engine.current = atlas;
    return () => { atlas.destroy(); engine.current = null; setCodes(null); };
  }, [available, attempt]);
  const retry = useCallback(() => { setFailed(false); setAttempt((n) => n + 1); }, []);

  // the inks follow the theme: the atlas restyles, the relief is drawn again (keyed below)
  useEffect(() => {
    let current = document.documentElement.dataset.theme;
    const watch = new MutationObserver(() => {
      const next = document.documentElement.dataset.theme;
      if (next === current) return;
      current = next;
      engine.current?.setTheme();
      setTheme(next);
    });
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => watch.disconnect();
  }, []);

  useEffect(() => { engine.current?.setPaused(paused); }, [paused]);

  // a newer report from the live feed: the atlas redraws its layers, the relief is drawn again (keyed below)
  const version = useReportVersion();
  const sections = useSections();   // the elevation layer draws the planner's terrain, which arrives later
  useEffect(() => { if (version) engine.current?.refresh(REPORT); }, [version]);

  const calm = useCalm();
  const reliefShown = atlasView === "home" && stage === "relief" && canRelief;

  // the relief covers the plan map: hide it so it stops drawing underneath
  useLayoutEffect(() => {
    const e = engine.current;
    if (!e) return;
    if (atlasView && !reliefShown) e.show({ view: atlasView, mode, params });
    else e.hide();
  }, [atlasView, reliefShown, mode, params, attempt, sections]);
  const setStage = useCallback((next: Stage) => { store("mi-stage", next); setStageState(next); }, []);
  const setPaused = useCallback((on: boolean) => { store("mi-motion", on ? "paused" : "on"); setPausedState(on); }, []);

  const api = useMemo<AtlasApi>(() => ({
    stage, setStage, canRelief, paused, setPaused, onPoint, onArea,
    limits: reliefShown ? limits : { closer: true, farther: true },
    closer: () => (reliefShown ? relief.current && setLimits(relief.current.zoom(0.3)) : engine.current?.zoomIn()),
    farther: () => (reliefShown ? relief.current && setLimits(relief.current.zoom(-0.3)) : engine.current?.zoomOut()),
    recenter: () => (reliefShown ? relief.current && setLimits(relief.current.recenter()) : engine.current?.fit()),
    atlas: () => engine.current,
    projectNode: (pk) => {
      const at = engine.current?.project(pk), box = ground.current?.getBoundingClientRect();
      return at && box ? { x: box.left + at.x, y: box.top + at.y } : null;
    },
  }), [stage, setStage, canRelief, paused, setPaused, limits, reliefShown]);

  return (
    <AtlasContext.Provider value={api}>
      <div ref={ground} aria-hidden={atlasView ? undefined : true}
        className={cn("atlas-stage absolute inset-x-0 top-0 z-0 h-[calc(100dvh-3.5rem-var(--notice,0px))] max-lg:top-[var(--atlas-top)] max-lg:h-[var(--atlas-h)]",
          atlasView && !reliefShown && "max-lg:[--atlas-key:2.75rem]", !atlasView && "invisible", reliefShown && "is-relief")}>
        {(!available || failed) && atlasView && (
          <div className="absolute inset-x-4 top-4 z-10 max-w-md lg:left-auto border border-ink bg-surface px-3 py-2 text-sm">
            {available ? <LoadFailed retry={retry}>{tr("The map library did not load.")}</LoadFailed>
              : <p role="status">{tr("This browser cannot draw the map (WebGL is off).")}</p>}
          </div>
        )}
        {reliefShown && <Relief key={`${theme}:${version}`} report={REPORT} paused={paused} onNode={openNode} handle={relief} onLimits={setLimits} />}
        {available && !failed && atlasView && (
          <>
            {!reliefShown && <AtlasLegend report={REPORT} state={{ view: atlasView, mode, params }} ripples={!calm && near} codes={codes} />}
            <div className="absolute top-3 right-3 z-[4] flex flex-col items-end gap-2 max-lg:flex-row-reverse max-lg:items-start">
              <AtlasTools api={api} moves={!calm && (near || reliefShown)} />
              {atlasView === "home" && canRelief && (
                <Segmented label={tr("Map style")} value={stage} onChange={(v) => setStage(v as Stage)}
                  className="bg-[var(--paper)]" options={[{ value: "plan", label: tr("Plan") }, { value: "relief", label: tr("Relief") }]} />
              )}
            </div>
            {reliefShown && (
              <p className="pointer-events-none absolute inset-x-0 bottom-[calc(var(--atlas-foot,0px)+0.75rem)] z-[2] text-center text-xs text-ink-2 max-lg:hidden">
                {tr("Drag to turn the relief. Tap a mast to open its repeater.")}
              </p>
            )}
          </>
        )}
      </div>
      {children}
    </AtlasContext.Provider>
  );
}

const TOOL = "grid size-11 lg:size-9 place-items-center text-ink hover:bg-[var(--paper-2)] disabled:cursor-default disabled:opacity-40 focus-visible:-outline-offset-3";

/** Zoom, reset and the one pause control for every animation on the map ground. */
function AtlasTools({ api, moves }: { api: AtlasApi; moves: boolean }) {
  const still = api.paused;
  const motionLabel = still ? tr("Play animation") : tr("Pause animation");
  return (
    <div role="group" aria-label={tr("Map controls")}
      className="grid divide-y divide-[var(--rule)] overflow-hidden rounded border border-[var(--rule-2)] bg-[var(--paper)] max-lg:grid-flow-col max-lg:divide-x max-lg:divide-y-0">
      <button type="button" className={TOOL} aria-label={tr("Zoom in")} title={tr("Zoom in")} disabled={!api.limits.closer} onClick={api.closer}><Plus className="size-4" aria-hidden /></button>
      <button type="button" className={TOOL} aria-label={tr("Zoom out")} title={tr("Zoom out")} disabled={!api.limits.farther} onClick={api.farther}><Minus className="size-4" aria-hidden /></button>
      <button type="button" className={TOOL} aria-label={tr("Reset view")} title={tr("Reset view")} onClick={api.recenter}><RotateCcw className="size-4" aria-hidden /></button>
      {moves && (
        <button type="button" className={TOOL} aria-label={motionLabel} title={motionLabel} aria-pressed={still} onClick={() => api.setPaused(!still)}>
          {still ? <Play className="size-4" aria-hidden /> : <Pause className="size-4" aria-hidden />}
        </button>
      )}
    </div>
  );
}
