// « What needs attention »: the summary's problems, critical first, each unfolding its advice and the
// repeaters it names (a click opens the repeater's record).
import { language, tr } from "@/lib/i18n";
import { nameOf, nodeOf, type Problem } from "@/lib/report";
import { useRoute } from "@/app/route";
import { Accordion, AccordionItem } from "@/design/ui/accordion";
import { StatusMark } from "@/design/StatusMark";
import { cn } from "@/design/cn";

const local = (p: Problem, key: string) => String(p[`${key}_${language()}`] || p[key] || "");

export function Findings({ problems }: { problems: Problem[] }) {
  const { openNode } = useRoute();
  const ordered = [...problems].sort((a, b) => Number(b.severity === "critical") - Number(a.severity === "critical"));
  return (
    <section aria-labelledby="home-findings-title" className="mt-5">
      <h2 id="home-findings-title" className="text-xs font-semibold text-ink-2">{tr("What needs attention")}</h2>
      {ordered.length ? (
        <Accordion type="single" collapsible className="mt-1">
          {ordered.map((p, i) => (
            <AccordionItem key={i} value={String(i)} head={
              <span className="flex items-start gap-2.5">
                <span aria-hidden className={cn("mt-1.5 size-2 shrink-0", p.severity === "critical" ? "bg-critical" : "bg-serious")} />
                <span className="text-sm font-semibold leading-snug">{local(p, "simple_title")}</span>
              </span>
            }>
              <p className="pl-4.5 text-sm text-ink-2">{local(p, "action")}</p>
              {!!p.nodes?.length && (
                <ul className="mt-2 flex flex-wrap gap-1 pl-3">
                  {p.nodes.slice(0, 6).map((pk) => (
                    <li key={pk}>
                      <button type="button" onClick={() => openNode(pk)}
                        className="flex min-h-8 items-center gap-1.5 rounded px-1.5 text-sm underline decoration-ink/30 underline-offset-2 hover:bg-surface-2 hover:decoration-ink">
                        <StatusMark status={nodeOf(pk)?.status || "idle"} size={11} />{nameOf(pk)}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </AccordionItem>
          ))}
        </Accordion>
      ) : (
        <div className="mt-2 border-l-2 border-good pl-3">
          <b className="text-sm">{tr("Nothing needs attention")}</b>
          <p className="text-sm text-ink-2">{tr("No problem that concerns everyone right now.")}</p>
        </div>
      )}
    </section>
  );
}
