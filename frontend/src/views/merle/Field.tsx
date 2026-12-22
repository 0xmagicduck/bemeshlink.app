// The field one writes in, to Merle or to a person: it grows with the text, Enter sends, Shift+Enter starts a line.
import type { RefObject } from "react";
import { ArrowUp, Square } from "lucide-react";
import { tr } from "@/lib/i18n";
import { Button } from "@/design/ui/button";

export function Field({ label, placeholder = label, send, value, max, onChange, onSend, onStop, busy, note, field }: {
  label: string; placeholder?: string; send: string; value: string; max: number; onChange(text: string): void; onSend(): void;
  /** Given while an answer is on its way: the button stops it. */
  onStop?: (() => void) | false; busy?: boolean; note?: string; field?: RefObject<HTMLTextAreaElement | null>;
}) {
  return (
    <div className="flex items-end gap-1.5 rounded border border-ink bg-surface p-1 focus-within:outline-2 focus-within:-outline-offset-1 focus-within:outline-ink">
      <textarea ref={field} data-autofocus value={value} onChange={(e) => onChange(e.target.value)} rows={1} maxLength={max} aria-label={label}
        aria-describedby={note} placeholder={placeholder} enterKeyHint="send"
        onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); onSend(); } }}
        className="max-h-40 min-h-11 min-w-0 flex-1 resize-none bg-transparent px-2.5 py-2.5 text-base outline-none [field-sizing:content] placeholder:text-ink-2" />
      {onStop ? <Button type="button" size="icon" className="size-11" aria-label={tr("Stop")} title={tr("Stop")} onClick={onStop}><Square size={14} aria-hidden /></Button>
        : <Button type="button" variant="solid" size="icon" className="size-11" aria-label={send} title={send} aria-busy={busy} disabled={busy || !value.trim()} onClick={onSend}><ArrowUp size={18} aria-hidden /></Button>}
    </div>
  );
}
