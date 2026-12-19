import { Suspense } from "react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { HAS_AREAS, SHELL } from "@/lib/page";
import { TooltipProvider } from "@/design/ui/tooltip";
import { DUR, EASE } from "@/design/motion";
import { RouteProvider, surfaceOf, useRoute } from "./route";
import { Shell } from "./Shell";
import { viewComponent } from "./views";
import { AtlasStage } from "@/views/map/Atlas";

function Workspace() {
  const { view, mode } = useRoute();
  const View = viewComponent(view, mode);
  const sheet = surfaceOf(view, mode) === "sheet";
  return (
    <div className="relative min-h-[calc(100dvh-3.5rem)]">
      <AtlasStage>
        <AnimatePresence mode="popLayout" initial={false}>
          <motion.div key={`${view}:${mode}`} className={sheet ? "relative z-10 min-h-full bg-page" : "pointer-events-none relative z-10 lg:absolute lg:inset-0"}
            initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
            transition={{ duration: DUR.base, ease: EASE }}>
            <Suspense fallback={null}>{View && <View />}</Suspense>
          </motion.div>
        </AnimatePresence>
      </AtlasStage>
    </div>
  );
}

export function App() {
  return (
    <MotionConfig reducedMotion="user">
      <TooltipProvider>
        <RouteProvider hasAreas={HAS_AREAS}>
          <Shell shell={SHELL} hasAreas={HAS_AREAS}><Workspace /></Shell>
        </RouteProvider>
      </TooltipProvider>
    </MotionConfig>
  );
}
