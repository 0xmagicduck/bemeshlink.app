// What stands in for a view, or a part of one, whose sections of the report are still arriving (lib/page.ts).
import { type Part, usePart, useSections } from "@/lib/page";
import { tr } from "@/lib/i18n";

export function SectionsNote({ part }: { part?: Part }) {
  const inPage = useSections(), beside = usePart(part);
  const sections = inPage === "ready" ? beside : inPage;
  if (sections === "ready") return null;
  return (
    <p role="status" className="text-sm text-ink-2">
      {sections === "loading" ? tr("Loading the rest of the report…") : <>
        {tr("The page did not load completely.")}{" "}
        <button type="button" className="min-h-8 underline" onClick={() => location.reload()}>{tr("Reload")}</button>
      </>}
    </p>
  );
}
