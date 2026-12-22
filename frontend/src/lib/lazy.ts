// A file published beside the report and fetched once, when something first needs it (packets.json, history.json).
export const FAILED = "failed";
export type Failed = typeof FAILED;

/** load(): the file, null when the server has none (404, or no server at all: file://), FAILED when the download
 *  broke. A failure is not remembered: the next load() asks again. reset() forgets the file (a newer report). */
export function lazyFile<T>(name: string, arrived?: (file: T) => void) {
  let pending: Promise<T | null | Failed> | null = null;
  async function get(): Promise<T | null | Failed> {
    try {
      const r = await fetch(name, { cache: "no-cache" });
      if (r.status === 404) return null;
      if (r.ok) return await r.json() as T;
    } catch { if (location.protocol === "file:") return null; }
    return FAILED;
  }
  return {
    load() {
      if (pending) return pending;
      const mine = pending = get();
      mine.then((file) => {
        if (pending !== mine) return;   // reset meanwhile
        if (file === FAILED) pending = null;
        else if (file) arrived?.(file);
      });
      return mine;
    },
    reset() { pending = null; },
  };
}
