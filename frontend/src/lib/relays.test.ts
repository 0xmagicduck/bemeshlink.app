import { groupOf, isDeclared, relayStory, stateOf, tally, type Repeater } from "./relays";

test("a report written before outage_start: its state says who is out, never nobody", () => {
  const old = ["up", "down", "likely-down", "uncertain", "retired"].map((status, i) => ({ pk: `${i}`, name: "x", region: true, status, importance: 0 })) as Repeater[];
  expect(old.map(isDeclared)).toEqual([false, true, true, false, false]);
  expect(old.map(groupOf)).toEqual(["up", "down", "down", "uncertain", "retired"]);
  expect(tally(old)).toEqual({ followed: 4, up: 1, out: 2, quiet: 1, rare: 0 });
  expect(isDeclared({ ...old[1], outage_start: null })).toBe(false);
});

test("a rarely heard repeater that is silent is not declared down", () => {
  expect(stateOf({ status: "down", measurable: false })).toEqual({ status: "uncertain", label: "Silent, rarely heard" });
  expect(stateOf({ status: "down", measurable: true }).label).toBe("Down");
  expect(relayStory({ status: "down", measurable: false, gap_h: 48, rate_h: 0.1 })).toBe("Silent for 2 d. It is heard too rarely to know whether it is down.");
  expect(relayStory({ status: "down", measurable: true, gap_h: 48, rate_h: 1 })).toBe("Silent for 2 d while it usually relays every 60 min.");
  expect(relayStory({ type: "chat", status: "down", gap_h: 48, rate_h: 1 })).toBe("Last heard 2 d ago.");
});

test("no longer heard: counted from its last sign of life, a relay later than its last advert included", () => {
  expect(relayStory({ status: "retired", last_advert_h: 632, gap_h: null, silent_since: 1000 }, 1000 + 60 * 3600)).toBe("No sign of life for 2.5 d.");
});
