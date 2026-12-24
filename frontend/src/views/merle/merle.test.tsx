// The bubble, its panel and a request to a person (Bubble, Panel, Screen, support/Form, support/Thread), against a fake server.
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
import { patchPanel } from "./panel";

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
let calls: Call[], answer: () => object, thread: any;

const json = (body: object, ok = true) => ({ ok, status: ok ? 200 : 404, json: async () => body });
const stream = (...list: [string, object][]) => ({ ok: true, body: new Response(sse(...list)).body });
const human = (id: number, text: string) => ({ id, from: "human", at: 2, text });
const mine = (over = {}) => ({ state: "waiting", category: "data", lang: "en", created: 1, updated: 1, closed_by: null, expires: null, notify: false,
  sent: {}, messages: [{ id: 1, from: "visitor", at: 1, text: "It is wrong" }], ...over });
const to = (path: string, method = "POST") => calls.filter((c) => c.url === path && c.method === method);

function Views() { const { view } = useRoute(); return <>{view === "ask" && has.ask ? <Ask /> : <p>{view}</p>}<NodeSheet report={REPORT} /></>; }
const open = (hash = "#map") => { history.replaceState(null, "", hash); return render(<RouteProvider><Shell shell={SHELL}><Views /></Shell></RouteProvider>); };
const bubble = () => screen.getByRole("button", { name: /^Ask Merle/ });
const panel = () => screen.getByRole("dialog", { name: /^(Merle|Help)$/ });      // Merle heads its own conversation only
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
    if (url === "api/v1/support" && call.method === "GET") return json({ typical_h: null, retention_days: 90, accepting: true });
    if (url === "api/v1/support") return json(thread = mine({ category: call.body.category, messages: [{ id: 1, from: "visitor", at: 1, text: call.body.message }] }));
    if (url.startsWith("api/v1/support/thread")) {
      if (!thread) return json({ code: "unknown" }, false);
      if (call.method === "DELETE") { thread = null; return json({ ok: true }); }
      if (url.endsWith("/close")) thread = { ...thread, state: "closed", closed_by: "visitor", expires: 9e8 };
      return json(thread);
    }
    return json({}, false);
  }));
});
afterEach(async () => {
  act(() => { reset(); setHidden(false); patchPanel({ open: false, screen: "chat", form: null, thread: undefined, pinned: undefined, dropped: false }); });
  // forget the requests the module keeps: the server no longer has them
  thread = null;
  const { useKnown: _, refreshAll } = await import("@/views/support/threads");
  await act(async () => { refreshAll(); await new Promise((r) => setTimeout(r)); });
  vi.unstubAllGlobals();
  history.replaceState(null, "", "#");
});

test("the five states differ in shape, without the colour or the motion, and load nothing", () => {
  const shapes = (["idle", "thinking", "answering", "human", "off"] as Mood[]).map((mood) => {
    const { container, unmount } = render(<MerleMark mood={mood} />), html = container.innerHTML;
    unmount();
    return html.replace(/ (fill|stroke)="[^"]*"/g, "");
  });
  // the open beak is a pose of tokens.css: here it shows as its state
  expect(new Set(shapes.map((s) => (s.includes('data-mood="answering"') ? s : s.replace(/ data-mood="\w+"/, "")))).size).toBe(5);
  for (const s of shapes) expect(s).not.toMatch(/href|url\(|<image/);
});

test("there is no bubble without either service, and no Merle when only a person answers", async () => {
  has.ask = has.support = false;
  const { unmount } = open();
  expect(document.querySelector('[aria-expanded][title="Help"], .merle')).toBeNull();
  unmount();
  has.support = true;
  open();
  await userEvent.click(screen.getByRole("button", { name: "Help" }));
  expect(screen.getByRole("dialog", { name: "Help" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Write to a person" })).toBeInTheDocument();
  expect(document.querySelector(".merle")).toBeNull();
  expect(screen.queryByText(/Anthropic/)).toBeNull();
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

test("the draft is read, changed and confirmed before anything leaves, and what leaves is what was shown", async () => {
  answer = () => stream(["text", { t: "See [[845452b9]]." }], ["handoff", { category: "data", summary: "It is wrong" }], DONE);
  open();
  await userEvent.click(bubble());
  await ask("Help me");
  await userEvent.click(await within(panel()).findByRole("button", { name: "Read before sending" }));
  const form = within(panel());
  expect(form.getByRole("combobox", { name: "Subject" })).toHaveValue("data");
  await userEvent.type(form.getByRole("textbox", { name: "Your message" }), " here");
  await userEvent.type(form.getByRole("textbox", { name: /Another way/ }), "me@example.org");
  const plate = within(form.getByRole("region", { name: "What will be sent" }));
  for (const text of ["It is wrong here", "me@example.org", "Help me", "See BE-LGE."]) expect(plate.getByText(text)).toBeInTheDocument();
  await userEvent.click(plate.getByRole("checkbox", { name: "Include what I have on screen" }));
  expect(calls.filter((c) => c.url.startsWith("api/v1/support") && c.method !== "GET")).toEqual([]);
  await userEvent.click(form.getByRole("button", { name: "Send to a person" }));
  const [{ body }] = to("api/v1/support");
  expect(body).toEqual({ secret: expect.stringMatching(/^[\w-]{43}$/), category: "data", message: "It is wrong here", contact: "me@example.org", lang: "en",
    transcript: [{ role: "user", text: "Help me" }, { role: "assistant", text: "See BE-LGE." }] });
  expect(await form.findByText(/Nobody has answered yet/)).toHaveTextContent("No delay is promised.");
  expect(JSON.parse(localStorage.getItem("mi-support")!).threads).toMatchObject([{ secret: body.secret, category: "data" }]);
  expect(calls.every((c) => !c.url.includes(body.secret))).toBe(true);
});

test("without the conversation, it is neither shown nor sent; an empty message is refused in place", async () => {
  await act(() => send("Secret question"));
  open("#overview");
  await userEvent.click(bubble());
  await userEvent.click(within(panel()).getByRole("button", { name: "Talk to a person" }));
  await userEvent.click(within(panel()).getByRole("checkbox", { name: "Include the conversation with Merle" }));
  expect(within(panel()).queryByText("Secret question")).toBeNull();
  await userEvent.click(within(panel()).getByRole("button", { name: "Send to a person" }));
  const field = within(panel()).getByRole("textbox", { name: "Your message" });
  expect(field).toHaveFocus();
  expect(field).toHaveAccessibleDescription("Write your message first.");
  await userEvent.type(field, "Hello");
  await userEvent.click(within(panel()).getByRole("button", { name: "Send to a person" }));
  expect(Object.keys(to("api/v1/support")[0].body).sort()).toEqual(["category", "lang", "message", "secret"]);
});

test("the same request sent again after a lost answer keeps its secret", async () => {
  const { create } = await import("@/views/support/threads");
  const real = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
  const request = { category: "help" as const, message: "Hi", lang: "en" };
  const lost = globalThis.fetch as ReturnType<typeof vi.fn>;
  expect(await create(request)).toEqual({ code: "network" });
  vi.stubGlobal("fetch", real);
  await act(async () => { await create(request); });
  expect(to("api/v1/support")[0].body.secret).toBe(JSON.parse(lost.mock.calls[0][1].body).secret);
});

test("a request that arrived although its answer was lost is known here, so that its writer can read and delete it", async () => {
  const { create } = await import("@/views/support/threads");
  const real = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit = {}) => {
    const reply = await real(url, init);
    if (init.method === "POST") throw new Error("connection reset");
    return reply;
  }));
  let sent: Awaited<ReturnType<typeof create>>;
  await act(async () => { sent = await create({ category: "help", message: "Hi", lang: "en" }); });
  const [{ body }] = to("api/v1/support");
  expect(sent!).toEqual({ secret: body.secret, code: "" });
  expect(JSON.parse(localStorage.getItem("mi-support")!).threads[0].secret).toBe(body.secret);
});

test.each(["budget", "paused", "unavailable"])("a person stays two actions away when Merle answers %s", async (code) => {
  answer = () => json({ code }, false);
  open();
  await userEvent.click(bubble());
  await ask("Well?");
  expect(await within(panel()).findByText(/You can still write to a person/)).toBeInTheDocument();
  await userEvent.click(within(panel()).getByRole("button", { name: "Talk to a person" }));
  expect(within(panel()).getByRole("heading", { name: "Write to a person" })).toHaveFocus();
  expect(screen.queryByRole("dialog", { name: "Merle" })).toBeNull();      // a form to a person stands under neither its name nor its face
  expect(panel().querySelector(".merle")).toBeNull();
});

test("a private link opens the request and leaves the address at once; a reply is a person's, and plain text", async () => {
  thread = mine({ state: "answered", messages: [...mine().messages, { ...human(2, "Try again."), ai: true }, human(3, "<img src=x> see https://evil.example")] });
  open(`#support=${SECRET}`);
  expect(location.hash).toBe("#overview");
  expect(await within(panel()).findByText("<img src=x> see https://evil.example")).toBeInTheDocument();
  expect(within(panel()).getByText(/Written by a person/)).toBeInTheDocument();
  expect(within(panel()).getByText(/Prepared with AI, read and sent by a person/)).toBeInTheDocument();
  expect(document.querySelector("img")).toBeNull();
  expect(within(panel()).queryByRole("link")).toBeNull();
  expect(calls.filter((c) => c.url.startsWith("api/v1/support/thread")).every((c) => c.auth === `Bearer ${SECRET}`)).toBe(true);
  expect(calls.some((c) => c.url.includes(SECRET))).toBe(false);
  await waitFor(() => expect(JSON.parse(localStorage.getItem("mi-support")!).threads[0].seen).toBe(3));

  await userEvent.click(within(panel()).getByRole("button", { name: "Close the request" }));
  expect(await within(panel()).findByText(/You closed this request/)).toHaveTextContent("It will be deleted on");
  expect(within(panel()).queryByRole("textbox")).toBeNull();
  await userEvent.click(within(panel()).getByRole("button", { name: "Delete" }));
  await userEvent.click(within(panel()).getByRole("button", { name: "Delete the request" }));
  expect(to("api/v1/support/thread", "DELETE")).toHaveLength(1);
  await waitFor(() => expect(localStorage.getItem("mi-support")).toBeNull());
});

test("an unread reply puts a dot on the bubble, until it is read", async () => {
  thread = mine();
  open(`#support=${SECRET}`);
  await within(panel()).findByText("It is wrong");
  await userEvent.keyboard("{Escape}");
  thread = { ...thread, state: "answered", messages: [...thread.messages, human(2, "Fixed.")] };
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  await waitFor(() => expect(bubble()).toHaveAccessibleName("Ask Merle. New reply"));
  await userEvent.click(bubble());
  await waitFor(() => expect(bubble()).toHaveAccessibleName("Ask Merle"));
});

test("a person is said to handle a request only once one answered, and may open a closed one again", async () => {
  thread = mine();
  open(`#support=${SECRET}`);
  await within(panel()).findByText(/Nobody has answered yet/);
  expect(within(panel()).queryByText(/is handling this/)).toBeNull();
  await userEvent.click(within(panel()).getByRole("button", { name: "Close the request" }));
  await within(panel()).findByText(/You closed this request/);
  expect(within(panel()).queryByText(/is handling this/)).toBeNull();
  await userEvent.keyboard("{Escape}");
  thread = { ...thread, state: "answered", closed_by: null, expires: null, messages: [...thread.messages, human(2, "One more thing.")] };
  await act(async () => { document.dispatchEvent(new Event("visibilitychange")); });
  await waitFor(() => expect(bubble()).toHaveAccessibleName("Ask Merle. New reply"));
  location.hash = "#support";      // what its notification opens
  await waitFor(panel);
  expect(await within(panel()).findByText("One more thing.")).toBeInTheDocument();
  expect(within(panel()).getByText("A person is handling this")).toBeInTheDocument();
});

test("a request the server no longer has is said to be gone", async () => {
  open(`#support=${SECRET}`);
  expect(await within(panel()).findByText("This request no longer exists.")).toBeInTheDocument();
  expect(localStorage.getItem("mi-support")).toBeNull();
});
