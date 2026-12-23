// « If this is your repeater »: what its owner can do, most useful first, from what the report and the
// availability record show. Plain JS (no JSX, no TypeScript): the words are the view's.

/**
 * A repeater that drops at night and holds by day: often a solar node whose battery runs out.
 * @param {string | undefined} heat 168 digits of history.json, weekday × hour, share of time down; "." unknown
 */
export function nightPattern(heat) {
  if (!heat) return false;
  const mean = (hours) => {
    const v = [];
    for (let d = 0; d < 7; d++) for (const h of hours) { const c = heat[d * 24 + h]; if (c !== "." && c !== undefined) v.push(Number(c)); }
    return v.length >= 7 ? v.reduce((a, b) => a + b, 0) / v.length : null;
  };
  const night = mean([0, 1, 2, 3, 4, 5]), day = mean([9, 10, 11, 12, 13, 14, 15, 16]);
  return night !== null && day !== null && night >= 3 && day <= 1;
}

const BUSY = 0.05;     // half the legal 10 %
const WEAK_DB = -5;    // heard this far under what its place and links predict
const FLAPS = 4;       // outages in 30 days

/**
 * At most six things to do, in order. A repeater that is out has one thing to look at (the incident's own
 * action); its settings wait for its return and are never given as the cause.
 * @param {{status?: string, duty_24h?: number | null, tx_index?: number | null, tx_se?: number | null, measurable?: boolean}} node
 * @param {{action?: string | null, clock?: {category: string, reboots?: number} | null, settings?: string[], heat?: string, outages?: number}} [seen]
 * @returns {{code: string, n?: number}[]}
 */
export function ownerChecklist(node, { action, clock, settings = [], heat, outages = 0 } = {}) {
  if (node.status === "retired") return [];
  if (node.status === "down" || node.status === "likely-down") return [{ code: action || "check_power_antenna" }];
  const out = [];
  if ((clock?.reboots ?? 0) >= 2) out.push({ code: "reboots", n: clock.reboots });
  if (nightPattern(heat)) out.push({ code: "night" });
  else if (node.measurable !== false && outages >= FLAPS) out.push({ code: "flapping", n: outages });
  if ((node.duty_24h ?? 0) >= BUSY) out.push({ code: "busy", n: node.duty_24h });
  // sure of it: the whole 95 % range lies under the line
  if (node.tx_index != null && node.tx_index + 1.96 * (node.tx_se ?? 0) <= WEAK_DB) out.push({ code: "weak", n: node.tx_index });
  if (clock && ["unset", "wrong", "reset"].includes(clock.category)) out.push({ code: "clock" });
  if (settings.length) out.push({ code: "settings", n: settings.length });
  return out.slice(0, 6);
}
