// The Simple home: a cartouche over the map (the place, its state, what needs attention, the three
// ways in) and a band of figures at its foot. On phones both follow the map strip.
import { useEffect, useRef } from "react";
import { motion } from "motion/react";
import { SHELL, FIRST_PAINT, useReport } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { placeName, type Report } from "@/lib/report";
import { Button } from "@/design/ui/button";
import { DUR, EASE } from "@/design/motion";
import { StatusLine } from "./StatusLine";
import { Findings } from "./Findings";
import { FigureBand } from "./FigureBand";
import { AiNote } from "@/views/ask/AiNote";

const PLATE = "pointer-events-auto bg-surface lg:border lg:border-ink lg:rounded";
// the server painted the same text: only a page without that first paint settles in
const enter = (delay = 0) => (FIRST_PAINT ? {} : {
  initial: { opacity: 0, y: 8 }, animate: { opacity: 1, y: 0 }, transition: { duration: DUR.slow, ease: EASE, delay },
});

export function Home({ report: given }: { report?: Report }) {
  // the live feed may swap in a newer report: the figures then glide to its values
  const current = useReport();
  const report = given ?? current;
  const s = report.summary;
  const band = useRef<HTMLDivElement>(null);
  // the band's height, as --atlas-foot: the map's key, scale and credit and the cartouche stay above it
  useEffect(() => {
    const el = band.current, root = document.documentElement.style;
    if (!el) return;
    const watch = new ResizeObserver(() => root.setProperty("--atlas-foot", matchMedia("(min-width: 1024px)").matches ? `${el.offsetHeight}px` : "0px"));
    watch.observe(el);
    return () => { watch.disconnect(); root.removeProperty("--atlas-foot"); };
  }, []);

  return (
    <div className="pointer-events-none max-lg:pt-[calc(var(--atlas-top)+var(--atlas-h))] lg:absolute lg:inset-0">
      <motion.section {...enter()} aria-labelledby="home-place" data-atlas-cover
        className={`${PLATE} relative z-[3] px-5 pt-5 pb-5 max-lg:border-t max-lg:border-ink lg:absolute lg:top-4 lg:left-4 lg:max-h-[calc(100%-var(--atlas-foot,0px)-2rem)] lg:w-[24rem] lg:overflow-y-auto`}>
        <h1 id="home-place" className="type-place text-2xl leading-none">{SHELL.region || placeName(report.meta.region)}</h1>
        <p className="mt-3 max-w-[60ch] text-sm text-ink-2">
          {tr`${SHELL.brand} follows the Belgian MeshCore network live: text messages with no internet or mobile network, relayed by volunteers’ LoRa repeaters.`}
        </p>
        <StatusLine summary={s} />
        {s && <Findings problems={s.problems || []} />}
        <AiNote generated={report.meta.generated} className="mt-5" />
        <div className="mt-5 flex flex-wrap gap-2">
          <Button asChild variant="solid" size="touch"><a href="#map?reach=1">{tr("Can I connect here?")}</a></Button>
          <Button asChild size="touch"><a href="#heard">{tr("Am I heard?")}</a></Button>
          <Button asChild variant="quiet" size="touch"><a href="#map">{tr("Open the map")}</a></Button>
        </div>
      </motion.section>
      <motion.div {...enter(0.06)} ref={band} data-atlas-cover
        className="pointer-events-auto relative z-[3] border-t border-ink bg-surface px-5 py-4 max-lg:pb-6 lg:absolute lg:inset-x-0 lg:bottom-0">
        <FigureBand report={report} />
      </motion.div>
    </div>
  );
}
