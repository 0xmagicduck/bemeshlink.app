import { advertsOf, heardPick, heardStatus, hopHolder, pathHops } from "./heard.js";

const nodes = [
  { pk: "aa11bb22", name: "BE-BRU-Gare", status: "up", region: true },
  { pk: "aa11cc33", name: "Far", status: "up", region: false },
  { pk: "bb22dd44", name: "Liège Nord", status: "retired" },
  { pk: "cc33ee55", name: "Élan", status: "up" },
];

test("a name, a key prefix or part of a name picks one node; false when several match", () => {
  expect(heardPick(nodes, "be-bru-gare")).toBe("aa11bb22");
  expect(heardPick(nodes, "elan")).toBe("cc33ee55");     // accents do not matter
  expect(heardPick(nodes, "aa11bb22")).toBe("aa11bb22");
  expect(heardPick(nodes, "aa11ffff")).toBe("aa11ffff");   // an unknown key is kept as typed
  expect(heardPick(nodes, "a")).toBe(false);               // BE-BRU-Gare, Far, Élan
  expect(heardPick(nodes, "liège")).toBeNull();            // retired nodes are not found by name
  expect(heardPick(nodes, "  ")).toBeNull();
});

test("a path hop is named when one repeater holds it, preferring the region's", () => {
  expect(hopHolder(nodes, "aa11")).toEqual({ pk: "aa11bb22", name: "BE-BRU-Gare" });
  expect(hopHolder(nodes, "cc")).toEqual({ pk: "cc33ee55", name: "Élan" });
  expect(hopHolder(nodes, "bb")).toEqual({ count: 0 });    // only a retired node
  expect(hopHolder([...nodes, { pk: "aa11dd", name: "X", status: "up", region: true }], "aa11")).toEqual({ count: 3 });
  expect(pathHops("AA11 > cc,dd")).toEqual(["aa11", "cc", "dd"]);
  expect(pathHops(null)).toEqual([]);
});

test("the live feed keeps only the chosen node's adverts", () => {
  const packets = [
    { type: "ADVERT", origin: "aa11bb22ff", id: 1 }, { type: "TXT", origin: "aa11bb22ff", id: 2 },
    { type: "ADVERT", origin: "cc33", id: 3 }, null,
  ];
  expect(advertsOf(packets, "aa11bb22").map((p) => p.id)).toEqual([1]);
  expect(advertsOf("nothing", "aa11")).toEqual([]);
});

test("the status follows the check: listening, heard, silent", () => {
  const rows = [{ ts: 1000, observer: "o1" }, { ts: 1100, observer: "o2" }, { ts: 1200, observer: "o2" }];
  expect(heardStatus({ state: "ready", pk: "aa", rows, sent: 0, now: 1300 })).toEqual({ kind: "history", observers: 2, receptions: 3 });
  expect(heardStatus({ state: "ready", pk: "aa", rows: [], sent: 0, now: 1300 })).toEqual({ kind: "none" });
  expect(heardStatus({ state: "ready", pk: "aa", rows, sent: 1150, now: 1300 })).toEqual({ kind: "heard", observers: 1, receptions: 1 });
  expect(heardStatus({ state: "ready", pk: "aa", rows, sent: 1250, now: 1300 })).toEqual({ kind: "listening" });
  expect(heardStatus({ state: "ready", pk: "aa", rows, sent: 1250, now: 1800 })).toEqual({ kind: "listening" });   // the next round of the collector may bring it
  expect(heardStatus({ state: "ready", pk: "aa", rows, sent: 1250, now: 1850 })).toEqual({ kind: "silent" });
  expect(heardStatus({ state: "error", pk: "aa", rows, sent: 0, now: 1300 })).toEqual({ kind: "error" });
  expect(heardStatus({ state: "idle", pk: null, rows: [], sent: 0, now: 1300 })).toEqual({ kind: "choose" });
});
