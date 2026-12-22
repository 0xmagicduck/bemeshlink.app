// A small map inside a view (prefixes, planner, wardriving, packets): the mini-map engine for the
// view's lifetime, its inks kept in step with the theme, and a plain notice when it cannot be drawn.
import { useCallback, useRef, useState } from "react";
import { webglAvailable } from "@/lib/engines/atlas";
import { createMiniMap } from "@/lib/engines/minimap";
import { tr } from "@/lib/i18n";
import { cn } from "./cn";
import { LoadFailed } from "./LoadFailed";

type Ink = string;   // a theme property ("--s1") or a CSS colour
export type MiniFeature =
  | { type: "point"; lat: number; lon: number; id?: string; tip?: string; status?: string; pin?: { text: string; color?: Ink; square?: boolean };
    radius?: number; color?: Ink; weight?: number; opacity?: number; fill?: Ink; fillOpacity?: number }
  | { type: "line"; path: [number, number][]; color?: Ink; width?: number; opacity?: number; dash?: number[] }
  | { type: "box"; south: number; west: number; north: number; east: number; id?: string; tip?: string;
    fill?: Ink; fillOpacity?: number; color?: Ink; width?: number; opacity?: number; dash?: number[] };

/** What createMiniMap (lib/engines/minimap.js) returns. */
export interface MiniMapHandle {
  ready: Promise<void>;
  set(group: string, features: MiniFeature[]): void;
  image(kind: "coverage" | "terrain", data: unknown | null): Promise<void>;
  fit(points?: [number, number][], opts?: { maxZoom?: number }): void;
  center(lat: number, lon: number, minZoom?: number): void;
  setTheme(): Promise<void>;
  destroy(): void;
}

type Region = { lat: number; lon: number; radius_km: number; outline?: [number, number][][] };
type Options = { region: Region; onFeature?: (id: string) => void; onPoint?: (lat: number, lon: number) => void; className?: string };

/** [the map's box to render, its handle once built]. The region is read once, when the map is built. */
export function useMiniMap({ region, onFeature, onPoint, className }: Options) {
  const [map, setMap] = useState<MiniMapHandle | null>(null);
  const [available] = useState(webglAvailable);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => { setFailed(false); setAttempt((n) => n + 1); }, []);
  const live = useRef({ region, onFeature, onPoint });
  live.current = { region, onFeature, onPoint };

  const ref = useCallback((el: HTMLDivElement | null) => {
    if (!el || !available) return;
    const handle = createMiniMap(el, {
      region: live.current.region, onError: () => setFailed(true),
      onFeature: (id: string) => live.current.onFeature?.(id), onPoint: (lat: number, lon: number) => live.current.onPoint?.(lat, lon),
    }) as MiniMapHandle;
    setMap(handle);
    let theme = document.documentElement.dataset.theme;
    const watch = new MutationObserver(() => {
      if (document.documentElement.dataset.theme === theme) return;
      theme = document.documentElement.dataset.theme;
      handle.setTheme();
    });
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => { watch.disconnect(); handle.destroy(); setMap(null); };
  }, [available, attempt]);

  const box = (
    <div ref={ref} className={cn("atlas-stage relative isolate min-h-64 overflow-hidden rounded border border-[var(--rule-2)]", className)}>
      {(!available || failed) && (
        <div className="absolute inset-x-3 top-3 z-10 max-w-md border border-ink bg-surface px-3 py-2 text-sm">
          {available ? <LoadFailed retry={retry}>{tr("The map library did not load.")}</LoadFailed>
            : <p role="status">{tr("This browser cannot draw the map (WebGL is off).")}</p>}
        </div>
      )}
    </div>
  );
  return [box, map] as const;
}
