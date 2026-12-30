// « Am I heard? » without the page: which node the search box names, who holds each hop of a path,
// which live packets are the node's adverts, and what the check has found so far. Plain JS (no JSX,
// no TypeScript) so tests/test_live.py runs it under Node.

/** Case- and accent-insensitive form of a name or key, as the old search compared them. */
export const searchKey = (value) => String(value ?? "").toLocaleLowerCase().normalize("NFD").replace(/\p{Diacritic}/gu, "");

/**
 * The node a search names: a name of the directory or the first characters of a public key. Names
 * only match nodes still in service; false means several of them match, null none.
 */
export function heardPick(nodes, text) {
  const q = searchKey(String(text).trim());
  if (!q) return null;
  const live = nodes.filter((n) => n.status !== "retired");
  const named = live.filter((n) => searchKey(n.name) === q);
  if (named.length === 1) return named[0].pk;
  if (/^[0-9a-f]{8,64}$/.test(q)) {
    const keyed = nodes.filter((n) => n.pk.startsWith(q));
    return keyed.length === 1 ? keyed[0].pk : q;
  }
  if (named.length > 1) return false;
  const close = live.filter((n) => searchKey(n.name).includes(q));
  return close.length === 1 ? close[0].pk : close.length > 1 ? false : null;
}

/** A path hop is the first bytes of a repeater's key: { pk, name } when one repeater holds them, else { count }. */
export function hopHolder(nodes, hex) {
  const hits = nodes.filter((n) => n.status !== "retired" && n.pk.startsWith(hex));
  const local = hits.filter((n) => n.region);
  const one = hits.length === 1 ? hits[0] : local.length === 1 ? local[0] : null;
  return one ? { pk: one.pk, name: one.name } : { count: hits.length };
}

/** The hops of a reception's path, lower case; none when it came direct. */
export const pathHops = (path) => String(path || "").toLowerCase().split(/[\s,>]+/).filter(Boolean);

/** The packets of a live batch that are adverts signed by this node. */
export const advertsOf = (packets, pk) =>
  Array.isArray(packets) ? packets.filter((p) => p?.type === "ADVERT" && String(p.origin || "").startsWith(pk)) : [];

/**
 * Where the check stands. `rows` are the receptions shown (newest first), `sent` when the reader said
 * the advert left (0 before), `now` in seconds; `state` is idle, loading, ready, error, offline,
 * ambiguous or unknown.
 */
export function heardStatus({ state, pk, rows, sent, now }) {
  const observers = (list) => new Set(list.map((p) => p.observer)).size;
  if (["offline", "error", "ambiguous", "unknown", "loading"].includes(state)) return { kind: state };
  const fresh = sent ? rows.filter((p) => p.ts >= sent) : [];
  if (sent && fresh.length) return { kind: "heard", observers: observers(fresh), receptions: fresh.length };
  // the collector asks for new packets every five minutes: two rounds before calling it silence
  if (sent) return { kind: now - sent < 600 ? "listening" : "silent" };
  if (pk) return rows.length ? { kind: "history", observers: observers(rows), receptions: rows.length } : { kind: "none" };
  return { kind: "choose" };
}
