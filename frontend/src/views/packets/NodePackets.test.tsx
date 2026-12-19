import { render, screen } from "@testing-library/react";
import { vi } from "vitest";
import { packetsDoc } from "@/test/packets";
import { loadPackets } from "./data";
import { NodePackets } from "./NodePackets";

function show(pk: string) {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => packetsDoc() })));
  loadPackets(true);
  render(<NodePackets pk={pk} />);
}
afterEach(() => vi.unstubAllGlobals());

test("a repeater's latest packets say whether it sent or relayed them, and link to each", async () => {
  show("bb22bb22bb22");
  const links = await screen.findAllByRole("link");
  expect(links.map((a) => a.getAttribute("href"))).toEqual(["#packets?h=a1b2c3d4e5f60718", "#packets?h=ffee000011112222"]);
  // a runner-up is not on the path: the trace that names it second is not listed
  expect(links[0].parentElement).toHaveTextContent(/Direct message relayed \(92%\)$/);
  expect(links[1].parentElement).toHaveTextContent(/Advert sent$/);
});

test("a repeater in none of them says so", async () => {
  show("ffffffff");
  expect(await screen.findByText("None among the latest packets kept.")).toBeInTheDocument();
});
