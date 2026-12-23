import { render, screen, within } from "@testing-library/react";
import { vi } from "vitest";
import { setLanguage } from "@/lib/i18n";
import { RouteProvider } from "@/app/route";
import fr from "../../../../meshinsight/web/fr.json";
import { Help } from "./Help";

function withMethod(html: string | null) {
  document.querySelector("template#method-text")?.remove();
  if (html === null) return;
  const t = document.createElement("template");
  t.id = "method-text";
  t.innerHTML = html;
  document.body.append(t);
}
function show(hash: string) {
  history.replaceState(null, "", hash);
  return render(<RouteProvider><Help /></RouteProvider>);
}

afterEach(() => { setLanguage("en", {}); history.replaceState(null, "", "#"); vi.restoreAllMocks(); });

test("repeater states, the glossary and the method the page embeds", () => {
  withMethod("<h2>Method</h2><h3>1. Raw packets, decoded locally</h3><p>Collectors only bring raw evidence.</p>");
  show("#help");
  const states = screen.getByRole("region", { name: "2. What do the marks mean?" });
  expect(within(states).getAllByRole("term").map((t) => t.textContent)).toEqual(
    ["Up", "Uncertain", "Likely down", "Down", "Advert only", "No longer heard"]);
  expect(states).toHaveTextContent("Silent for so long that a failure is almost certain.");
  const glossary = screen.getByRole("region", { name: "Glossary" });
  expect(within(glossary).getAllByRole("term")).toHaveLength(19);
  expect(document.getElementById("term-snr")).toHaveTextContent("SNR");
  const method = document.getElementById("method")!;
  expect(method).not.toHaveAttribute("open");
  expect(within(method).getByRole("heading", { level: 3, hidden: true })).toHaveTextContent("1. Raw packets, decoded locally");
});

test("#method lands on the method", () => {
  withMethod("<h2>Method</h2><p>Text.</p>");
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  show("#method");
  expect(scroll).toHaveBeenCalledTimes(1);
  expect(document.getElementById("method")).toHaveAttribute("open");
  expect(scroll.mock.contexts[0]).toBe(document.getElementById("method"));
});

test("in French the glossary is translated; a page without the method says so", () => {
  setLanguage("fr", fr);
  withMethod(null);
  show("#help");
  expect(screen.getByRole("region", { name: fr["Glossary"] })).toHaveTextContent(fr["Single point of failure"]);
  expect(screen.getByText(fr["The method is not included in this copy of the page." as keyof typeof fr])).toBeInTheDocument();
});

test("an unrendered page (its token still in place) says the method is missing", () => {
  withMethod("__METHOD__");
  show("#help");
  expect(screen.getByText("The method is not included in this copy of the page.")).toBeInTheDocument();
});
