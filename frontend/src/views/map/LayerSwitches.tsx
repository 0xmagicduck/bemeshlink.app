// The map's layers, each one a switch kept in the address (a layer at its mode's default leaves it).
import { useState } from "react";
import { atlasLayers, layerDefault, layerOn } from "@/lib/engines/atlas";
import { tr } from "@/lib/i18n";
import type { Report } from "@/lib/report";
import { useRoute } from "@/app/route";

export function LayerSwitches({ report }: { report: Report }) {
  const { mode, params, setParams } = useRoute();
  const r = report as Report & { coverage?: { ok?: boolean }; planner?: { ok?: boolean }; evidence_layers?: { measured?: { cells?: { rows?: unknown[] } } } };
  const available: Record<string, boolean> = {
    cov: !!r.coverage?.ok, measured: !!r.evidence_layers?.measured?.cells?.rows?.length, relief: !!r.planner?.ok,
    links: true, fragile: report.nodes.some((n) => n.articulation) || (report.edges || []).some((e) => e.bridge), obs: r.observers.length > 0,
  };
  // each question brings its own layer: the switches wait folded, open in Expert beside a wide map
  const [open] = useState(() => mode === "expert" && (matchMedia?.("(min-width: 1024px)").matches ?? true));
  const state = { view: "map", mode, params };
  return (
    <details open={open} data-atlas-cover
      className="pointer-events-auto bg-[var(--paper)] text-sm max-lg:border-t max-lg:border-ink max-lg:px-5 max-lg:py-3 lg:absolute lg:top-3 lg:right-16 lg:[@media(max-height:760px)]:right-52 lg:w-56 lg:rounded lg:border lg:border-[var(--rule-2)] lg:px-3 lg:py-2">
      <summary className="cursor-pointer py-1 max-lg:py-3 text-xs font-semibold text-ink-2">{tr("Layers")}</summary>
      <div role="group" aria-label={tr("Layers")} className="mt-1 grid">
        {atlasLayers().filter(([key]) => available[key]).map(([key, label]) => (
          <label key={key} className="flex min-h-9 cursor-pointer items-center gap-2">
            <input type="checkbox" className="size-4 accent-[var(--ink)]" checked={layerOn(key, state)}
              onChange={(e) => setParams({ [key]: e.target.checked === layerDefault(key, state) ? "" : e.target.checked ? "1" : "0" })} />
            {label}
          </label>
        ))}
      </div>
    </details>
  );
}
