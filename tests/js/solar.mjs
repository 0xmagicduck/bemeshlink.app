// The sun page's pure parts, run in a context without a document. argv: solar.js, the reference positions.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
const context = vm.createContext({ Intl });
vm.runInContext(readFileSync(process.argv[2], "utf8"), context);
const { position, dayOf, over, shade, declination, midnight, today, attitude, aim, topEdge, project } = context.solar;
const near = (got, wanted, within, what = "") => assert.ok(Math.abs(((got - wanted + 540) % 360) - 180) <= within, `${what} ${got} is not ${wanted} ± ${within}`);
const at = (iso) => Date.parse(iso) / 1000;

// JPL Horizons, 2026, 2027 and 2030 in Brussels, Arlon and Ostend
for (const { lat, lon, height, rows } of JSON.parse(readFileSync(process.argv[3], "utf8")).places) {
  for (const [t, az, el] of rows) {
    const p = position(t, lat, lon);
    near(p.az, az, 0.02, `azimuth ${t}`);
    near(p[height], el, 0.02, `height ${t}`);
  }
}

// US Naval Observatory (aa.usno.navy.mil/api/rstt/oneday), Brussels, UTC: rise, transit, set, to the minute
const minute = (t) => new Date(Math.round(t / 60) * 6e4).toISOString().slice(11, 16);
for (const [date, ...wanted] of [["2026-12-21", "07:43", "11:41", "15:39"], ["2026-06-21", "03:29", "11:44", "20:00"], ["2026-03-20", "05:46", "11:50", "17:56"],
  ["2026-09-23", "05:30", "11:35", "17:39"], ["2026-03-29", "05:25", "11:47", "18:10"], ["2026-10-25", "06:22", "11:27", "16:30"]]) {
  const day = dayOf(date, 50.85, 4.35);
  assert.deepEqual([day.rise, day.noon, day.set].map(minute), wanted, date);
}

// local days, the ones when the clocks change included
assert.equal(midnight("2026-03-29"), at("2026-03-28T23:00Z"));
assert.equal(midnight("2026-03-30"), at("2026-03-29T22:00Z"));
assert.equal(midnight("2026-10-25"), at("2026-10-24T22:00Z"));
assert.equal(midnight("2026-10-26"), at("2026-10-25T23:00Z"));
assert.equal(today(at("2026-12-26T23:30Z")), "2026-12-27");
assert.equal(today(at("2026-06-20T21:59Z")), "2026-06-20");

// World Magnetic Model 2025, corners and centre
for (const [iso, lon, wanted] of [["2026-01-01T00:00Z", 2, 1.8], ["2027-01-01T00:00Z", 4.35, 2.65], ["2027-01-01T00:00Z", 7, 3.38], ["2029-11-25T00:00Z", 2, 2.43], ["2029-11-25T00:00Z", 7, 3.8]])
  near(declination(at(iso), lon), wanted, 0.1, `declination ${iso} ${lon}`);

// what an obstacle hides
const winter = dayOf("2026-12-21", 50.85, 4.35), south = over(winter.path, 180);
near(south.up, 15.8, 0.1);
assert.equal(minute(south.t), "11:41");
assert.equal(over(winter.path, 90), null);
assert.equal(shade(winter.path, 180, 25, 5).kind, "hidden");
assert.equal(shade(winter.path, 180, 10, 5).kind, "free");
assert.equal(shade(winter.path, 180, 15, 5).kind, "close");
assert.equal(shade(winter.path, 150, 10, 4).kind, "close");      // the same wrong north matters more where the path climbs
assert.equal(shade(winter.path, 150, 5, 4).kind, "free");
assert.equal(shade(winter.path, 60, 10, 15).kind, "none");
assert.equal(shade(winter.path, 125, 30, 15).kind, "close");     // before sunrise, but within the error of north

// the phone. Upright, the rear camera looks at the horizon ahead, and alpha turns against the compass
const upright = (alpha, beta = 90, gamma = 0) => aim(attitude(alpha, beta, gamma));
near(upright(0).az, 0, 1e-9); near(upright(0).el, 0, 1e-9);
near(upright(90).az, 270, 1e-9);
near(upright(180, 110).el, 20, 1e-9); near(upright(180, 110).az, 180, 1e-9);     // past vertical: up, still south
near(aim(attitude(0, 0, 0)).el, -90, 1e-6);                                       // flat on a table
// the angles jump by 180 degrees past vertical, the camera does not
const before = aim(attitude(10, 89.9, 0)), after = aim(attitude(10, 90.1, 0));
near(before.az, after.az, 0.01);
near(topEdge(attitude(300, 45, 0)), 60, 1e-9);                                    // iOS: leaning back, the top edge points as the camera does
assert.equal(topEdge(attitude(300, 88, 0)), null);
assert.equal(topEdge(attitude(300, 100, 0)), null);

// on the screen: ahead is the centre, right is right, up is up, whichever way the phone is held
const seen = (R, az, el, yaw, angle) => project(R, az, el, yaw, angle).map((v) => +v.toFixed(3));
const tan10 = +Math.tan(Math.PI / 18).toFixed(3), portrait = attitude(180, 90, 0);
const zero = (list) => Array.from(list, (v) => v + 0);          // no -0, and an array of this realm
assert.deepEqual(zero(seen(portrait, 180, 0, 0, 0)), [0, 0]);
assert.deepEqual(zero(seen(portrait, 190, 0, 0, 0)), [tan10, 0]);
assert.deepEqual(zero(seen(portrait, 180, 10, 0, 0)), [0, -tan10]);
assert.deepEqual(zero(seen(portrait, 190, 0, 10, 0)), [0, 0]);                    // the sensors read 10 degrees too little
assert.equal(project(portrait, 0, 0, 0, 0), null);
// turned a quarter counter-clockwise (top edge to the left, angle 90), the camera still to the south
const side = [[0, 1, 0], [0, 0, 1], [1, 0, 0]];
near(aim(side).az, 180, 1e-9);
assert.deepEqual(zero(seen(side, 190, 0, 0, 90)), [tan10, 0]);
assert.deepEqual(zero(seen(side, 180, 10, 0, 90)), [0, -tan10]);
assert.equal(shade(winter.path, 130, 3, 5).kind, "close");       // the sun rises within the error of north: it may be on the horizon
