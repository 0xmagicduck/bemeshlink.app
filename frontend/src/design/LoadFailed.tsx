// A file the view needs did not arrive: say so, and offer another try (also made when the network returns).
import { useEffect, type ReactNode } from "react";
import { tr } from "@/lib/i18n";

export function LoadFailed({ retry, children }: { retry(): void; children?: ReactNode }) {
  useEffect(() => {
    addEventListener("online", retry);
    return () => removeEventListener("online", retry);
  }, [retry]);
  return (
    <p role="status" className="text-sm">
      {children ?? tr("Could not load.")} <button type="button" className="min-h-8 underline" onClick={retry}>{tr("Try again")}</button>
    </p>
  );
}
