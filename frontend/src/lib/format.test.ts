import { setLanguage } from "./i18n";
import { fmt, pct, compact, ago, duration, fmtS, since } from "./format";

afterEach(() => setLanguage("en", {}));

// the server first paint (render.py: _figure, _percent) writes these exact strings
test.each([
  ["fr", "12\u202f345", "68\u00a0%"],
  ["nl", "12.345", "68%"],
  ["en", "12,345", "68%"],
] as const)("figures in %s match the server first paint", (lang, figure, percent) => {
  setLanguage(lang, {});
  expect(fmt(12345, 0)).toBe(figure);
  expect(pct(0.684)).toBe(percent);
});

test("missing values print a dash", () => {
  expect(fmt(null)).toBe("—");
  expect(pct(undefined)).toBe("—");
  expect(fmtS(null)).toBe("—");
});

test("signed figures use a true minus", () => {
  expect(fmtS(-2.5)).toBe("−2.5");
  expect(fmtS(2)).toBe("+2");
});

test("compact shortens only from ten thousand", () => {
  expect(compact(9999)).toBe("9,999");
  expect(compact(12500)).toMatch(/^12\.5k$/i);
});

test("ago reads hours as minutes, hours or days", () => {
  expect(ago(0.001)).toBe("<1 min");
  expect(ago(0.5)).toBe("30 min");
  expect(ago(5)).toBe("5 h");
  expect(ago(72)).toBe("3 d");
});

test("a duration keeps its minutes while they matter, in the page language", () => {
  expect([59, 2520, 30000, 50400, 216000, 30 * 86400].map(duration)).toEqual(["<1 min", "42 min", "8 h 20", "14 h", "2.5 d", "30 d"]);
  expect(duration(35999)).toBe("10 h");   // never "9 h 60"
  expect(duration(null)).toBe("—");
  setLanguage("nl", { "{0} h {1}": "{0} u {1}", "{0} h": "{0} u" });
  expect([30000, 50400].map(duration)).toEqual(["8 u 20", "14 u"]);
});

test("since names the hour today, the weekday this week, the date before that", () => {
  const now = new Date(2026, 11, 22, 15, 0).getTime() / 1000;
  expect(since(now - 3600, now)).toBe("14:00");
  expect(since(now - 18 * 3600, now)).toMatch(/^yesterday \d\d:00$/);
  expect(since(now - 18 * 3600, now, true)).toMatch(/^Mon \d\d:00$/);   // seen from an hour gone by
  expect(since(now - 2 * 86400, now)).toBe("Sun 15:00");
  expect(since(now - 20 * 86400, now)).toBe("2 Dec");
});
