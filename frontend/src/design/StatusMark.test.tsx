import { render, screen } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { STATUSES, statusOf } from "@/lib/status";
import { StatusMark } from "./StatusMark";

test("a status mark is named and its shape differs between states", () => {
  render(<><StatusMark status="up" /><StatusMark status="down" /></>);
  const up = screen.getByRole("img", { name: "Up" });
  const down = screen.getByRole("img", { name: "Down" });
  expect(up.dataset.shape).toBe("circle");
  expect(down.dataset.shape).toBe("cross");
});

test("no two states share a colour or a shape, in light or in dark", () => {
  const css = readFileSync("../meshinsight/web/theme.css", "utf8");
  for (const name of ["--good", "--warning", "--serious", "--critical"]) expect(css.match(new RegExp(`${name}: #`, "g"))).toHaveLength(2);
  const [light, dark] = [0, 1].map((k) => ["--good", "--warning", "--serious", "--critical"].map((n) => [...css.matchAll(new RegExp(`${n}: (#\\w+)`, "g"))][k][1]));
  expect(new Set(light).size).toBe(4);
  expect(new Set(dark).size).toBe(4);
  expect(new Set(STATUSES.map((s) => statusOf(s).shape)).size).toBe(STATUSES.length);
});
