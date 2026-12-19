import { useEffect, useRef, type RefObject } from "react";
import { createRelief } from "@/lib/engines/relief";
import { placeName, type Report } from "@/lib/report";

export interface ReliefHandle {
  zoom(delta: number): { closer: boolean; farther: boolean };
  recenter(): { closer: boolean; farther: boolean };
  setPaused(on: boolean): void;
  destroy(): void;
}

/** The radio relief over the atlas (home, Relief stage); the engine lives as long as this does. */
export function Relief({ report, paused, onNode, handle, onLimits }: {
  report: Report; paused: boolean; onNode: (pk: string) => void; handle: RefObject<ReliefHandle | null>;
  onLimits: (limits: { closer: boolean; farther: boolean }) => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const live = useRef({ paused, onNode });
  live.current = { paused, onNode };
  useEffect(() => {
    const relief = createRelief(host.current!, {
      report, paused: live.current.paused, regionName: placeName(report.meta.region), onNode: (pk: string) => live.current.onNode(pk),
    }) as ReliefHandle | null;
    handle.current = relief;
    if (relief) onLimits(relief.zoom(0));
    return () => { relief?.destroy(); handle.current = null; };
  }, [report, handle, onLimits]);
  useEffect(() => handle.current?.setPaused(paused), [paused, handle]);
  return <div ref={host} className="relief absolute inset-0 z-[1] bg-page" />;
}
