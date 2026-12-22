// When something began, short on the page and whole in its title: "since 14:32", "since Mon 09:10".
import { duration, since } from "@/lib/format";
import { locale } from "@/lib/i18n";

/** `as="duration"` writes how long ago instead ("8 h 20"); both keep the exact time in the title. */
export function Since({ ts, now, as = "time" }: { ts: number; now: number; as?: "time" | "duration" }) {
  const at = new Date(ts * 1000);
  return (
    <time dateTime={at.toISOString()} title={at.toLocaleString(locale(), { dateStyle: "full", timeStyle: "short" })} className="whitespace-nowrap tabular-nums">
      {as === "time" ? since(ts, now) : duration(now - ts)}
    </time>
  );
}
