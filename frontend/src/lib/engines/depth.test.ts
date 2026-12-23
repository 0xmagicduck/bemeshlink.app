import { columnHeight, exaggeration, heightAt } from "./depth";

test("the ground is read between its cells, and is flat outside the grid", () => {
  const z = new Int16Array(1118 * 935);
  z[0] = 100; z[1] = 200; z[1118] = 300; z[1119] = 400;
  expect(heightAt(z, 49.4511242, 2.5017673)).toBe(100);
  expect(heightAt(z, 49.4511242 + 0.0022483025315886505 / 2, 2.5017673 + 0.0035346321567288645 / 2)).toBeCloseTo(250);
  expect(heightAt(z, 48, 2.6)).toBe(0);
  expect(heightAt(z, 60, 2.6)).toBe(0);
  expect(heightAt(null, 50.5, 4.5)).toBe(0);
});

test("a column grows with the traffic, and a silent repeater keeps a stub", () => {
  expect(columnHeight(0, 900)).toBe(columnHeight(undefined, 900));
  expect(columnHeight(0, 900)).toBeGreaterThan(0);
  expect(columnHeight(225, 900) - columnHeight(0, 900)).toBeCloseTo((columnHeight(900, 900) - columnHeight(0, 900)) / 2);
});

test("hills are drawn higher from afar, never lower than twice", () => {
  expect(exaggeration(7)).toBe(16);
  expect(exaggeration(10)).toBeLessThan(exaggeration(8));
  expect(exaggeration(15)).toBe(2);
});
