import { render, screen, within } from "@testing-library/react";
import { Kpis, Section, ViewPage } from "./ViewPage";

test("a view page names itself, its sections and its key figures", () => {
  render(
    <ViewPage title="Traffic & airtime" lede="Packets the observers heard." actions={<button type="button">Export</button>}>
      <Kpis items={[
        { label: "Regional relays", value: "1,204", note: "last 24 h" },
        { label: "Down", value: "3", tone: "critical" },
      ]} />
      <Section title="Relays per hour" id="relays" aside="UTC">chart</Section>
    </ViewPage>,
  );
  expect(screen.getByRole("heading", { level: 1, name: "Traffic & airtime" })).toBeInTheDocument();
  expect(screen.getByText("Packets the observers heard.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Export" })).toBeInTheDocument();
  const section = screen.getByRole("region", { name: "Relays per hour" });
  expect(section).toHaveAttribute("id", "relays");
  expect(within(section).getByText("UTC")).toBeInTheDocument();
  const figures = screen.getByRole("list", { name: "Key figures" });
  expect(within(figures).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Regional relays1,204last 24 h", "Down3"]);
  expect(within(figures).getByText("3").closest("[data-tone]")).toHaveAttribute("data-tone", "critical");
});
