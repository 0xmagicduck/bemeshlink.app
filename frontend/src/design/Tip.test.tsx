import { act, fireEvent, render, screen } from "@testing-library/react";
import { useTip, TipRow } from "./Tip";

function Probe() {
  const [tip, bind] = useTip();
  return (
    <div>
      <button type="button" {...bind(() => <><b>Anderlecht</b><TipRow k="SNR" v="4 dB" /></>)}>mark</button>
      <p>elsewhere</p>
      {tip}
    </div>
  );
}

// jsdom's PointerEvent drops pointerType: carry it on the event the way browsers do. React derives
// pointerleave from pointerout, so a leave is sent as one.
const pointer = (type: string, el: Element, pointerType: string) => {
  const native = type === "pointerleave" ? "pointerout" : type;
  const ev = new MouseEvent(native, { bubbles: true, clientX: 10, clientY: 10, relatedTarget: document.body });
  Object.defineProperty(ev, "pointerType", { value: pointerType });
  act(() => { el.dispatchEvent(ev); });
};

test("a mouse shows the tip while it hovers and hides it on leave", () => {
  render(<Probe />);
  const mark = screen.getByRole("button", { name: "mark" });
  pointer("pointermove", mark, "mouse");
  expect(screen.getByRole("tooltip")).toHaveTextContent("AnderlechtSNR4 dB");
  pointer("pointerleave", mark, "mouse");
  expect(screen.queryByRole("tooltip")).toBeNull();
});

test("a tap pins the tip; Escape or a tap elsewhere closes it", () => {
  render(<Probe />);
  const mark = screen.getByRole("button", { name: "mark" });
  pointer("pointerup", mark, "touch");
  expect(screen.getByRole("tooltip")).toBeInTheDocument();
  pointer("pointerleave", mark, "mouse");   // a pinned tip ignores the mouse
  expect(screen.getByRole("tooltip")).toBeInTheDocument();
  fireEvent.keyDown(document, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).toBeNull();
  pointer("pointerup", mark, "touch");
  pointer("pointerup", screen.getByText("elsewhere"), "touch");
  expect(screen.queryByRole("tooltip")).toBeNull();
});
