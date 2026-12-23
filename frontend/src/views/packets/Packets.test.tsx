import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({ ...(await real<typeof import("@/lib/engines/atlas")>()), webglAvailable: () => true }));
vi.mock("@/lib/engines/minimap", () => ({ createMiniMap: vi.fn() }));

import { createMiniMap } from "@/lib/engines/minimap";
import { RouteProvider } from "@/app/route";
import { indexReport } from "@/lib/report";
import { expertReport } from "@/test/fixtures";
import { manyPackets, packetsDoc } from "@/test/packets";
import { loadPackets } from "./data";
import { Packets } from "./Packets";

const engine = () => ({ ready: Promise.resolve(), set: vi.fn(), fit: vi.fn(), center: vi.fn(), setTheme: vi.fn(), setDepth: vi.fn(), turn: vi.fn(), destroy: vi.fn() });

async function show(hash: string, doc: unknown) {
  history.replaceState(null, "", hash);
  vi.stubGlobal("fetch", vi.fn(async () => (doc ? { ok: true, json: async () => doc } : { ok: false, status: 404 })));
  loadPackets(true);
  const e = engine();
  vi.mocked(createMiniMap).mockReset().mockReturnValue(e as never);
  const report = expertReport();
  indexReport(report);
  render(<RouteProvider><Packets report={report} /></RouteProvider>);
  return e;
}
const list = () => screen.findByRole("table", { name: "Recent packets" });
const bodyRows = (table: HTMLElement) => within(table).getAllByRole("row").filter((r) => Number(r.getAttribute("aria-rowindex")) > 1);

// the list is virtual: jsdom has no layout, so give its scrolling box a phone screen's height
beforeEach(() => {
  for (const side of ["client", "offset"] as const) {
    vi.spyOn(HTMLElement.prototype, `${side}Height`, "get").mockReturnValue(640);
    vi.spyOn(HTMLElement.prototype, `${side}Width`, "get").mockReturnValue(390);
  }
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); history.replaceState(null, "", "#"); });

test("the latest packets, newest first, with the time span they cover", async () => {
  await show("#packets", packetsDoc());
  const rows = bodyRows(await list());
  expect(rows.map((r) => within(r).getAllByRole("cell")[1].textContent)).toEqual(["Direct messageflood · a1b2c3d4", "Advertflood · ffee0000", "Tracedirect · 00112233"]);
  expect(within(rows[0]).getAllByRole("cell").slice(2).map((c) => c.textContent)).toEqual(["Gent Noord", "2", "4", "2 B", "61%"]);
  expect(within(rows[2]).getAllByRole("cell")[2]).toHaveTextContent("not stated");
  expect(screen.getByText(/^The 3 latest packets that touched the region, over the last 3 min\./)).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: /Direct message ·/ })).toBeNull();
});

test("a shared link lands on the same type, filter and packet; changing them rewrites the link", async () => {
  const e = await show("#packets?type=TXT_MSG&q=gent&h=a1b2c3d4e5f60718", packetsDoc());
  expect(bodyRows(await list())).toHaveLength(1);
  expect(within(screen.getByRole("region", { name: "Recent packets" })).getByRole("combobox", { name: "Packet type" })).toHaveValue("TXT_MSG");
  expect(screen.getByRole("searchbox", { name: "Filter packets" })).toHaveValue("gent");

  const detail = screen.getByRole("region", { name: /^Direct message · / });
  expect(detail).toHaveTextContent("Sent by Gent Noord · 2 transmissions over 2 hops · 4 receptions · path hash: 2 B · 42 payload bytes · a1b2c3d4e5f60718");
  const hops = within(detail).getByRole("list", { name: "Hops" });
  expect(hops).toHaveTextContent("BB22 Brugge Zuid 92%one candidate");
  expect(hops).toHaveTextContent("CC33 Kortrijk 61%3 candidatesor Somewhere (30%)");
  const rx = within(detail).getByRole("table", { name: "Receptions" });
  expect(within(rx).getAllByRole("row").slice(1).map((r) => within(r).getAllByRole("cell").map((c) => c.textContent)))
    .toEqual([["0 ms", "Obs Gent", "Gent Noord", "−3.5 dB", "−101 dBm"], ["850 ms", "Obs Brugge", "Brugge Zuid", "2.3 dB", "−95 dBm"], ["1.5 s", "Obs Gent", "Kortrijk", "—", "—"]]);
  expect(detail).toHaveTextContent("1 receptions far from the region not shown");
  const drawn = e.set.mock.calls.at(-1)![1] as { type: string; tip?: string }[];
  expect(drawn.find((f) => f.tip?.startsWith("Brugge Zuid · BB22 · 92%"))).toMatchObject({ type: "point", lat: 51.19, lon: 3.22 });

  await userEvent.selectOptions(within(screen.getByRole("region", { name: "Recent packets" })).getByRole("combobox", { name: "Packet type" }), "");
  expect(location.hash).toBe("#packets?q=gent&h=a1b2c3d4e5f60718");
  expect(bodyRows(await list())).toHaveLength(2);
  await userEvent.clear(screen.getByRole("searchbox", { name: "Filter packets" }));
  await userEvent.click(within(bodyRows(await list())[2]).getAllByRole("button")[0]);
  expect(location.hash).toBe("#packets?h=0011223344556677");
  expect(screen.getByRole("region", { name: /^Trace · / })).toHaveTextContent("SNR measured at each hop of the trace: 4.3 dB, −1 dB");
  await userEvent.click(within(screen.getByRole("list", { name: "Hops" })).getByRole("button", { name: "Gent Noord" }));
  expect(location.hash).toBe("#node=aa11aa11aa11");
});

test("several thousand packets stay a virtual list", async () => {
  await show("#packets", manyPackets(5000));
  const table = await list();
  expect(table).toHaveAttribute("aria-rowcount", "5001");
  expect(bodyRows(table).length).toBeLessThan(80);
});

test("without packets.json the view says the list is not available", async () => {
  await show("#packets", null);
  expect(await screen.findByText("The packet list is not available in this snapshot.")).toBeInTheDocument();
  expect(screen.queryByRole("table")).toBeNull();
});

test("a packet list whose download broke is asked for again, not remembered as missing", async () => {
  await show("#packets", null);
  vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("offline"); }));
  loadPackets(true);
  cleanup();
  render(<RouteProvider><Packets report={expertReport()} /></RouteProvider>);
  const retry = await screen.findByRole("button", { name: "Try again" });
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 404 })));
  await userEvent.click(retry);
  expect(await screen.findByText("The packet list is not available in this snapshot.")).toBeInTheDocument();
});

test("live packets have a part of their own, and the packet opened takes the focus", async () => {
  await show("#packets?part=live", packetsDoc());
  expect(screen.getByRole("region", { name: "Live packets" })).toBeInTheDocument();
  expect(screen.queryByRole("table", { name: "Recent packets" })).toBeNull();
  cleanup();
  await show("#packets?h=a1b2c3d4e5f60718", packetsDoc());
  const detail = await screen.findByRole("region", { name: /^Direct message · / });
  expect(document.activeElement).toContainElement(detail);
});
