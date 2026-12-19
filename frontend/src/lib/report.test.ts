import { readJson } from "./report";

test("readJson parses the JSON of a script element, or returns the fallback", () => {
  document.body.innerHTML = '<script id="x" type="application/json">{"a":1}</script>';
  expect(readJson("x", null)).toEqual({ a: 1 });
  expect(readJson("missing", { b: 2 })).toEqual({ b: 2 });
});

test("an unfilled template token reads as the fallback", () => {
  document.body.innerHTML = '<script id="y" type="application/json">__DATA__</script>';
  expect(readJson("y", null)).toBeNull();
});

import { indexReport, nameOf, nodeOf } from "./report";
import type { Report } from "./report";

test("names come from nodes, then observers, then a short key", () => {
  indexReport({
    meta: { generated: 0, window_h: 24, region: {} },
    nodes: [{ pk: "aa11", name: "Mont-Saint-Guibert" }],
    edges: [],
    observers: [{ id: "bb22", name: "Obs Liège" }],
  } as Report);
  expect(nameOf("aa11")).toBe("Mont-Saint-Guibert");
  expect(nameOf("bb22")).toBe("Obs Liège");
  expect(nameOf("0123456789abcdef")).toBe("01234567");
  expect(nodeOf("aa11")?.name).toBe("Mont-Saint-Guibert");
  expect(nodeOf("zz")).toBeUndefined();
});
