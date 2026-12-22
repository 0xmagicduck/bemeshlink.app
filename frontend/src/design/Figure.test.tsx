import { act, render, screen } from "@testing-library/react";
import { Figure } from "./Figure";

const fmt = (n: number) => n.toFixed(0);

function reducedMotion(on: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: on && query.includes("reduce"), media: query, onchange: null,
    addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}, dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
}

test("the first render shows the final value, never a count-up from zero", () => {
  reducedMotion(false);
  render(<Figure value={1234} format={fmt} />);
  expect(screen.getByText("1234")).toBeInTheDocument();
});

test("a missing value reads as a dash", () => {
  reducedMotion(false);
  render(<Figure value={null} format={fmt} />);
  expect(screen.getByText("—")).toBeInTheDocument();
});

test("under reduced motion a new value shows at once", () => {
  reducedMotion(true);
  const { rerender } = render(<Figure value={10} format={fmt} />);
  act(() => rerender(<Figure value={42} format={fmt} />));
  expect(screen.getByText("42")).toBeInTheDocument();
});

test("a re-render in the middle of a glide still lands on the new value", async () => {
  reducedMotion(false);
  const { rerender } = render(<Figure value={1} format={fmt} />);
  act(() => rerender(<Figure value={100} format={fmt} />));
  act(() => rerender(<Figure value={100} format={fmt} className="x" />));
  expect(await screen.findByText("100", {}, { timeout: 4000 })).toBeInTheDocument();   // frames come late on a loaded machine
});
