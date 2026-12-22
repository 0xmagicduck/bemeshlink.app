import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Shell } from "./Shell";
import { RouteProvider } from "./route";
import { EXPERT_FAMILIES, PHONE_BAR, SIMPLE_NAV, present } from "./views";
import { SHELL } from "@/test/shell";

const renderShell = () => render(<RouteProvider><Shell shell={SHELL}><p>view</p></Shell></RouteProvider>);

test("deployment links from the server appear in the menu", async () => {
  renderShell();
  await userEvent.click(within(screen.getByRole("banner")).getByRole("button", { name: "More" }));
  const menu = screen.getByRole("menu");
  expect(within(menu).getByRole("menuitem", { name: "Ideas and bugs" })).toHaveAttribute("href", "/ideas");
  expect(within(menu).getByRole("menuitem", { name: "BBS" })).toHaveAttribute("href", "https://bbs.example.org/");
  expect(within(menu).getByRole("menuitem", { name: "Install MCP" })).toHaveAttribute("href", "api.en.html#mcp");
});

test("the theme toggle flips the page theme and remembers it", async () => {
  document.documentElement.dataset.theme = "dark";
  renderShell();
  await userEvent.click(screen.getByRole("button", { name: "Light theme" }));
  expect(document.documentElement.dataset.theme).toBe("light");
  expect(localStorage.getItem("mi-theme")).toBe("light");
});

test("the other languages are linked by their code", () => {
  renderShell();
  expect(screen.getByRole("link", { name: "FR – Français" })).toHaveAttribute("href", "index.html");
});

test("Simple mode lists its destinations, Expert its four families", async () => {
  document.documentElement.dataset.mode = "simple";
  renderShell();
  const nav = screen.getByRole("navigation", { name: "Dashboard views" });
  expect(within(nav).getByRole("link", { name: "Repeaters" })).toBeInTheDocument();
  expect(within(nav).queryByRole("link", { name: "Packets" })).toBeNull();
  await userEvent.click(screen.getByRole("radio", { name: "Expert" }));
  expect(within(nav).getByRole("link", { name: "Packets" })).toBeInTheDocument();
  expect(within(nav).getByText("Traffic")).toBeInTheDocument();
});

// was test_render_embeds_view_families_and_repeater_watch (the watch: app/pwa.test.tsx)
test("Expert groups its views in families, in the page language", async () => {
  const { setLanguage } = await import("@/lib/i18n");
  const fr = (await import("../../../meshinsight/web/fr.json")).default;
  setLanguage("fr", fr);
  document.documentElement.dataset.mode = "expert";
  try {
    renderShell();
    const nav = screen.getByRole("navigation", { name: "Vues du tableau de bord" });
    const traffic = within(nav).getByText("Trafic").parentElement!;
    expect(within(traffic).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(["#packets", "#traffic", "#observers"]);
    expect(within(traffic).getByRole("link", { name: "Paquets" })).toBeInTheDocument();
  } finally {
    setLanguage("en", {});
    document.documentElement.dataset.mode = "simple";
  }
});

test("the Expert notice leaves after 9 s, as the old one did", async () => {
  const { vi } = await import("vitest");
  const { act } = await import("@testing-library/react");
  document.documentElement.dataset.mode = "simple";
  history.replaceState(null, "", "#packets");
  // motion's own frames need real timers: catch the notice's timer and run it by hand
  const timers = vi.spyOn(globalThis, "setTimeout");
  try {
    renderShell();
    expect(screen.getByRole("button", { name: "Back to Simple mode" })).toBeInTheDocument();
    const call = timers.mock.calls.find(([, ms]) => ms === 9000);
    expect(call).toBeDefined();
    act(() => { (call![0] as () => void)(); });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Back to Simple mode" })).toBeNull());
  } finally {
    timers.mockRestore();
    history.replaceState(null, "", "#");
    document.documentElement.dataset.mode = "simple";
  }
});

test.each(["simple", "expert"])("the phone bar holds four views and More, whose sheet reaches every other one (%s)", async (mode) => {
  document.documentElement.dataset.mode = mode;
  try {
    renderShell();
    const bar = screen.getByRole("navigation", { name: "Main destinations" });
    expect(within(bar).getAllByRole("link").map((a) => a.textContent)).toEqual(["Home", "Incidents", "Map", "Repeaters"]);
    await userEvent.click(within(bar).getByRole("button", { name: "More" }));
    const sheet = screen.getByRole("dialog", { name: "More" });
    const views = within(within(sheet).getByRole("navigation")).getAllByRole("link").map((a) => a.getAttribute("href"));
    const all = mode === "expert" ? EXPERT_FAMILIES.flatMap((f) => f.views) : SIMPLE_NAV.map((n) => n.view);
    expect(views).toEqual(all.filter((v) => present(v, true) && !PHONE_BAR.some((n) => n.view === v)).map((v) => `#${v}`));
    await userEvent.click(within(sheet).getByRole("link", { name: mode === "expert" ? "Packets" : "Join" }));
    expect(location.hash).toBe(mode === "expert" ? "#packets" : "#join");
    expect(within(bar).getByRole("button", { name: "More", hidden: true })).toHaveAttribute("aria-current", "page");
  } finally {
    document.documentElement.dataset.mode = "simple";
    history.replaceState(null, "", "#");
  }
});
