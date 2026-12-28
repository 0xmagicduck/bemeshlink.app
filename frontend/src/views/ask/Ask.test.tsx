import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { RouteProvider, parseHash } from "@/app/route";
import { Shell } from "@/app/Shell";
import { REPORT } from "@/lib/page";
import { indexReport, type Report } from "@/lib/report";
import { SHELL } from "@/test/shell";
import { AiNote } from "./AiNote";
import { Ask } from "./Ask";
import { events, reset, send } from "./session";

vi.mock("@/lib/page", async (original) => ({ ...await original<object>(), HAS_ASK: true, MERLE: "Merle" }));

const PK = "845452b9" + "0".repeat(56);
const sse = (...list: [string, object][]) => list.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
/** A server whose answer the test writes piece by piece. */
function server() {
  let out!: ReadableStreamDefaultController<Uint8Array>;
  const body = new ReadableStream<Uint8Array>({ start: (c) => { out = c; } });
  const fetch = vi.fn(async (_url: string, _init: RequestInit) => ({ ok: true, body }));
  vi.stubGlobal("fetch", fetch);
  return { fetch, write: (text: string) => act(async () => out.enqueue(new TextEncoder().encode(text))), end: () => act(async () => out.close()) };
}
const open = () => render(<RouteProvider><Ask /></RouteProvider>);
const asked = (call: any) => JSON.parse(call[1].body);

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn();
  history.replaceState(null, "", "#ask");
  REPORT.summary = { problems: [{ severity: "critical", nodes: [PK] }] };
  REPORT.nodes = [{ pk: PK, name: "<b>BE-LGE</b>", status: "down" }] as unknown as Report["nodes"];
  indexReport(REPORT);
});
afterEach(() => { act(reset); vi.unstubAllGlobals(); });

test("events cut anywhere in the stream are put back together", () => {
  const all = sse(["text", { t: "é\n" }], ["done", { model: "m" }]);
  for (let i = 0; i <= all.length; i++) {
    const [a, rest] = events(all.slice(0, i)), [b, left] = events(rest + all.slice(i));
    expect([...a, ...b].map((e) => e.event)).toEqual(["text", "done"]);
    expect(left).toBe("");
  }
});

test("a question streams its steps, its answer, its sources and its model; a repeater opens its sheet", async () => {
  const s = server();
  open();
  await userEvent.type(screen.getByRole("textbox", { name: "Your question" }), "What is down?{Enter}");
  expect(asked(s.fetch.mock.calls[0])).toEqual({ question: "What is down?", lang: "en", history: [] });
  await s.write(sse(["status", { tool: "incidents" }]));
  expect(screen.getByRole("status")).toHaveTextContent("I am looking at the outages");
  await s.write(sse(["text", { t: "Let me look" }], ["discard", {}], ["text", { t: "**One** is down: [[8454" }]));
  expect(screen.queryByText(/Let me look|8454/)).toBeNull();
  await s.write(sse(["text", { t: "52b9]].\n- <img src=x onerror=alert(1)>" }],
    ["sources", { items: [{ href: "#repeaters", label: "repeaters" }, { href: "javascript:alert(1)", label: "bad" }, { href: "//evil.example", label: "worse" },
      { href: "https://github.com/0xmagicduck/bemeshlink.app/blob/main/README.md#le-score", label: "Le score" }, { href: "https://github.com/evil/x", label: "other" },
      { href: "https://docs.meshcore.io/faq/#37-q-x", label: "MeshCore" }, { href: "https://docs.meshcore.io.evil.example/faq/", label: "fake" }] }],
    ["done", { model: "claude-opus-5-5", generated: 1766400000, cached: false, cut: false }]));
  await s.end();
  expect(document.querySelector("img")).toBeNull();
  expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
  expect(within(screen.getByRole("list", { name: "Sources" })).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["#repeaters", "https://github.com/0xmagicduck/bemeshlink.app/blob/main/README.md#le-score",
    "https://docs.meshcore.io/faq/#37-q-x"]);
  expect(screen.getByText(/Written by claude-opus-5-5 from the figures of/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: /<b>BE-LGE<\/b>/ }));
  expect(location.hash).toBe(`#node=${PK}`);
});

test("the next question carries the answered ones only; a new conversation forgets them", async () => {
  const s = server();
  open();
  await userEvent.click(screen.getByRole("button", { name: "Which important repeaters are down?" }));
  await s.write(sse(["text", { t: "None." }], ["done", { model: "m", generated: 1 }]));
  await s.end();
  const lost = server();
  await userEvent.type(screen.getByRole("textbox"), "Sure?{Enter}");
  expect(asked(lost.fetch.mock.calls[0]).history).toEqual([{ role: "user", text: "Which important repeaters are down?" }, { role: "assistant", text: "None." }]);
  await lost.end();
  expect(screen.getAllByText("The connection was lost. Try again.").length).toBeGreaterThan(0);
  const third = server();
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));      // not to be typed again
  expect(asked(third.fetch.mock.calls[0])).toMatchObject({ question: "Sure?", history: [{}, {}] });
  await userEvent.click(screen.getByRole("button", { name: "Clear the conversation" }));
  expect(screen.queryByText("None.")).toBeNull();
  await third.write(sse(["text", { t: "late" }]));
  expect(screen.queryByText("late")).toBeNull();
});

test("stop ends the request", async () => {
  const s = server();
  open();
  await userEvent.type(screen.getByRole("textbox"), "Why?{Enter}");
  await userEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(s.fetch.mock.calls[0][1].signal!.aborted).toBe(true);
  expect(screen.getByRole("status")).toHaveTextContent("Stopped.");
  expect(screen.getByRole("textbox")).toHaveFocus();
});

test("a question sent while another one runs waits in the field", async () => {
  const s = server();
  open();
  await userEvent.type(screen.getByRole("textbox"), "One?{Enter}");
  await act(async () => { send("Two?"); });
  expect(s.fetch).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("textbox")).toHaveValue("Two?");
});

test("a spent budget is said in plain words", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, json: async () => ({ code: "budget" }) })));
  open();
  await userEvent.type(screen.getByRole("textbox"), "Why?{Enter}");
  expect((await screen.findAllByText(/reached its budget/)).length).toBeGreaterThan(0);
});

test("Ask is in both navigations and in the search, and nowhere without the assistant", async () => {
  const s = server();
  document.documentElement.dataset.mode = "simple";
  render(<RouteProvider><Shell shell={SHELL}><p>view</p></Shell></RouteProvider>);
  const nav = screen.getByRole("navigation", { name: "Dashboard views" });
  expect(within(nav).getAllByRole("link", { name: /Ask/ }).length).toBeGreaterThan(0);
  await userEvent.keyboard("{Control>}k{/Control}");
  await userEvent.type(screen.getByRole("combobox", { name: "Search" }), "why is it slow");
  await userEvent.click(screen.getByRole("option", { name: /Ask: why is it slow/ }));
  expect(location.hash).toBe("#ask");
  expect(asked(s.fetch.mock.calls.find((c) => c[0] === "api/v1/ask")).question).toBe("why is it slow");
  expect(parseHash("#ask", true, false)).toMatchObject({ view: "overview" });
});

const texts = (t: string) => ({ fr: t, nl: t, en: t });
const file = (expires: number) => ({ schema: 1, items: { brief: { headline: texts("Two regions are quiet"), what: texts("[[845452b9]] is down"), where: null,
  causes: [{ text: texts("Power"), evidence: "e1" }], actions: [], confidence: "low", generated: expires - 3600, expires } } });

test.each([[true, 3600], [false, -1]])("the AI note is shown: %s when it expires in %s s", async (shown, left) => {
  const fetch = vi.fn(async () => ({ ok: true, json: async () => file(Date.now() / 1000 + left) }));
  vi.stubGlobal("fetch", fetch);
  const { container } = render(<RouteProvider><AiNote generated={1} /></RouteProvider>);
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  if (shown) {
    expect(await screen.findByText("Two regions are quiet")).toBeInTheDocument();
    expect(screen.getByText(/Written by AI from the figures of .* · low confidence/)).toBeInTheDocument();
  } else { await act(async () => {}); expect(container).toBeEmptyDOMElement(); }
});

test("without the assistant the AI file is never asked for", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<RouteProvider><AiNote generated={1} enabled={false} /></RouteProvider>);
  expect(fetch).not.toHaveBeenCalled();
});
