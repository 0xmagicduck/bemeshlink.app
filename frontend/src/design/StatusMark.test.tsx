import { render, screen } from "@testing-library/react";
import { StatusMark } from "./StatusMark";

test("a status mark is named and its shape differs between states", () => {
  render(<><StatusMark status="up" /><StatusMark status="down" /></>);
  const up = screen.getByRole("img", { name: "Up" });
  const down = screen.getByRole("img", { name: "Down" });
  expect(up.dataset.shape).toBe("circle");
  expect(down.dataset.shape).toBe("cross");
});
