import { ahead, clouds, daylight, feast, outward, readPlanes, season, sunAt, towards, weatherAt } from "./sky";

const at = (iso: string) => Date.parse(iso) / 1000;

test("the sun stands where the almanacs put it", () => {
  // Brussels at the transit of 27 December 2026 (US Naval Observatory), then the two solstices: 90 - latitude ± 23.44
  const noon = sunAt(at("2026-12-27T11:44:00Z"), 50.85, 4.35);
  expect(noon.az).toBeCloseTo(180, 0);
  expect(sunAt(at("2026-06-21T11:44:00Z"), 50.85, 4.35).el).toBeCloseTo(62.6, 0);
  expect(sunAt(at("2026-12-21T11:41:00Z"), 50.85, 4.35).el).toBeCloseTo(15.7, 0);
  expect(sunAt(at("2026-12-27T23:44:00Z"), 50.85, 4.35).el).toBeLessThan(-60);
  expect(towards(90, 0)[0]).toBeCloseTo(1);
  expect(towards(180, 45)[1]).toBeCloseTo(-Math.SQRT1_2);
});

test("the light has no step from the deep of the night to noon, and a covered sky throws no hard shadow", () => {
  for (let el = -20; el < 65; el += 0.1) {
    const a = daylight(el), b = daylight(el + 0.1);
    for (const key of ["sun", "above", "ground", "top", "low"] as const) a[key].forEach((v: number, i: number) => expect(Math.abs(v - b[key][i])).toBeLessThan(0.03));
  }
  expect(daylight(-15).night).toBe(1);
  expect(daylight(20).night).toBe(0);
  expect(daylight(30, 1).cast).toBeLessThan(daylight(30, 0).cast / 2);
});

test("the year turns: bare in winter, in flower in spring, green in summer, falling in autumn, without a step", () => {
  const winter = season(at("2027-01-10T12:00Z")), spring = season(at("2027-04-22T12:00Z")), summer = season(at("2027-07-15T12:00Z")), autumn = season(at("2027-10-25T12:00Z"));
  expect([winter, spring, summer, autumn].map((s) => s.name)).toEqual(["Winter", "Spring", "Summer", "Autumn"]);
  expect(winter.bare).toBeGreaterThan(0.4);
  expect(spring.bloom).toBeGreaterThan(0.8);
  expect([summer.bare, summer.bloom, summer.fall]).toEqual([0, 0, 0]);
  expect(autumn.fall).toBeGreaterThan(0.7);
  expect(autumn.leaf[0]).toBeGreaterThan(autumn.leaf[1]);
  for (let t = at("2026-01-01T00:00Z"); t < at("2028-01-02T00:00Z"); t += 86400) {
    const a = season(t), b = season(t + 86400);
    expect(Math.abs(a.bare - b.bare) + Math.abs(a.much - b.much) + Math.abs(a.leaf[0] - b.leaf[0])).toBeLessThan(0.08);
    expect(a.crops).toHaveLength(4);
  }
});

test("the feasts come on their days in Belgium, Easter with the moon", () => {
  const day = (iso: string) => feast(at(iso))?.name;
  expect(["2026-12-06T12:00Z", "2026-12-07T12:00Z", "2026-12-25T12:00Z", "2026-12-31T12:00Z", "2027-01-01T12:00Z", "2027-01-06T12:00Z", "2027-01-07T12:00Z"].map(day)).toEqual(["nicholas", undefined, "christmas", "new-year", "new-year", "christmas", undefined]);
  // Easter Sunday and the Monday after: 2024-03-31, 2025-04-20, 2026-04-05, 2027-03-28, 2038-04-25
  for (const sunday of ["2024-03-31", "2025-04-20", "2026-04-05", "2027-03-28", "2038-04-25"]) {
    expect(day(sunday + "T12:00Z")).toBe("easter");
    expect(feast(at(sunday + "T12:00Z") + 86400)?.name).toBe("easter");
    expect(feast(at(sunday + "T12:00Z") + 2 * 86400)).toBeNull();
  }
  expect([day("2026-07-21T12:00Z"), day("2026-10-31T12:00Z"), day("2026-11-02T12:00Z")]).toEqual(["national", "halloween", undefined]);
  expect(day("2026-11-30T23:30Z")).toBe("nicholas");                   // it is already 1 December in Brussels
  const fires = (iso: string) => !!feast(at(iso))?.fires;
  expect([fires("2026-12-31T05:00Z"), fires("2026-12-31T23:00Z"), fires("2027-01-01T01:00Z"), fires("2027-01-01T18:00Z"), fires("2026-07-20T21:00Z"), fires("2026-07-21T21:00Z")]).toEqual([false, true, true, false, false, true]);
});

const grid = (over: Record<string, number[]> = {}) => {
  const flat = (v: number) => Array(60).fill(v);
  return { time: 0, south: 49.25, west: 2.25, step: 0.5, rows: 6, cols: 10, low: flat(80), mid: flat(0), high: flat(0), rain: flat(0), snow: flat(0), depth: flat(0), wind: flat(20), from: flat(225), gust: flat(40), temp: flat(7), code: flat(3), fog: flat(20000), ...over };
};

test("the weather is read between its points, and there is none without an answer", () => {
  const temp = Array.from({ length: 60 }, (_, k) => k % 10);            // a degree more per column
  expect(weatherAt(grid({ temp }), 50.5, 4.5)!.temp).toBeCloseTo(4.5);
  expect(weatherAt(grid({ temp }), 60, 40)!.temp).toBeCloseTo(9);       // beyond the grid, its edge
  expect(weatherAt(grid(), 50.5, 4.5)!.low).toBeCloseTo(0.8);
  expect(weatherAt(null, 50.5, 4.5)).toBeNull();
});

test("up close the weather is that of the place asked for, and joins that of the country around it without a step", () => {
  const place = { time: 0, lat: 50.5, lon: 4.5, k: 1, low: 20, mid: 0, high: 0, rain: 3, snow: 0, depth: 0, wind: 5, from: 90, gust: 9, temp: 1, code: 61, fog: 900 };
  const at = (lat: number, places = [place]) => weatherAt(grid(), lat, 4.5, places)!;
  expect(at(50.5)).toMatchObject({ temp: 1, low: 0.2, rain: 3, from: 90, code: 61, fog: 900 });
  expect(at(50.8)).toEqual(weatherAt(grid(), 50.8, 4.5));           // 33 km away
  for (let lat = 50.5; lat < 50.8; lat += 0.002) expect(Math.abs(at(lat).temp - at(lat + 0.002).temp)).toBeLessThan(0.15);
  expect(at(50.5, [{ ...place, k: 0 }])).toEqual(weatherAt(grid(), 50.5, 4.5));
  expect(at(50.5, [{ ...place, k: 0.5 }]).temp).toBeCloseTo(4);
  expect(at(50.55, [place, { ...place, lat: 50.6, temp: 3 }]).temp).toBeCloseTo(2, 1);
  expect(at(50.5, [place, { ...place, lon: 4.6, temp: 9 }]).temp).toBeCloseTo(1, 0);     // the place next door, asked for on the way, hardly counts
});

test("clouds follow the cover, only where there is weather, and stay the same from one frame to the next", () => {
  const sky = (low: number) => () => ({ low, mid: 0, high: 0, rain: 0, snow: 0, code: 0 }), box: [number, number, number, number] = [0, 0, 1, 1];
  expect(clouds(box, 0.05, [0, 0], sky(0))).toHaveLength(0);
  expect(clouds(box, 0.05, [0, 0], () => null)).toHaveLength(0);
  const some = clouds(box, 0.05, [0, 0], sky(0.4)).length;
  expect(some).toBeGreaterThan(50);
  expect(clouds(box, 0.05, [0, 0], sky(1)).length).toBeGreaterThan(some);
  const few = clouds(box, 0.05, [0, 0], sky(1), 30);
  expect(few).toHaveLength(30);
  for (const c of few) expect(Math.max(Math.abs(c.x - 0.5), Math.abs(c.y - 0.5))).toBeLessThan(0.3);      // in the middle of the view, not along its northern edge
  expect(clouds(box, 0.05, [0, 0], sky(0.4))).toEqual(clouds(box, 0.05, [0, 0], sky(0.4)));
});

test("a lattice is walked from its middle, each cell once", () => {
  const cells = [...outward(2, 3, 9, 5)];
  expect(cells[0]).toEqual([5, 4]);
  expect(new Set(cells.map(String)).size).toBe(8 * 3);
  expect(cells).toHaveLength(8 * 3);
  expect([...outward(-4, 7, -4, 7)]).toEqual([[-4, 7]]);
});

test("between two reports an aircraft holds its course, but not for ever", () => {
  const [p] = readPlanes([["ab", 50, 4, 10000, 90, 200, -10, 0, "BEL1"]]);
  const later = ahead(p, 60);
  expect((later.lon - 4) * 111320 * Math.cos((50 * Math.PI) / 180)).toBeCloseTo(12000, -1);
  expect(later.lat).toBeCloseTo(50);
  expect(later.alt).toBe(9400);
  expect(ahead(p, 1e6)).toEqual(ahead(p, 400));
  expect(readPlanes(null)).toEqual([]);
});
