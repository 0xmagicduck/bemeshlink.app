import { render, screen } from "@testing-library/react";
import { App } from "./App";

test("the app renders its main landmark", () => {
  render(<App />);
  expect(screen.getByRole("main")).toBeInTheDocument();
});
