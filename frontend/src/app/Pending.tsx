import { tr } from "@/lib/i18n";
import { VIEWS } from "./views";
import type { ViewId } from "./route";

/** Placeholder for a view still being ported; never published (the rewrite merges at parity). */
export function Pending({ view }: { view: ViewId }) {
  return (
    <section aria-labelledby="pending-title" className="px-6 py-8">
      <h2 id="pending-title" className="type-title text-xl">{VIEWS[view].label()}</h2>
      <p className="mt-2 max-w-prose text-ink-2">{tr("This view is being rebuilt.")}</p>
      <a className="mt-4 inline-block font-semibold underline" href="#overview">{tr("Back to the map")}</a>
    </section>
  );
}
