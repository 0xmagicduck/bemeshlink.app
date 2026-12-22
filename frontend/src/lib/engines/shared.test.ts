// The national border, chained from province outlines drawn apart by a hair.
import { outerRings } from "./shared";

type Ring = [number, number][];
const pts = (r: Ring) => new Set(r.map(String));

test("two provinces give one closed ring, without the border they share", () => {
  const west: Ring = [[0, 0], [0, 1], [1, 1], [1, 0]], east: Ring = [[0, 1], [0, 2], [1, 2], [1, 1]];
  const [ring, ...rest] = outerRings([west, east]) as Ring[];
  expect(rest).toEqual([]);
  expect(ring[0]).toEqual(ring[ring.length - 1]);
  expect(ring).toHaveLength(7);
});

test("a gap between two provinces that touches the border does not stick into the country", () => {
  // the shared border bends a little differently on each side, from the outer border to its middle
  const west: Ring = [[0, 0], [0, 1], [0.25, 0.999], [0.5, 1], [1, 1], [1, 0]];
  const east: Ring = [[0, 1], [0, 2], [1, 2], [1, 1], [0.5, 1], [0.25, 1.001]];
  const rings = outerRings([west, east]) as Ring[];
  expect(rings).toHaveLength(1);
  expect(pts(rings[0]).has("0.25,0.999") || pts(rings[0]).has("0.25,1.001")).toBe(false);
});
