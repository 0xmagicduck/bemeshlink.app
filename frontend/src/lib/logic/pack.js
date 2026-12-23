// Undoes render.py's pack(): the page and dashboard.v2.json carry each public key once and each list of
// objects as columns. Plain JS (no JSX, no TypeScript): tests/test_dashboard_view.py runs it under Node.

/** A packed value back as it was; `keys` is the document's key table. Works in place where it can. */
export function decode(value, keys) {
  const text = (s) => (s.charCodeAt(0) !== 126 ? s : s.charCodeAt(1) === 126 ? s.slice(1) : keys[+s.slice(1)]);
  const walk = (x) => {
    if (typeof x === "string") return text(x);
    if (x === null || typeof x !== "object") return x;
    if (Array.isArray(x)) {
      for (let i = 0; i < x.length; i++) if (typeof x[i] !== "number") x[i] = walk(x[i]);
      return x;
    }
    if (Array.isArray(x["~"])) {
      const names = x["~"].map(text), rows = Array.from(x.c[0], () => ({}));
      names.forEach((name, k) => {
        const column = x.c[k];
        for (let i = 0; i < column.length; i++) if (column[i] !== "~") rows[i][name] = walk(column[i]);
      });
      return rows;
    }
    const out = {};
    for (const name of Object.keys(x)) out[text(name)] = walk(x[name]);
    return out;
  };
  return walk(value);
}

/** A report as published: packed (dashboard.v2.json) or plain (dashboard.json, report.json). */
export const unpack = (doc) => (Array.isArray(doc?.["~"]) ? decode(doc.view, doc["~"]) : doc);
