import { vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { parseHash, hashFor, RouteProvider, useRoute } from "./route";

test.each([
  ["#signal", { view: "radio" }],
  ["#relays", { view: "repeaters" }],
  ["#home", { view: "overview" }],
  ["#nope", { view: "overview" }],
  ["", { view: "overview" }],
])("old link %s lands on its view", (hash, expected) => {
  expect(parseHash(hash)).toMatchObject(expected);
});

test.each([["#method", "help", "method"], ["#signal", "radio", "signal"]])("%s opens its view at its anchor", (hash, view, anchor) => {
  expect(parseHash(hash)).toMatchObject({ view, anchor });
});

test("a repeater link carries its decoded key", () => {
  expect(parseHash("#node=ab%20c")).toEqual({ node: "ab c" });
});

test("view parameters come from the query", () => {
  expect(parseHash("#map?reach=1&layer=coverage")).toMatchObject({ view: "map", params: { reach: "1", layer: "coverage" } });
});

test.each(["a&b", "C+D", "50% x", "a#b", "é ?=", "%3F"])("a filter keeps its text through the address: %s", (q) => {
  expect(parseHash(hashFor("repeaters", { q, scope: "all" }))).toMatchObject({ view: "repeaters", params: { q, scope: "all" } });
});

test("a link encoded whole by what shared it still opens its view and filters", () => {
  expect(parseHash("#map%3Freach%3D1%26layer%3Dcoverage")).toMatchObject({ view: "map", params: { reach: "1", layer: "coverage" } });
  expect(parseHash("#node%3Dab12")).toEqual({ node: "ab12" });
});

test("the skip link keeps the current view", () => {
  expect(parseHash("#content")).toBeNull();
});

test("empty parameters are left out of a link", () => {
  expect(hashFor("map", { reach: "1", x: "" })).toBe("#map?reach=1");
  expect(hashFor("overview")).toBe("#overview");
});

test("opening an Expert view in Simple mode switches to Expert", () => {
  document.documentElement.dataset.mode = "simple";
  location.hash = "";
  const { result } = renderHook(() => useRoute(), { wrapper: RouteProvider });
  expect(result.current.mode).toBe("simple");
  act(() => result.current.navigate("packets"));
  expect(result.current.view).toBe("packets");
  expect(result.current.mode).toBe("expert");
  expect(document.documentElement.dataset.mode).toBe("expert");
});

test("a repeater opens over the current view and closes back to it", () => {
  location.hash = "#map";
  const { result } = renderHook(() => useRoute(), { wrapper: RouteProvider });
  act(() => result.current.openNode("aa11"));
  expect(result.current.node).toBe("aa11");
  expect(result.current.view).toBe("map");
  act(() => result.current.leaveNode());
  expect(result.current.node).toBeNull();
  expect(location.hash).toBe("#map");
});

test("a malformed escape in a shared link still lands on its view", () => {
  expect(parseHash("#map?x=50%")).toMatchObject({ view: "map" });
});

test("a link of the page opens another view at its top; Back keeps the browser's place", () => {
  history.replaceState(null, "", "#overview");
  const top = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
  renderHook(() => useRoute(), { wrapper: RouteProvider });
  const go = (hash: string) => act(() => { history.replaceState(null, "", hash); dispatchEvent(new HashChangeEvent("hashchange")); });
  const a = Object.assign(document.createElement("a"), { href: "#join" });
  a.onclick = (e) => e.preventDefault();
  document.body.append(a);
  a.click();
  go("#join");
  expect(top).toHaveBeenCalledTimes(1);
  go("#overview");
  expect(top).toHaveBeenCalledTimes(1);
  a.remove();
  top.mockRestore();
});
