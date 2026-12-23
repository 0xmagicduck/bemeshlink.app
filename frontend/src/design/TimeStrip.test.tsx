import { vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { TimeStrip } from "./TimeStrip";

const T = 1_797_552_000;
const hours = Array.from({ length: 48 }, (_, i) => ({ ts: T + i * 3600, value: i === 3 ? null : 0.5, label: `hour ${i}` }));

test("one slider: arrows step an hour, Page keys a day, Escape comes back to the present", () => {
  const pick = vi.fn();
  const { rerender } = render(<TimeStrip label="Week" hours={hours} selected={hours[30].ts} onPick={pick} />);
  const slider = screen.getByRole("slider", { name: "Week" });
  expect(slider).toHaveAttribute("aria-valuenow", "30");
  expect(slider.getAttribute("aria-valuetext")).toContain("hour 30");
  fireEvent.keyDown(slider, { key: "ArrowLeft" });
  fireEvent.keyDown(slider, { key: "PageDown" });
  fireEvent.keyDown(slider, { key: "End" });
  fireEvent.keyDown(slider, { key: "Escape" });
  expect(pick.mock.calls.map(([ts]) => ts)).toEqual([hours[29].ts, hours[6].ts, hours[47].ts, null]);
  rerender(<TimeStrip label="Week" hours={hours} selected={null} onPick={pick} />);
  fireEvent.keyDown(slider, { key: "ArrowLeft" });
  expect(pick).toHaveBeenLastCalledWith(hours[47].ts);   // the first step back lands on the latest hour
  fireEvent.keyDown(slider, { key: "Home" });
  expect(pick).toHaveBeenLastCalledWith(hours[0].ts);
});

test("an hour nobody observed is hatched and a change of method is marked", () => {
  const { container } = render(<TimeStrip label="Week" hours={hours} breaks={[{ ts: hours[10].ts, label: "new method" }, { ts: hours[12].ts, label: "new method" }, { ts: hours[40].ts, label: "new method" }, { ts: T - 86400, label: "older method" }]} />);
  expect(container.querySelector('[data-i="3"] .hatch')).toBeTruthy();
  expect(container.querySelector('[data-i="10"] [data-break]')).toBeTruthy();
  expect(container.querySelectorAll("[data-break]")).toHaveLength(3);
  expect(screen.getAllByText("new method")).toHaveLength(1);   // one note, each day named once
  expect(screen.getByText("new method")).toHaveTextContent(/^\w+ \d+ and \w+ \d+new method$/);
  expect(screen.queryByText("older method")).toBeNull();   // before the strip begins: no line, no legend
  expect(screen.getByText("Not observed")).toBeInTheDocument();
});
