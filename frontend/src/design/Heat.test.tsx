import { fireEvent, render, screen } from "@testing-library/react";
import { Heat } from "./Heat";

const cols = [0, 1, 2].map((h) => ({ key: h, label: `${h} h`, title: `Monday ${h}:00` }));
const rows = [
  { key: "a", name: "Antwerp", cells: [{ value: 0.8, label: "80 relays" }, { value: 0, label: "no relay" }, { value: null, label: "not observed" }] },
  { key: "b", name: "Namur", cells: [{ value: 0.1, step: -2, label: "4 relays, 10% of usual" }, { value: 0.2, label: "9 relays" }, { value: 0.3, label: "12 relays" }] },
];

test("a level, a zero and an hour not observed are three different cells", () => {
  render(<Heat label="Activity" cols={cols} rows={rows} />);
  expect(screen.getAllByRole("gridcell").slice(0, 3).map((c) => c.dataset.state)).toEqual(["value", "zero", "none"]);
  expect(screen.getByRole("gridcell", { name: "4 relays, 10% of usual" })).toBeInTheDocument();
  expect(screen.getByRole("list", { name: "Key" })).toHaveTextContent("Not observed");
});

test("one tab stop, arrows walk the cells and the readout follows", () => {
  const { container } = render(<Heat label="Activity" cols={cols} rows={rows} />);
  const stops = () => screen.getAllByRole("gridcell").filter((c) => c.tabIndex === 0);
  expect(stops()).toHaveLength(1);
  stops()[0].focus();
  fireEvent.keyDown(document.activeElement!, { key: "ArrowDown" });
  fireEvent.keyDown(document.activeElement!, { key: "ArrowLeft" });
  expect(document.activeElement).toHaveAccessibleName("9 relays");
  expect(container.querySelector("p")).toHaveTextContent("Namur Monday 1:00 9 relays");
  expect(stops()).toEqual([document.activeElement]);
});

test("with fewer hours than before there is still one cell to tab to", () => {
  const { rerender } = render(<Heat label="Activity" cols={cols} rows={rows} />);
  rerender(<Heat label="Activity" cols={cols.slice(0, 2)} rows={rows.map((r) => ({ ...r, cells: r.cells.slice(0, 2) }))} />);
  expect(screen.getAllByRole("gridcell").filter((c) => c.tabIndex === 0)).toHaveLength(1);
});
