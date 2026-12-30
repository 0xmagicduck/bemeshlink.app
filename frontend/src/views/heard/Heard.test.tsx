import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";
import { indexReport, type Report } from "@/lib/report";
import { RouteProvider } from "@/app/route";
import { fullReport } from "@/test/fixtures";
import { Heard } from "./Heard";

const ME = "1234abcd5678ef90";
function report(): Report {
  const r = fullReport();
  r.nodes = [
    { pk: ME, name: "BE-BRU-Mine", status: "up", region: "be-bru" },
    { pk: "4e11aa22", name: "BE-BRU-Gare", status: "up", region: "be-bru" },
    { pk: "77aa", name: "Old", status: "retired" },
  ];
  r.observers = [{ id: "obs1", name: "Observer Ixelles" }];
  return r;
}
const now = () => Date.now() / 1000;
const reply = (status: number, items: unknown[] = []) =>
  vi.fn(() => Promise.resolve({ status, ok: status < 400, json: () => Promise.resolve({ data: { items } }) } as Response));

function show(hash: string, r: Report = report()) {
  history.replaceState(null, "", hash);
  indexReport(r);
  return render(<RouteProvider><Heard report={r} /></RouteProvider>);
}

afterEach(() => { localStorage.clear(); vi.unstubAllGlobals(); history.replaceState(null, "", "#"); });

test("#heard?node=<key> loads that node's receptions, names the hops and opens a repeater", async () => {
  const fetch = reply(200, [
    { feed: "collector", id: 1, ts: now() - 120, observer: "obs1", path: "4e > 77", snr: 7.25, rssi: -96 },
    { feed: "collector", id: 2, ts: now() - 60, observer: "obs2", observer_name: "Observer Uccle", path: "", snr: null, rssi: -101 },
  ]);
  vi.stubGlobal("fetch", fetch);
  show(`#heard?node=${ME}`);
  expect(screen.getByRole("combobox", { name: "Your node" })).toHaveValue("BE-BRU-Mine");
  expect(await screen.findByText("BE-BRU-Mine over the last 7 days: 2 observers, 2 receptions. Send an advert, then press the button.")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledWith(`api/v1/heard?node=${ME}`, { cache: "no-store" });
  const table = screen.getByRole("table", { name: "Receptions of your adverts" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map((r) => within(r).getAllByRole("cell").slice(1).map((c) => c.textContent))).toEqual([
    ["Observer Uccle", "Direct, no repeater", "—", "−101 dBm"],
    ["Observer Ixelles", "BE-BRU-Gare → 77", "7.3 dB", "−96 dBm"],
  ]);
  expect(within(rows[1]).getByTitle("No known repeater holds this prefix")).toHaveTextContent("77");
  await userEvent.click(within(rows[1]).getByRole("button", { name: "BE-BRU-Gare" }));
  expect(location.hash).toBe("#node=4e11aa22");
});

test("choosing a node by name keeps it in the address and in this browser", async () => {
  vi.stubGlobal("fetch", reply(200));
  show("#heard");
  const box = screen.getByRole("combobox", { name: "Your node" });
  expect(box).toHaveAccessibleDescription(/^Choose your node: type its name/);
  await userEvent.click(screen.getByRole("button", { name: "I just sent an advert" }));
  expect(box).toHaveFocus();
  expect(box).toBeInvalid();
  await userEvent.type(box, "be-bru");
  await userEvent.tab();
  expect(box).toHaveAccessibleDescription(/^Several nodes match: pick one from the list\./);
  await userEvent.clear(box);
  await userEvent.type(box, "mine");
  await userEvent.tab();
  expect(await screen.findByText("No advert from BE-BRU-Mine was heard over the last 7 days. Send one, then press the button.")).toBeInTheDocument();
  expect(location.hash).toBe(`#heard?node=${ME}`);
  expect(localStorage.getItem("mi-heard")).toBe(ME);
  await userEvent.click(screen.getByRole("button", { name: "I just sent an advert" }));
  expect(screen.getByRole("status")).toHaveTextContent("Listening for BE-BRU-Mine… Receptions usually show up within five minutes.");
});

test("a node picked in the list shows its name, and leaving the field keeps it even when two nodes share it", async () => {
  vi.stubGlobal("fetch", reply(200));
  const r = report();
  r.nodes[1].name = "BE-BRU-Mine";
  show("#heard", r);
  const box = screen.getByRole("combobox", { name: "Your node" });
  await userEvent.click(box);
  await userEvent.paste(ME);
  expect(box).toHaveValue("BE-BRU-Mine");
  await userEvent.tab();
  expect(box).toBeValid();
  expect(await screen.findByText(/^No advert from BE-BRU-Mine/)).toBeInTheDocument();
});

test("a static copy without the API says the check needs the live site", async () => {
  vi.stubGlobal("fetch", reply(404));
  show(`#heard?node=${ME}`);
  expect(await screen.findByRole("link", { name: "Open it on the live site" })).toHaveAttribute("href", "https://bemeshlink.app/#heard");
});

test("a report without nodes still offers the check, with nothing to list", () => {
  const r = report();
  r.nodes = [];
  vi.stubGlobal("fetch", reply(200));
  show("#heard", r);
  expect(screen.getByRole("combobox", { name: "Your node" })).toHaveAccessibleDescription(/^Choose your node/);
  expect(screen.queryByRole("table")).toBeNull();
});
