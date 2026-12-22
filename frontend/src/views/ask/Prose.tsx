// Text written by the model, drawn from React nodes only: paragraphs, "- " lists, **bold**, `code` and
// [[ref]], the first characters of a repeater's key, which become a link to its sheet. Anything else, HTML
// included, stays plain text.
import type { ReactNode } from "react";
import { REPORT } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { useRoute } from "@/app/route";
import { StatusMark } from "@/design/StatusMark";

export const byRef = (ref: string) => { const found = REPORT.nodes.filter((n) => n.pk.startsWith(ref)); return found.length === 1 ? found[0] : undefined; };

export function Relay({ id }: { id: string }) {
  const { openNode } = useRoute();
  const node = byRef(id);
  if (!node) return <>{tr("a repeater no longer listed")}</>;
  return (
    <button type="button" onClick={() => openNode(node.pk)}
      className="inline-flex max-w-full items-baseline gap-1 rounded text-left font-semibold underline decoration-ink/30 underline-offset-2 hover:bg-surface-2 hover:decoration-ink">
      <span className="translate-y-px self-center"><StatusMark status={node.status} size={11} /></span><bdi className="min-w-0 break-words">{node.name || id}</bdi>
    </button>
  );
}

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\[\[[0-9a-f]{6,64}\]\])/).map((part, i) => {
    if (i % 2 === 0) return part.replace(/\*\*/g, "").replace(/ (?=[:;!?»])/g, "\u00a0");      // French: no line begins with a colon
    if (part[0] === "*") return <strong key={i} className="font-semibold">{inline(part.slice(2, -2))}</strong>;
    if (part[0] === "`") return <code key={i} className="rounded-sm bg-surface-2 px-1 text-[0.92em] font-key">{part.slice(1, -1)}</code>;
    return <Relay key={i} id={part.slice(2, -2)} />;
  });
}

/** One line of it, inside a sentence or a title. */
export const Line = ({ text }: { text: string }) => <>{inline(text)}</>;

export function Prose({ text }: { text: string }) {
  // a mark still being written is not shown half open
  const lines = text.replace(/\[\[?[0-9a-f]*\]?$/, "").split("\n").map((line) => line.trim());
  const blocks: ReactNode[] = [];
  let items: ReactNode[] = [];
  const close = () => { if (items.length) blocks.push(<ul key={blocks.length} className="grid list-disc gap-1 pl-5 marker:text-ink-2">{items}</ul>); items = []; };
  for (const line of lines) {
    const item = /^(?:[-*•]|\d+\.)\s+(.*)/.exec(line);
    if (item) items.push(<li key={items.length}>{inline(item[1])}</li>);
    else { close(); if (line) blocks.push(<p key={blocks.length}>{inline(line.replace(/^#+ /, ""))}</p>); }
  }
  close();
  return <>{blocks}</>;
}

/** The same text for the clipboard, repeaters by name. */
export const plain = (text: string) => text.replace(/\[\[([0-9a-f]+)\]\]/g, (_, ref) => byRef(ref)?.name || ref).replace(/\*\*|`/g, "");
