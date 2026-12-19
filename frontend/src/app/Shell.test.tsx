import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Shell } from "./Shell";
import { RouteProvider } from "./route";
import { SHELL } from "@/test/shell";

const renderShell = () => render(<RouteProvider><Shell shell={SHELL}><p>view</p></Shell></RouteProvider>);

test("deployment links from the server appear in the menu", async () => {
  renderShell();
  await userEvent.click(screen.getByRole("button", { name: "More" }));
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
