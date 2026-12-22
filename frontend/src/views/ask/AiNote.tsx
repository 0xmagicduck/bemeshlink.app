// The brief or the incident analysis the server had written from the figures (meshinsight/assistant/insights.py,
// insights-ai.json). Nothing is drawn without the assistant, without the file, or once the text is out of date.
import { useEffect, useState } from "react";
import { HAS_ASK } from "@/lib/page";
import { language, locale, tr } from "@/lib/i18n";
import { cn } from "@/design/cn";
import { Line, Prose } from "./Prose";

type Texts = Record<"fr" | "nl" | "en", string>;
type Point = { text: Texts; evidence: string };
type Note = { headline: Texts; what: Texts; where: Texts | null; causes: Point[]; actions: Point[]; confidence: "low" | "medium" | "high"; generated: number; expires: number };

const sure = (level: Note["confidence"]) => ({ low: tr("low confidence"), medium: tr("medium confidence"), high: tr("high confidence") })[level];

function Points({ title, items }: { title: string; items: Point[] }) {
  if (!items.length) return null;
  return <div><b className="text-xs text-ink-2">{title}</b><Prose text={items.map((p) => "- " + p.text[language()]).join("\n")} /></div>;
}

export function AiNote({ generated, className, enabled = HAS_ASK }: { generated: number; className?: string; enabled?: boolean }) {
  const [note, setNote] = useState<Note | null>(null);
  useEffect(() => {      // read again with each newer report
    if (!enabled) return;
    let here = true;
    fetch("insights-ai.json", { cache: "no-cache" }).then((r) => (r.ok ? r.json() : null)).then((file) => {
      const found: Note | undefined = file?.schema === 1 ? file.items.incident || file.items.brief : undefined;
      if (here) setNote(found && found.expires > Date.now() / 1000 && found.headline?.[language()] ? found : null);
    }).catch(() => { if (here) setNote(null); });
    return () => { here = false; };
  }, [enabled, generated]);
  if (!note) return null;
  const lang = language(), at = new Date(note.generated * 1000);
  const today = at.toDateString() === new Date().toDateString();
  return (
    <section aria-label={tr("Brief written by AI")} className={cn("border-t border-ink pt-3 text-sm", className)}>
      <details>
        <summary className="cursor-pointer font-semibold leading-snug"><Line text={note.headline[lang]} /></summary>
        <div className="mt-2 grid gap-2.5 text-ink">
          <Prose text={note.what[lang]} />
          {note.where && <Prose text={note.where[lang]} />}
          <Points title={tr("Possible causes")} items={note.causes} />
          <Points title={tr("What can be done")} items={note.actions} />
        </div>
      </details>
      <p className="mt-1.5 text-xs text-ink-2">
        {tr`Written by AI from the figures of ${at.toLocaleString(locale(), today ? { hour: "2-digit", minute: "2-digit" } : { weekday: "short", hour: "2-digit", minute: "2-digit" })}`} · {sure(note.confidence)}
      </p>
    </section>
  );
}
