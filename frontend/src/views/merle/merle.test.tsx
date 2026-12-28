// The bubble, its panel and what leads to the support page (Bubble, Panel, Screen, support/threads), against a fake server.
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider, useRoute } from "@/app/route";
import { Shell } from "@/app/Shell";
import { notify } from "@/app/notice";
import { REPORT } from "@/lib/page";
import { indexReport, type Report } from "@/lib/report";
import { SHELL } from "@/test/shell";
import { Ask } from "@/views/ask/Ask";
import { restore, reset, send, setHidden } from "@/views/ask/session";
import { NodeSheet } from "@/views/node/NodeSheet";
import { MerleMark, type Mood } from "./MerleMark";
import { refreshAll } from "@/views/support/threads";
import { patchPanel, takeLink } from "./panel";

const has = vi.hoisted(() => ({ ask: true, support: true }));
vi.mock("@/lib/page", async (original) => {
  const real = await original<object>();
  return Object.defineProperties({ ...real }, {
    REPORT: { get: () => (real as { REPORT: unknown }).REPORT },
    HAS_ASK: { get: () => has.ask }, MERLE: { get: () => (has.ask ? "Merle" : "") }, HAS_SUPPORT: { get: () => has.support },
  });
});

const PK = "845452b9" + "0".repeat(56), SECRET = "s".repeat(43);
const sse = (...list: [string, object][]) => list.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
const DONE: [string, object] = ["done", { model: "m", generated: 1, cached: false, cut: false }];
type Call = { url: string; method: string; body: any; auth: string };
let calls: Call[], answer: () => object, thread: object | null;

const json = (body: object, ok = true) => ({ ok, status: ok ? 200 : 404, json: async () => body });
const stream = (...list: [string, object][]) => ({ ok: true, body: new Response(sse(...list)).body });
const mine = (state: string, ...from: string[]) => ({ state, messages: from.map((who, i) => ({ id: i + 1, from: who, at: 1, text: "It is wrong" })) });
const keepRequest = (seen = 0) => localStorage.setItem("mi-support", JSON.stringify({ v: 1, threads: [{ secret: SECRET, at: 1797534000.4, category: "data", seen }] }));
const look = () => act(async () => { document.dispatchEvent(new Event("visibilitychange")); await new Promise((r) => setTimeout(r)); });
const to = (path: string, method = "POST") => calls.filter((c) => c.url === path && c.method === method);

function Views() { const { view } = useRoute(); return <>{view === "ask" && has.ask ? <Ask /> : <p>{view}</p>}<NodeSheet report={REPORT} /></>; }
const open = (hash = "#map") => { history.replaceState(null, "", hash); return render(<RouteProvider><Shell shell={SHELL}><Views /></Shell></RouteProvider>); };
const bubble = () => screen.getByRole("button", { name: /^Ask Merle/ });
const panel = () => screen.getByRole("dialog", { name: "Merle" });
const ask = (text: string) => userEvent.type(screen.getByRole("textbox", { name: "Your question" }), text + "{Enter}");

beforeEach(() => {
  has.ask = has.support = true;
  calls = [];
  thread = null;
  answer = () => stream(["text", { t: "All **well**." }], DONE);
  REPORT.nodes = [{ pk: PK, name: "BE-LGE", status: "up", importance: 1 }] as unknown as Report["nodes"];
  indexReport(REPORT);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const call = { url, method: init.method || "GET", body: init.body ? JSON.parse(String(init.body)) : null, auth: (init.headers as Record<string, string>)?.Authorization || "" };
    calls.push(call);
    if (url === "api/v1/ask") return answer();
    if (url === "api/v1/support/thread") return thread ? json(thread) : json({ code: "unknown" }, false);
    return json({}, false);
  }));
});
afterEach(async () => {
  act(() => { reset(); setHidden(false); patchPanel({ open: false, pinned: undefined, dropped: false }); });
  localStorage.clear();
  await act(refreshAll);
  vi.unstubAllGlobals();
  history.replaceState(null, "", "#");
});

test("the four states differ in shape, without the colour or the motion, and load nothing", () => {
  const shapes = (["idle", "thinking", "answering", "off"] as Mood[]).map((mood) => {
    const { container, unmount } = render(<MerleMark mood={mood} />), html = container.innerHTML;
    unmount();
    return html.replace(/ (fill|stroke)="[^"]*"/g, "");
  });
  // the open beak is a pose of tokens.css: here it shows as its state
  expect(new Set(shapes.map((s) => (s.includes('data-mood="answering"') ? s : s.replace(/ data-mood="\w+"/, "")))).size).toBe(4);
  for (const s of shapes) expect(s).not.toMatch(/href|url\(|<image/);
});

test("there is no bubble without either service, and a way to support when only that is there", () => {
  has.ask = has.support = false;
  const { unmount } = open();
  expect(document.querySelector('[aria-expanded][title="Support"], a[title="Support"], .merle')).toBeNull();
  unmount();
  has.support = true;
  open();
  expect(screen.getByRole("link", { name: "Support" })).toHaveAttribute("href", "/support?lang=en");
  expect(document.querySelector(".merle")).toBeNull();
});

test("the bubble opens on a click only, Escape gives the focus back, and the Ask view has none", async () => {
  const { unmount } = open();
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(bubble());
  expect(panel()).toBeInTheDocument();
  expect(screen.getByText("map").closest("[aria-hidden=true]")).toBeNull();      // the page stays usable beside it
  expect(screen.getByRole("textbox", { name: "Your question" })).toHaveFocus();
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(bubble()).toHaveFocus());
  unmount();
  open("#ask");
  expect(screen.queryByRole("button", { name: "Ask Merle" })).toBeNull();
});

test("on a phone the panel is modal and does not call the keyboard", async () => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("639px"), addEventListener() {}, removeEventListener() {} }));
  open();
  await userEvent.click(bubble());
  expect(screen.queryByRole("main")).toBeNull();      // hidden from assistive technology
  expect(screen.getByRole("heading", { name: "Merle" })).toHaveFocus();
  act(() => notify("Alerts are on."));
  expect(screen.getByText("Alerts are on.").closest("[aria-hidden=true]")).toBeNull();      // what a button of the panel did is still said
  act(() => notify(null));
});

test("hidden from its menu, the bubble comes back from the site's menu", async () => {
  open();
  await userEvent.click(bubble());
  await userEvent.click(within(panel()).getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("menuitem", { name: "Hide the chat bubble" }));
  expect(screen.queryByRole("button", { name: "Ask Merle" })).toBeNull();
  expect(restore().hidden).toBe(true);
  await userEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "More" }));
  await userEvent.click(screen.getByRole("menuitem", { name: "Show the chat bubble" }));
  expect(bubble()).toBeInTheDocument();
});

test("the live region says the step then the end, never the words; the Ask view shows the same conversation", async () => {
  let out!: ReadableStreamDefaultController<Uint8Array>;
  answer = () => ({ ok: true, body: new ReadableStream<Uint8Array>({ start: (c) => { out = c; } }) });
  const write = (...list: [string, object][]) => act(async () => { out.enqueue(new TextEncoder().encode(sse(...list))); await new Promise((r) => setTimeout(r)); });
  open();
  await userEvent.click(bubble());
  await ask("Well?");
  const says = () => within(panel()).getByRole("status").textContent;
  await write(["status", { tool: "incidents" }]);
  expect(says()).toBe("I am looking at the outages");
  await write(["text", { t: "Everything works." }]);
  expect(within(panel()).getByText("Everything works.")).toBeInTheDocument();
  expect(says()).not.toContain("Everything");
  await write(DONE);
  expect(says()).toBe("Merle has answered");
  await userEvent.click(within(panel()).getByRole("button", { name: "Options" }));
  await userEvent.click(screen.getByRole("menuitem", { name: "Open the full view" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.getByRole("heading", { level: 2, name: "Well?" })).toBeInTheDocument();
});

test("a reload finds the conversation; a running turn comes back stopped, an old or broken one is dropped", async () => {
  await act(() => send("Well?"));
  expect(restore().turns).toMatchObject([{ question: "Well?", state: "done", answer: "All **well**." }]);
  const saved = JSON.parse(localStorage.getItem("mi-merle")!);
  localStorage.setItem("mi-merle", JSON.stringify({ ...saved, turns: [{ question: "a", answer: "", state: "writing" }, { nonsense: 1 }] }));
  expect(restore().turns).toMatchObject([{ state: "stopped", tools: [], actions: [] }]);
  expect(restore(Date.now() + 8 * 86400_000).turns).toEqual([]);
  localStorage.setItem("mi-merle", "{broken");
  expect(restore().turns).toEqual([]);
  act(reset);
  expect(localStorage.getItem("mi-merle")).toBeNull();
  const refused = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("private mode"); });
  await act(() => send("Still?"));
  refused.mockRestore();
});

test("the chip says what goes with a question; removed, nothing goes; a general suggestion never sends it", async () => {
  open();
  await userEvent.click(bubble());
  expect(within(panel()).getByText("About: Map & topology")).toBeInTheDocument();
  await userEvent.click(within(panel()).getByRole("button", { name: "How is the coverage computed?" }));
  await ask("Here?");
  await userEvent.click(within(panel()).getByRole("button", { name: "Do not send what I have on screen" }));
  await ask("And now?");
  expect(to("api/v1/ask").map((c) => c.body.context)).toEqual([undefined, { view: "map" }, undefined]);
});

test("asked from a repeater's sheet, the question is about that repeater", async () => {
  open(`#node=${PK}`);
  await userEvent.click(screen.getByRole("button", { name: "Ask Merle about this repeater" }));
  await userEvent.click(await within(panel()).findByRole("button", { name: "Who depends on this repeater?" }));
  expect(to("api/v1/ask")[0].body.context).toEqual({ view: "overview", relay: PK });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "BE-LGE" })).toBeNull());
});

test("an answer opens the outage it speaks of, or the hour", async () => {
  answer = () => stream(["text", { t: "Fine." }], ["actions", { items: [{ do: "hour", at: 1797534000 }, { do: "hour", at: "x" }, { do: "incident", ref: "845452b9" }] }], DONE);
  open();
  await userEvent.click(bubble());
  await userEvent.type(within(panel()).getByRole("textbox"), "What happened?{Enter}");
  await userEvent.click(await within(panel()).findByRole("button", { name: "See its outage" }));
  expect(location.hash).toBe(`#incidents?repeater=${PK}`);
  await userEvent.click(within(panel()).getByRole("button", { name: "Replay that hour" }));
  expect(location.hash).toBe("#incidents?at=1797534000");
});

test("actions come from the server's list but only for a repeater of the page", async () => {
  answer = () => stream(["text", { t: "Fine." }], ["actions", { items: [{ do: "relay", ref: "ffffffff" }, { do: "map", ref: "845452b9" }, { do: "privacy" }] }], DONE);
  open();
  await userEvent.click(bubble());
  await ask("Well?");
  expect(await within(panel()).findByRole("button", { name: "Show on the map" })).toBeInTheDocument();
  expect(within(panel()).queryByRole("button", { name: "Open its sheet" })).toBeNull();
  expect(within(panel()).getByRole("link", { name: "Privacy page" })).toHaveAttribute("href", "privacy.en.html");
  await userEvent.click(within(panel()).getByRole("button", { name: "Not useful" }));
  await userEvent.click(within(panel()).getByRole("button", { name: "Useful" }));
  expect(to("api/v1/ask/feedback").map((c) => c.body)).toEqual([{ value: "bad" }]);      // once
});

test("Merle's draft waits for the support page in this browser, and nothing leaves", async () => {
  answer = () => stream(["text", { t: "See [[845452b9]]." }], ["handoff", { category: "data", summary: "It is wrong" }], DONE);
  open();
  await userEvent.click(bubble());
  await ask("Help me");
  expect(await within(panel()).findByRole("link", { name: "Read before sending" })).toHaveAttribute("href", "/support?lang=en#draft");
  // what support.js reads: conversation()
  expect(JSON.parse(localStorage.getItem("mi-merle")!).turns.at(-1)).toMatchObject({ question: "Help me", answer: "See [[845452b9]].", context: { view: "map" }, handoff: { category: "data", summary: "It is wrong" } });
  expect(calls.filter((c) => c.url.startsWith("api/v1/support"))).toEqual([]);
});

test.each(["budget", "paused", "unavailable"])("support stays one link away when Merle answers %s", async (code) => {
  answer = () => json({ code }, false);
  open();
  await userEvent.click(bubble());
  await ask("Well?");
  expect(await within(panel()).findByText(/You can still write to support/)).toBeInTheDocument();
  expect(within(panel()).getByRole("link", { name: "Write to support" })).toHaveAttribute("href", "/support?lang=en#new");
});

test("an old link to a request opens the support page, its secret after the #", () => {
  const replace = vi.fn();
  for (const hash of [`#support=${SECRET}`, `#support%3D${SECRET}`, "#support", "#support-us", "#map"]) {
    vi.stubGlobal("location", { hash, replace });
    takeLink();
  }
  has.support = false;
  vi.stubGlobal("location", { hash: "#support", replace });
  takeLink();
  expect(replace.mock.calls.flat()).toEqual([`/support?lang=en#support=${SECRET}`, `/support?lang=en#support=${SECRET}`, "/support?lang=en"]);
});

test("an agent's answer puts a dot on the bubble until it is read on the support page", async () => {
  thread = mine("waiting", "visitor");
  keepRequest();
  open();
  await look();
  await userEvent.click(bubble());
  expect(within(panel()).getByRole("link", { name: /Wrong data .*Waiting/ })).toHaveAttribute("href", "/support?lang=en#request-1797534000");
  thread = mine("answered", "visitor", "agent");
  await look();
  await waitFor(() => expect(bubble()).toHaveAccessibleName("Ask Merle. New reply"));
  expect(within(panel()).getByRole("link", { name: /Wrong data .*New reply/ })).toBeInTheDocument();
  keepRequest(2);
  await look();
  expect(bubble()).toHaveAccessibleName("Ask Merle");
  expect(within(panel()).getByRole("link", { name: /Wrong data .*Answered/ })).toBeInTheDocument();
  const read = to("api/v1/support/thread", "GET");
  expect(read.length).toBeGreaterThan(2);
  expect(read.every((c) => c.auth === `Bearer ${SECRET}`)).toBe(true);
  expect(calls.some((c) => c.url.includes(SECRET))).toBe(false);
});

test("a request the server no longer has is not shown, nor asked for again", async () => {
  keepRequest();
  open();
  await look();
  await look();
  await userEvent.click(bubble());
  expect(within(panel()).queryByRole("list", { name: "My requests" })).toBeNull();
  expect(to("api/v1/support/thread", "GET").length).toBeLessThan(3);
});
