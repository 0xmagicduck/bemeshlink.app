// The map ground: one atlas engine for the app's lifetime, under every view (hidden behind sheet
// views), flat or raised in 3D as the reader picks. Views reach it through useAtlas(): camera, motion, focus and filter, and projectNode for animations that start on a node.
import { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createAtlas, layerOn, webglAvailable } from "@/lib/engines/atlas";
import { REPORT, usePart, useReportVersion, useSections } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { LoadFailed } from "@/design/LoadFailed";
import { surfaceOf, useRoute } from "@/app/route";
import { useCalm } from "@/design/motion";
import { Minus, Pause, Play, Plus, RotateCcw, Rotate3d, Trees } from "lucide-react";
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
  setDepth(on: boolean): Promise<false | void>;
  /** The scenery of the map in 3D: woods, houses, weather, aircraft. */
  setLiving(on: boolean): void;
  turn(): void;
  refresh(report: unknown): Promise<void>;
  setTheme(): Promise<void>;
  project(pk: string): { x: number; y: number } | null;
  destroy(): void;
}

interface AtlasApi {
  stage: Stage;
  setStage(stage: Stage): void;
  paused: boolean;
  setPaused(on: boolean): void;
  living: boolean;
  setLiving(on: boolean): void;
  closer(): void;
  farther(): void;
  recenter(): void;
  turn(): void;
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

/** In 3D until the reader decides: on a wide screen that has the power for it, for a reader who does not mind movement. */
const raisedAtFirst = () => innerWidth >= 1024 && (navigator.hardwareConcurrency || 2) >= 4 && !matchMedia("(prefers-reduced-motion: reduce)").matches
  && !(navigator as { connection?: { saveData?: boolean } }).connection?.saveData;

const stored = (key: string) => { try { return localStorage.getItem(key); } catch { return null; } };
const store = (key: string, value: string) => { try { localStorage.setItem(key, value); } catch { /* private mode */ } };

export function AtlasStage({ children }: { children?: ReactNode }) {
  const { view, mode, params, openNode } = useRoute();
  const atlasView = surfaceOf(view, mode) === "map" ? (view === "overview" ? "home" : view) : null;
  const [available] = useState(webglAvailable);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);   // each retry builds a new engine
  const [canRaise] = useState(() => webglAvailable(true));
  const [stage, setStageState] = useState<Stage>(() => (stored("mi-stage") as Stage | null) ?? (raisedAtFirst() ? "relief" : "plan"));
  const [paused, setPausedState] = useState(() => stored("mi-motion") === "paused");
  const [living, setLivingState] = useState(() => stored("mi-scenery") !== "off");
  const [near, setNear] = useState(false);   // close enough for ripples (lib/engines/atlas.js)
  const [codes, setCodes] = useState<Record<string, string> | null>(null);   // the hour replayed, for the key
  const ground = useRef<HTMLDivElement>(null);
  const engine = useRef<AtlasHandle | null>(null);
  const onPoint = useRef<((lat: number, lon: number) => void) | null>(null);
  const onArea = useRef<((code: string) => void) | null>(null);
  const live = useRef({ openNode, paused, living });
  live.current = { openNode, paused, living };

  // layout effects, so the engine exists and shows the new view before that view's own effects call it:
  // a view may highlight() or at() as it mounts
  useLayoutEffect(() => {
    if (!available || !ground.current) return;
    const atlas = createAtlas(ground.current, {
      report: REPORT, paused: live.current.paused, living: live.current.living, onNode: (pk: string) => live.current.openNode(pk),
      onPoint: (lat: number, lon: number) => onPoint.current?.(lat, lon), onNear: setNear, onAt: setCodes, onArea: (code: string) => onArea.current?.(code), onError: () => setFailed(true),
    }) as AtlasHandle;
    engine.current = atlas;
    return () => { atlas.destroy(); engine.current = null; setCodes(null); };
  }, [available, attempt]);
  const retry = useCallback(() => { setFailed(false); setAttempt((n) => n + 1); }, []);

  // the inks follow the theme
  useEffect(() => {
    let current = document.documentElement.dataset.theme;
    const watch = new MutationObserver(() => {
      const next = document.documentElement.dataset.theme;
      if (next === current) return;
      current = next;
      engine.current?.setTheme();
    });
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => watch.disconnect();
  }, []);

  useEffect(() => { engine.current?.setPaused(paused); }, [paused]);
  useEffect(() => { engine.current?.setLiving(living); }, [living]);
  // the provinces as one figure ("between provinces") are read flat
  const figure = atlasView === "incidents" && params.tab === "between", raised = stage === "relief" && canRaise && !figure;
  // the 3D engine did not load: say "Plan", which is what is drawn, without forgetting what the reader prefers
  useEffect(() => { engine.current?.setDepth(raised)?.then((done) => { if (done === false) setStageState("plan"); }); }, [raised, attempt]);

  // a newer report from the live feed: the atlas redraws its layers
  const version = useReportVersion();
  const sections = useSections();   // the elevation layer draws the planner's terrain, which arrives later
  const drawn = (key: string) => !!atlasView && layerOn(key, { view: atlasView, mode, params });
  const grid = usePart(drawn("cov") ? "grid" : undefined), terrain = usePart(drawn("relief") ? "reach" : undefined);
  useEffect(() => { if (version) engine.current?.refresh(REPORT); }, [version]);

  const calm = useCalm();

  useLayoutEffect(() => {
    const e = engine.current;
    if (!e) return;
    if (atlasView) e.show({ view: atlasView, mode, params });
    else e.hide();
  }, [atlasView, mode, params, attempt, sections, grid, terrain]);
  const setStage = useCallback((next: Stage) => { store("mi-stage", next); setStageState(next); }, []);
  const setPaused = useCallback((on: boolean) => { store("mi-motion", on ? "paused" : "on"); setPausedState(on); }, []);
  const setLiving = useCallback((on: boolean) => { store("mi-scenery", on ? "on" : "off"); setLivingState(on); }, []);

  const api = useMemo<AtlasApi>(() => ({
    stage, setStage, paused, setPaused, living, setLiving, onPoint, onArea,
    closer: () => engine.current?.zoomIn(),
    farther: () => engine.current?.zoomOut(),
    recenter: () => engine.current?.fit(),
    turn: () => engine.current?.turn(),
    atlas: () => engine.current,
    projectNode: (pk) => {
      const at = engine.current?.project(pk), box = ground.current?.getBoundingClientRect();
      return at && box ? { x: box.left + at.x, y: box.top + at.y } : null;
    },
  }), [stage, setStage, paused, setPaused, living, setLiving]);

  return (
    <AtlasContext.Provider value={api}>
      <div ref={ground} aria-hidden={atlasView ? undefined : true}
        className={cn("atlas-stage absolute inset-x-0 top-0 z-0 h-[calc(100dvh-3.5rem-var(--notice,0px))] max-lg:top-[var(--atlas-top)] max-lg:h-[var(--atlas-h)]",
          atlasView ? drawn("cov") ? "max-lg:[--atlas-key:4.25rem]" : "max-lg:[--atlas-key:2.75rem]" : "invisible")}>
        {(!available || failed) && atlasView && (
          <div className="absolute inset-x-4 top-4 z-10 max-w-md lg:left-auto border border-ink bg-surface px-3 py-2 text-sm">
            {available ? <LoadFailed retry={retry}>{tr("The map library did not load.")}</LoadFailed>
              : <p role="status">{tr("This browser cannot draw the map (WebGL is off).")}</p>}
          </div>
        )}
        {available && !failed && atlasView && (
          <>
            <AtlasLegend report={REPORT} state={{ view: atlasView, mode, params }} ripples={!calm && near && !raised} raised={raised} codes={codes} />
            <div className={cn("absolute top-3 right-3 z-[4] flex flex-row-reverse items-start gap-2", atlasView === "map" && "lg:flex-col lg:items-end")}>
              <AtlasTools api={api} raised={raised} moves={!calm && (near || raised)} />
              {canRaise && !figure && <Segmented label={tr("Map style")} value={stage} onChange={(v) => setStage(v as Stage)}
                className="bg-[var(--paper)]" options={[{ value: "plan", label: tr("Plan") }, { value: "relief", label: tr("3D") }]} />}
            </div>
          </>
        )}
      </div>
      {children}
    </AtlasContext.Provider>
  );
}

const TOOL = "grid size-11 max-[389px]:w-9 lg:size-9 place-items-center text-ink hover:bg-[var(--paper-2)] focus-visible:-outline-offset-3";

/** Zoom, reset and the one pause control for every animation on the map ground. */
function AtlasTools({ api, raised, moves }: { api: AtlasApi; raised: boolean; moves: boolean }) {
  const still = api.paused;
  const motionLabel = still ? tr("Play animation") : tr("Pause animation");
  return (
    <div role="group" aria-label={tr("Map controls")}
      className="grid divide-y divide-[var(--rule)] overflow-hidden rounded border border-[var(--rule-2)] bg-[var(--paper)] max-lg:grid-flow-col max-lg:divide-x max-lg:divide-y-0 [@media(max-height:760px)]:grid-flow-col [@media(max-height:760px)]:divide-x [@media(max-height:760px)]:divide-y-0">
      <button type="button" className={TOOL} aria-label={tr("Zoom in")} title={tr("Zoom in")} onClick={api.closer}><Plus className="size-4" aria-hidden /></button>
      <button type="button" className={TOOL} aria-label={tr("Zoom out")} title={tr("Zoom out")} onClick={api.farther}><Minus className="size-4" aria-hidden /></button>
      <button type="button" className={TOOL} aria-label={tr("Reset view")} title={tr("Reset view")} onClick={api.recenter}><RotateCcw className="size-4" aria-hidden /></button>
      {raised && <button type="button" className={TOOL} aria-label={tr("Turn the map")} title={tr("Turn the map")} onClick={api.turn}><Rotate3d className="size-4" aria-hidden /></button>}
      {raised && <button type="button" className={cn(TOOL, !api.living && "opacity-50")} aria-label={tr("Scenery")} title={tr("Scenery")} aria-pressed={api.living} onClick={() => api.setLiving(!api.living)}><Trees className="size-4" aria-hidden /></button>}
      {moves && (
        <button type="button" className={TOOL} aria-label={motionLabel} title={motionLabel} aria-pressed={still} onClick={() => api.setPaused(!still)}>
          {still ? <Play className="size-4" aria-hidden /> : <Pause className="size-4" aria-hidden />}
        </button>
      )}
    </div>
  );
}
