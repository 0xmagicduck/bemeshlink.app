import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { DataTable, type Column } from "./DataTable";

type Row = { pk: string; name: string; km: number | null };
const rows: Row[] = [
  { pk: "a", name: "Anderlecht", km: 4.2 },
  { pk: "b", name: "Bruges", km: null },
  { pk: "c", name: "Charleroi", km: 51 },
  { pk: "d", name: "Dinant", km: 12 },
];
const columns: Column<Row>[] = [
  { key: "name", name: "Repeater" },
  { key: "km", name: "Distance", num: true, cell: (r) => (r.km === null ? "—" : `${r.km} km`) },
];
const names = () => screen.getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell")[0].textContent);

test("a column sorts descending first, then ascending; missing values stay last", async () => {
  const onSort = vi.fn();
  render(<DataTable label="Repeaters" columns={columns} data={rows} rowKey={(r) => r.pk} onSort={onSort} />);
  const km = screen.getByRole("columnheader", { name: "Distance" });
  expect(km).toHaveAttribute("aria-sort", "none");
  await userEvent.click(within(km).getByRole("button"));
  expect(names()).toEqual(["Charleroi", "Dinant", "Anderlecht", "Bruges"]);
  expect(km).toHaveAttribute("aria-sort", "descending");
  expect(onSort).toHaveBeenLastCalledWith("km", -1);
  await userEvent.click(within(km).getByRole("button"));
  expect(names()).toEqual(["Anderlecht", "Dinant", "Charleroi", "Bruges"]);
  expect(km).toHaveAttribute("aria-sort", "ascending");
  expect(onSort).toHaveBeenLastCalledWith("km", 1);
});

test("the sort comes from the URL and follows it", () => {
  const { rerender } = render(<DataTable label="Repeaters" columns={columns} data={rows} rowKey={(r) => r.pk} sort="name" dir={1} />);
  expect(names()).toEqual(["Anderlecht", "Bruges", "Charleroi", "Dinant"]);
  rerender(<DataTable label="Repeaters" columns={columns} data={rows} rowKey={(r) => r.pk} sort="name" dir={-1} />);
  expect(names()).toEqual(["Dinant", "Charleroi", "Bruges", "Anderlecht"]);
});

test("Enter on a row's button opens it", async () => {
  const onRow = vi.fn();
  render(<DataTable label="Repeaters" columns={columns} data={rows} rowKey={(r) => r.pk} onRow={onRow} />);
  const open = screen.getByRole("button", { name: "Charleroi" });
  open.focus();
  await userEvent.keyboard("{Enter}");
  expect(onRow).toHaveBeenCalledWith("c", rows[2]);
  await userEvent.click(screen.getByRole("cell", { name: "12 km" }));
  expect(onRow).toHaveBeenLastCalledWith("d", rows[3]);
});

test("no rows says so", () => {
  render(<DataTable label="Repeaters" columns={columns} data={[]} rowKey={(r) => r.pk} />);
  expect(screen.getByRole("cell", { name: "No results" })).toBeInTheDocument();
});

test("5,000 rows draw only a window of them, and say how many there are", () => {
  // jsdom has no layout: give the scrolling box the height of a phone screen's table
  for (const side of ["client", "offset"] as const) {
    vi.spyOn(HTMLElement.prototype, `${side}Height`, "get").mockReturnValue(640);
    vi.spyOn(HTMLElement.prototype, `${side}Width`, "get").mockReturnValue(390);
  }
  const many = Array.from({ length: 5000 }, (_, i) => ({ pk: `k${i}`, name: `Node ${i}`, km: i }));
  render(<DataTable label="Repeaters" columns={columns} data={many} rowKey={(r) => r.pk} virtual />);
  const table = screen.getByRole("table", { name: "Repeaters" });
  const drawn = within(table).getAllByRole("row").filter((r) => Number(r.getAttribute("aria-rowindex")) > 1);
  expect(drawn.length).toBeGreaterThan(5);
  expect(drawn.length).toBeLessThan(80);
  expect(table).toHaveAttribute("aria-rowcount", "5001");
  expect(drawn[0]).toHaveAttribute("aria-rowindex", "2");
});

test("a long list measures its rows as drawn (a packet row on a phone is ~80 px, not 33)", () => {
  for (const side of ["client", "offset"] as const) {
    vi.spyOn(HTMLElement.prototype, `${side}Height`, "get").mockReturnValue(640);
    vi.spyOn(HTMLElement.prototype, `${side}Width`, "get").mockReturnValue(390);
  }
  vi.spyOn(HTMLTableRowElement.prototype, "getBoundingClientRect").mockReturnValue({ height: 80, width: 390 } as DOMRect);
  const many = Array.from({ length: 5000 }, (_, i) => ({ pk: `k${i}`, name: `Node ${i}`, km: i }));
  render(<DataTable label="Packets" columns={columns} data={many} rowKey={(r) => r.pk} virtual />);
  const table = screen.getByRole("table", { name: "Packets" });
  const drawn = within(table).getAllByRole("row").filter((r) => Number(r.getAttribute("aria-rowindex")) > 1);
  // 640 px of 80 px rows and 12 rows of overscan: a 33 px estimate would draw 32 rows
  expect(drawn.length).toBeLessThanOrEqual(640 / 80 + 12 + 1);
  expect(drawn[0]).toHaveAttribute("data-index", "0");
});

test("rows of different heights scroll to the end without a render loop, each measured as drawn", () => {
  for (const side of ["client", "offset"] as const) {
    vi.spyOn(HTMLElement.prototype, `${side}Height`, "get").mockReturnValue(640);
    vi.spyOn(HTMLElement.prototype, `${side}Width`, "get").mockReturnValue(390);
  }
  // a repeater's name wraps on a phone: rows are 33, 57 or 81 px tall
  const tall = (i: number) => 33 + (i % 3) * 24;
  vi.spyOn(HTMLTableRowElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLTableRowElement) {
    return { height: tall(Number(this.getAttribute("aria-rowindex")) - 2), width: 390 } as DOMRect;
  });
  let top = 0;
  vi.spyOn(HTMLElement.prototype, "scrollTop", "get").mockImplementation(() => top);
  // a browser reports each observed row's size once it is laid out, scrolling or not
  vi.stubGlobal("ResizeObserver", class {
    constructor(private report: ResizeObserverCallback) {}
    observe(target: Element) { this.report([{ target } as ResizeObserverEntry], this as unknown as ResizeObserver); }
    unobserve() {}
    disconnect() {}
  });
  const many = Array.from({ length: 700 }, (_, i) => ({ pk: `k${i}`, name: `Node ${i}`, km: i }));
  render(<DataTable label="Repeaters" columns={columns} data={many} rowKey={(r) => r.pk} virtual />);
  const table = screen.getByRole("table", { name: "Repeaters" });
  const scroller = table.parentElement!;
  const total = many.reduce((s, _, i) => s + tall(i), 0);
  for (top = 0; top < total; top += 400) act(() => { scroller.dispatchEvent(new Event("scroll")); });
  top = total - 640;
  act(() => { scroller.dispatchEvent(new Event("scroll")); });
  const drawn = within(table).getAllByRole("row").filter((r) => Number(r.getAttribute("aria-rowindex")) > 1);
  expect(drawn.at(-1)).toHaveAttribute("aria-rowindex", "701");
  expect(drawn[0]).toHaveAttribute("data-index");
  const spacers = [...table.querySelectorAll<HTMLElement>("tbody > tr[aria-hidden] td")].map((td) => parseFloat(td.style.height));
  const first = Number(drawn[0].getAttribute("aria-rowindex")) - 2;
  // the space above the drawn rows is the sum of their measured heights, not a guess
  expect(spacers[0]).toBe(many.slice(0, first).reduce((s, _, i) => s + tall(i), 0));
  vi.unstubAllGlobals();
});
