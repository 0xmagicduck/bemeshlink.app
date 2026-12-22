import { relayStory, stateOf } from "./relays";

test("a rarely heard repeater that is silent is not declared out of service", () => {
  expect(stateOf({ status: "down", measurable: false })).toEqual({ status: "uncertain", label: "Silent, rarely heard" });
  expect(stateOf({ status: "down", measurable: true }).label).toBe("Down");
  expect(relayStory({ status: "down", measurable: false, gap_h: 48, rate_h: 0.1 })).toBe("Silent for 2 d. It is heard too rarely to know whether it is out of service.");
  expect(relayStory({ status: "down", measurable: true, gap_h: 48, rate_h: 1 })).toMatch(/out of service\.$/);
});

test("no longer heard: counted from its last sign of life, a relay later than its last advert included", () => {
  expect(relayStory({ status: "retired", last_advert_h: 632, gap_h: null, silent_since: 1000 }, 1000 + 60 * 3600)).toBe("No sign of life for 2.5 d.");
});
