import { setLanguage } from "./i18n";
import { fmt, pct, compact, ago, fmtS } from "./format";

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
