import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouteProvider } from "@/app/route";
import { indexReport, type Report } from "@/lib/report";
import { bareReport, expertReport } from "@/test/fixtures";
import { Quality } from "./Quality";

function show(report: Report, part = "") {
  cleanup();
  history.replaceState(null, "", part ? `#quality?part=${part}` : "#quality");
  indexReport(report);
  return render(<RouteProvider><Quality report={report} /></RouteProvider>);
}
const section = (name: string) => screen.getByRole("region", { name });

afterEach(() => history.replaceState(null, "", "#"));

test("the resolver's figures, the sources, the collisions and the clocks read the report", async () => {
  show(expertReport());
  expect(screen.getByText("93% of hops are attributed to a repeater with at least 90% certainty.")).toBeInTheDocument();
  expect(section("Hop ambiguity by hash size")).toHaveTextContent("61% of hops have a single candidate");

  const check = section("Hop attribution, checked");
  expect(check).toHaveTextContent("400 packets whose 7,276 hops are known for sure (2- or 3-byte hashes, one candidate each) are cut back to 1 byte and resolved again, without their own share of the link memory. 100% of those hops then match several repeaters.");
  expect(within(check).getByText("Right repeater, joint path").nextSibling).toHaveTextContent("96.9%");
  expect(within(check).getByText("Calibration error (ECE)").nextSibling).toHaveTextContent("1%");
  expect(within(check).getByRole("img", { name: "Reliability: share of hops resolved right against the confidence given, 8 confidence classes." })).toBeInTheDocument();
  expect(section("Link plausibility by distance")).toHaveTextContent("Learned from 5,732 links between 1,387 located nodes, seen on unambiguous hops only. A node without a position counts as 0.4% of a next-door neighbour (it was 24% in version 1). Relays absent from the directory: 1.3%. Room servers relay 13% as often as repeaters.");

  expect(within(section("Hop ambiguity by hash size")).getByRole("img", { name: "1-byte hops: 100% · 2-byte hops: 3.5% · 3-byte hops: 6.2%" })).toBeInTheDocument();
  show(expertReport(), "sources");
  expect(within(screen.getByRole("list", { name: "Key figures" })).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["Other radio settings6,524", "Local transmissions excluded11.2k"]);

  show(expertReport(), "prefixes");
  const coll = section("Hash collisions near the region");
  expect(screen.getByRole("article")).toHaveTextContent("691 of the 693 repeaters share their 1-byte hash with another node. With 2 bytes, only 12 do. Counted within 177 km.");
  const pair = within(coll).getAllByRole("row")[1];
  expect(pair).toHaveTextContent(/^2 BDEAD/);
  await userEvent.click(within(pair).getAllByRole("button")[0]);
  expect(location.hash).toBe("#node=dead9e9d25cff2047a73e4b3047bfa080ec9b38d170b29c716f6b02996c4bb7e");

  show(expertReport(), "clocks");
  const clocks = section("Repeater clocks");
  expect(clocks).toHaveTextContent("285 ok · 8 drifting · 118 wrong · 16 reset at a reboot · 110 never set, over the regional repeaters that sent a signed advert in the last 7 days.");
  const drift = within(clocks).getByRole("row", { name: /73s\.be/ });
  expect(within(drift).getAllByRole("cell").map((c) => c.textContent)).toEqual(["73s.be repeater_6 ON7BT", "32 min ahead", "32 min ahead", "18 min", "+377.9 s/d", "0", "—", "60"]);
  expect(within(clocks).getAllByRole("row")[1]).toHaveTextContent("BE-MLO-RAUW-ESP-03");

  show(expertReport(), "prefixes");
  expect(section("Prefix occupancy")).toHaveTextContent(/^Prefix occupancyAt the centre of the region: \d+ first bytes free/);
  expect(within(section("Prefix occupancy")).getAllByRole("button", { pressed: false })).toHaveLength(256);
});

test("a small instance without the resolver's sections shows each one empty, without throwing", () => {
  show(bareReport());
  expect(screen.getAllByText("Not in this snapshot.")).toHaveLength(2);
  expect(screen.getByText("No learned prior in this snapshot.")).toBeInTheDocument();
  show(bareReport(), "prefixes");
  expect(screen.queryByRole("region", { name: "Prefix occupancy" })).toBeNull();
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
  show(bareReport(), "clocks");
  expect(screen.getByText("Not in this snapshot.")).toBeInTheDocument();
  show(bareReport(), "sources");
  expect(within(section("Sources")).getByRole("cell", { name: "No results" })).toBeInTheDocument();
});

test("sources show the window's own counts when the report carries them", () => {
  const report = expertReport();
  (report.meta as Record<string, unknown>).sources = [
    { source: "mqtt", window_new_packets: 1200, window_observations: 5400, window_decode_errors: 0, window_hash_mismatch: 2, observers: 12, observers_only_here: 3, last_reception: 1797590428 },
    { source: "corescope", window_new_packets: 0, window_observations: 0, window_decode_errors: 0, window_hash_mismatch: 0, observers: 0, observers_only_here: 0, last_reception: null }];
  show(report, "sources");
  expect(screen.getByText("2 sources feed this page.")).toBeInTheDocument();
  expect(within(screen.getByRole("row", { name: /mqtt/ })).getAllByRole("cell").slice(2).map((c) => c.textContent)).toEqual(["1,200", "5,400", "12", "3", "0", "2"]);
  expect(within(screen.getByRole("row", { name: /corescope/ })).getAllByRole("cell")[1]).toHaveTextContent("—");
});

test("a source whose counters were lost shows no figure rather than zeros", () => {
  const report = expertReport();
  (report.meta as Record<string, unknown>).sources = [{ source: "corescope", window_new_packets: 0, window_observations: 0, window_decode_errors: 0, window_hash_mismatch: 0, observers: 53, observers_only_here: 53 }];
  show(report, "sources");
  expect(within(screen.getByRole("row", { name: /corescope/ })).getAllByRole("cell").slice(2).map((c) => c.textContent)).toEqual(["—", "—", "53", "53", "—", "—"]);
});
