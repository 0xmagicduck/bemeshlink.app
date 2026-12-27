// The channels page (meshinsight/channels.py), built apart from the dashboard into meshinsight/web/channels.js.
// Nothing is asked before a channel is followed. The keys live in this browser's IndexedDB as CryptoKeys that no script
// can read back; the messages of a private channel are kept there as they came, encrypted. Nothing is kept of the
// public channels, so a message withdrawn by the publisher is gone at the next opening.
// Never put a key, a channel's name or a message in a request, an address or the console.
import { PUBLIC_KEY, channelKeys, channelSecret, hashtag, nameDigest, openMessage, readKey, reference, unbase64, unhex } from "../lib/logic/channels.js";

const T = (s) => CHANNEL_MESSAGES[s] || s;
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (_, key) => values[key]);
const $ = (id) => document.getElementById(id);
const LOCALE = PAGE_LANG === "en" ? "en-GB" : PAGE_LANG + "-BE";
const API = "/api/v1/channels";
const DAY = 86400, OVERLAP_S = 6 * 3600;      // a station can deliver a packet hours late
const OPEN_MS = 20000, HIDDEN_MS = 60000;
const FRESH_S = 3600;                         // a page left open reads everything again this often: what was withdrawn leaves it
const STEP = 100, KEEP = 1000;                // messages shown at once; private messages kept for each channel

/** @typedef {{ id: string, kind: "public" | "hashtag" | "private", name: string, hash: number, aes: CryptoKey, mac: CryptoKey, added: number, read: number, synced: number }} Channel */
/** @type {Channel[]} */
let channels = [];
const messages = new Map();       // channel id -> Map(reference -> { ts, sender, text })
let batch = [];                   // what the site gave, still encrypted: a channel added later is read from it
let from = Infinity;              // how far back the batch goes
let cursor = "", hidden = new Set(), current = "", shown = STEP, since = 0, timer = 0, loading = null, wholeAt = 0, wanted = Infinity, days = 7;

// ---------------------------------------------------------------- this device
const asked = (request) => new Promise((resolve, reject) => {
  request.onsuccess = () => resolve(request.result);
  request.onerror = () => reject(request.error);
});
let opened = null;
const database = () => (opened ??= (() => {
  const request = indexedDB.open("bemeshlink-channels", 1);
  request.onupgradeneeded = () => {
    request.result.createObjectStore("channels", { keyPath: "id" });
    request.result.createObjectStore("kept", { keyPath: ["channel", "ref"] });
  };
  return asked(request);
})());
async function store(work) {
  const tx = (await database()).transaction(["channels", "kept"], "readwrite");
  const done = new Promise((resolve, reject) => { tx.oncomplete = resolve; tx.onabort = tx.onerror = () => reject(tx.error); });
  const result = work(tx.objectStore("channels"), tx.objectStore("kept"));
  await done;
  return result?.result;
}
const ofChannel = (id) => IDBKeyRange.bound([id], [id, []]);
const unsaved = new Set();        // channels this browser refused to keep
/** Writes a channel, and messages of it, only while the device still holds it: one forgotten in another window, or
    during a reading, never comes back. */
async function save(channel, rows = []) {
  if (unsaved.has(channel.id)) return;
  const there = await store((all, kept) => {
    const request = all.get(channel.id);
    request.onsuccess = () => {
      if (!request.result) return;
      channel.read = Math.max(channel.read, request.result.read);      // read further in another window
      all.put(channel);
      for (const row of rows) kept.put(row);
    };
    return request;
  }).catch(() => { noStorage(); return true; });
  if (!there) drop(channel);
}
function drop(channel) {
  channels = channels.filter((c) => c !== channel);
  messages.delete(channel.id);
  if (current === channel.id) choose(channels[0]?.id ?? "");
}

// ---------------------------------------------------------------- reading
async function read(channel, items, { keep = channel.kind === "private", found = messages.get(channel.id) } = {}) {
  const fresh = [];
  for (const item of items) {
    if (item.payload[0] !== channel.hash) continue;
    const said = await openMessage(item.payload, channel);
    if (!said) continue;
    if (channel.kind !== "private" && said.sender && hidden.has(await nameDigest(said.sender))) continue;
    const ref = await reference(item.payload);
    if (found.has(ref)) continue;
    found.set(ref, { ts: item.ts, sender: said.sender, text: said.text });
    fresh.push({ channel: channel.id, ref, ts: item.ts, payload: item.payload });
  }
  if (keep && fresh.length) await save(channel, fresh);
}

// how far back the channels followed need the batch to go
function need() {
  const now = Date.now() / 1000;
  const day = now - DAY;
  return Math.floor(Math.max(0, Math.min(wanted, ...channels.map((c) => (c.kind === "private" ? Math.min(day, c.synced - OVERLAP_S) : day)))) / 3600) * 3600;
}

/** One reading of the site at a time; a second call waits for the first, then looks again. */
async function load() {
  clearTimeout(timer);
  while (loading) await loading;
  if (!channels.length) return;
  loading = (async () => {
    const older = need() < from, start = Math.min(need(), from);      // never less than what the page already shows
    const whole = older || !cursor || (!document.hidden && Date.now() / 1000 - wholeAt > FRESH_S);
    if (older) say("wait", T("Loading the messages…"));
    try {
      const answer = await fetch(API + (whole ? `?since=${start}` : `?after=${cursor}&since=${from}`), { cache: "no-store" });
      if (!answer.ok) throw Object.assign(new Error(), { status: answer.status });
      const doc = await answer.json(), came = Date.now() / 1000;
      const items = doc.items.map(([ts, payload]) => ({ ts, payload: unbase64(payload) }));
      ({ cursor, days } = doc);
      hidden = new Set(doc.hidden_names);
      const oldest = came - days * DAY;
      if (doc.whole) {
        batch = items;
        wholeAt = came;
        if (whole) from = start;
      } else batch = [...batch.filter((item) => item.ts >= oldest), ...items];
      for (const channel of [...channels]) {
        if (!channels.includes(channel)) continue;
        if (channel.kind === "private") {
          await read(channel, items);
          if (from <= Math.max(0, channel.synced - OVERLAP_S)) channel.synced = came;      // else it was added meanwhile: its days are still to be asked
        } else if (doc.whole) {
          const found = new Map();
          await read(channel, items, { found });
          if (channels.includes(channel)) messages.set(channel.id, found);
        } else {       // the same Map: a channel being followed is still filling it
          const found = messages.get(channel.id);
          for (const [ref, { ts }] of found) if (ts < oldest) found.delete(ref);
          await read(channel, items);
        }
        await save(channel);
      }
      say("done", fill(T("Up to date at {time}. New messages appear by themselves."), { time: new Date().toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" }) }));
    } catch (error) {
      say("error", T(error.status === 404 ? "The channels are not available on this site." : error.status ? "The site does not answer right now. This page tries again by itself." : "No connection. This page tries again by itself."));
    }
  })();
  await loading;
  loading = null;
  draw();
  clearTimeout(timer);
  timer = setTimeout(load, document.hidden ? HIDDEN_MS : OPEN_MS);
}

// ---------------------------------------------------------------- following
async function follow(kind, name, secret) {
  const keys = await channelKeys(secret);
  const same = channels.find((c) => c.kind === kind && c.name === name);
  if (same && kind !== "private") { choose(same.id); $("ch-title").focus(); return; }
  /** @type {Channel} */
  const channel = { id: crypto.randomUUID(), kind, name, ...keys, added: Date.now(), read: 0, synced: 0 };
  channels.push(channel);
  messages.set(channel.id, new Map());
  await store((all) => all.put(channel)).catch(() => { unsaved.add(channel.id); noStorage(); });
  if (kind === "private") navigator.storage?.persist?.().catch(() => {});
  await read(channel, batch);
  choose(channel.id);
  $("ch-title").focus();       // on a phone the messages are above the form
  await load();
}

async function forget(channel) {
  if (!confirm(fill(T(channel.kind === "private"
    ? "Forget {name}? Its key and the messages kept on this device are erased. You will need the key to follow it again."
    : "Stop following {name}?"), { name: channel.name }))) return;
  try {
    if (!unsaved.has(channel.id)) await store((all, kept) => { all.delete(channel.id); kept.delete(ofChannel(channel.id)); });
  } catch {
    say("error", T("This browser refused to erase the channel. Delete the data of this site in its settings."));
    return;
  }
  drop(channel);
  $(channels.length ? "ch-title" : "ch-public").focus();
}

function choose(id) {
  current = id;
  shown = STEP;
  since = channels.find((c) => c.id === id)?.read ?? 0;       // what came after it is marked as new
  draw();
}

// ---------------------------------------------------------------- the page
function say(kind, text) {
  // the minute that changes is not worth interrupting a screen reader
  $("ch-state").setAttribute("aria-live", kind === "done" && $("ch-state").dataset.kind === "done" ? "off" : "polite");
  $("ch-state").dataset.kind = kind;
  if ($("ch-state").textContent !== text) $("ch-state").textContent = text;
}
function noStorage() {
  $("ch-storage").hidden = false;
}
const el = (tag, className, ...children) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);      // strings become text nodes: what strangers wrote is never markup
  return node;
};
/** Puts the nodes in the list, keeping those that did not change: a new node loses the focus and the selection. */
function put(list, nodes) {
  const there = new Map([...list.children].map((node) => [node.dataset.key, node]));
  const wanted = nodes.map((node) => (there.get(node.dataset.key)?.isEqualNode(node) ? there.get(node.dataset.key) : node)), keep = new Set(wanted);
  for (const node of [...list.children]) if (!keep.has(node)) node.remove();
  wanted.forEach((node, i) => { if (list.children[i] !== node) list.insertBefore(node, list.children[i] ?? null); });
}
const unread = (channel) => {
  let n = 0;
  for (const { ts } of messages.get(channel.id).values()) if (ts > channel.read) n++;
  return n;
};

function row([ref, { ts, sender, text }], isNew) {
  const time = el("time", "", new Date(ts * 1000).toLocaleTimeString(LOCALE, { hour: "2-digit", minute: "2-digit" }));
  time.dateTime = new Date(ts * 1000).toISOString();
  const about = el("details", "ch-about", el("summary", "", T("Reference")), el("code", "", ref));
  const item = el("li", "ch-row", el("p", "ch-by", el("b", "", sender || T("No name")), " ", time, ...(isNew ? [" ", el("span", "ch-new", T("New"))] : [])),
    el("p", "ch-text", text), about);
  item.dataset.key = ref;
  return item;
}

function draw() {
  const channel = channels.find((c) => c.id === current);
  $("ch-view").hidden = !channels.length;
  $("ch-public").hidden = channels.some((c) => c.kind === "public");
  if (channel && !document.hidden) {
    const last = Math.max(0, ...[...messages.get(channel.id).values()].map((m) => m.ts));
    if (last > channel.read) {
      channel.read = last;
      save(channel);
    }
  }
  const focused = document.activeElement?.closest("#ch-list li")?.dataset.key;
  put($("ch-list"), channels.map((c) => {
    const n = unread(c), kind = T({ public: "public", hashtag: "public, by name", private: "private" }[c.kind]);
    const button = el("button", "ch-channel", el("b", "", c.name), el("small", "", kind), ...(n ? [el("span", "ch-count", fill(T("New: {n}"), { n }))] : []));
    button.type = "button";
    if (c.id === current) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => choose(c.id));
    const item = el("li", "", button);
    item.dataset.key = c.id;
    return item;
  }));
  if (focused) [...$("ch-list").children].find((item) => item.dataset.key === focused)?.firstChild.focus();
  const waiting = channels.reduce((n, c) => n + unread(c), 0);
  document.title = (waiting ? `(${waiting}) ` : "") + title;
  if (!channel) {       // forgotten: nothing of it stays in the page
    $("ch-title").textContent = "";
    $("ch-messages").replaceChildren();
    return;
  }
  $("ch-title").textContent = channel.name;
  $("ch-forget").textContent = T(channel.kind === "private" ? "Forget this channel" : "Stop following");
  const all = [...messages.get(channel.id)].sort((a, b) => b[1].ts - a[1].ts), open = new Set([...document.querySelectorAll(".ch-row:has([open])")].map((r) => r.dataset.key));
  const rows = [];
  let day = "";
  for (const entry of all.slice(0, shown)) {
    const date = new Date(entry[1].ts * 1000).toLocaleDateString(LOCALE, { weekday: "long", day: "numeric", month: "long" });
    if (date !== day) {
      rows.push(el("li", "ch-day", day = date));
      rows.at(-1).dataset.key = date;
    }
    const item = row(entry, since > 0 && entry[1].ts > since);
    if (open.has(entry[0])) item.querySelector("details").open = true;
    rows.push(item);
  }
  put($("ch-messages"), rows);
  const whole = from <= Date.now() / 1000 - days * DAY + 3600;
  $("ch-none").hidden = all.length > 0 || from === Infinity || (channel.kind === "private" && !channel.synced);
  $("ch-none").textContent = channel.kind === "private"
    ? fill(T("No message of this channel in the last {days} days. If there should be some, check the key: a wrong key gives no error, only silence."), { days })
    : whole ? fill(T("No message of this channel in the last {days} days. Check the spelling: capitals count."), { days }) : T("No message of this channel in the last 24 hours.");
  $("ch-older").hidden = all.length <= shown && whole;
}

$("ch-public").addEventListener("click", () => follow("public", "Public", unhex(PUBLIC_KEY)));
$("ch-hashtag").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = hashtag($("ch-hashtag-name").value);
  $("ch-hashtag-error").textContent = name ? "" : T("Type the name of the channel, without spaces, 30 letters at most (an accented letter counts as two).");
  if (!name) return;
  $("ch-hashtag-name").value = "";
  await follow("hashtag", name, await channelSecret(name));
});
$("ch-private").addEventListener("submit", async (event) => {
  event.preventDefault();
  const given = readKey($("ch-key").value), name = ($("ch-name").value.trim() || given.name || "").slice(0, 32);
  $("ch-private-error").textContent = T(given.error ? {
    long: "This key is twice as long as a channel key: MeshCore channels use 16 bytes.",
    zero: "This key is made of zeros: it protects nothing.",
    format: "This is not a channel key: 32 characters from 0 to 9 and a to f, or 24 in base64.",
  }[given.error] : name ? "" : "Give this channel a name.");
  if (given.error || !name) { $(given.error ? "ch-key" : "ch-name").focus(); return; }
  $("ch-key").value = $("ch-name").value = "";       // the key is typed once, then nobody can read it back
  $("ch-private-box").open = false;
  // the app shares public channels the same way: they stay public here, so nothing of them is kept and hidden names apply
  const is = (other) => String(other) === String(given.secret), tag = hashtag(given.name || name);
  if (is(unhex(PUBLIC_KEY))) await follow("public", "Public", given.secret);
  else if (tag && is(await channelSecret(tag))) await follow("hashtag", tag, given.secret);
  else await follow("private", name, given.secret);
  given.secret.fill(0);
});
$("ch-forget").addEventListener("click", () => forget(channels.find((c) => c.id === current)));
$("ch-older").addEventListener("click", async () => {
  shown += STEP;
  wanted = 0;
  if (need() < from) await load(); else draw();
});

const title = document.title;
(async () => {
  try {
    channels = (await store((all) => all.getAll())).sort((a, b) => a.added - b.added);
    const kept = await store((_, all) => all.getAll());
    for (const channel of channels) {
      messages.set(channel.id, new Map());
      const mine = kept.filter((k) => k.channel === channel.id).sort((a, b) => b.ts - a.ts);
      await read(channel, mine.slice(0, KEEP), { keep: false });
      if (mine.length > KEEP) await store((_, all) => { for (const old of mine.slice(KEEP)) all.delete([old.channel, old.ref]); });
    }
  } catch { noStorage(); }
  $("ch-add").hidden = false;
  choose(channels[0]?.id ?? "");
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  load();
})();
