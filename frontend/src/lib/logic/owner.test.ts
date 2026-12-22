import { nightPattern, ownerChecklist } from "./owner.js";

const codes = (...a: Parameters<typeof ownerChecklist>) => ownerChecklist(...a).map((x) => x.code);
const nights = ("9".repeat(6) + "0".repeat(18)).repeat(7);

test("a repeater that is out has one thing to look at, whatever its settings", () => {
  expect(codes({ status: "down" }, { settings: ["scope"], clock: { category: "unset", reboots: 5 } })).toEqual(["check_power_antenna"]);
  expect(codes({ status: "likely-down" }, { action: "check_observer" })).toEqual(["check_observer"]);
  expect(codes({ status: "retired" }, { settings: ["scope"] })).toEqual([]);
});

test("in service: power first, then traffic, antenna, clock and settings", () => {
  expect(codes({ status: "up", duty_24h: 0.08, tx_index: -9, tx_se: 1 }, { clock: { category: "wrong", reboots: 3 }, settings: ["scope"], heat: nights, outages: 9 }))
    .toEqual(["reboots", "night", "busy", "weak", "clock", "settings"]);
  expect(codes({ status: "up", duty_24h: null, tx_index: -6, tx_se: 2 }, { clock: { category: "drift" }, outages: 3 })).toEqual([]);   // not sure of the weak signal
  expect(codes({ status: "up", measurable: false }, { outages: 9 })).toEqual([]);   // heard too rarely: its outages are not known
});

test("a night pattern needs a week of known nights", () => {
  expect(nightPattern(nights)).toBe(true);
  expect(nightPattern(".".repeat(168))).toBe(false);
  expect(nightPattern("0".repeat(168))).toBe(false);
  expect(nightPattern(undefined)).toBe(false);
});
