// The private viewer's math (meshinsight/web/scan-viewer.js), under Node.
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const v = require(process.argv[2]);
let failed = 0;
const ok = (c, m) => { if (!c) { failed++; console.log("FAIL", m); } };
const near = (a, b, e = 1e-6) => Math.abs(a - b) <= e;
const mul = (m, p) => [0, 1, 2, 3].map((r) => m[r] * p[0] + m[4 + r] * p[1] + m[8 + r] * p[2] + m[12 + r] * p[3]);

// covariance: identity rotation keeps the squared scales on the diagonal; a 90° turn about z swaps x and y
let c = v.covariance([1, 2, 3], [1, 0, 0, 0]);
ok(near(c[0], 1) && near(c[3], 4) && near(c[5], 9) && near(c[1], 0) && near(c[2], 0) && near(c[4], 0), "diagonal covariance");
c = v.covariance([1, 2, 3], [Math.SQRT1_2, 0, 0, Math.SQRT1_2]);
ok(near(c[0], 4) && near(c[3], 1) && near(c[5], 9), "rotated covariance");

// a camera at the origin looking north (ENU): a point 10 m north is 10 m in front, on the axis
const R = v.headingRotation(0), view = v.viewMatrix(R, [0, 0, 0]);
let cam = mul(view, [0, 10, 0, 1]);
ok(near(cam[0], 0) && near(cam[1], 0) && near(cam[2], 10), "north is straight ahead");
cam = mul(view, [3, 10, 0, 1]);
ok(cam[0] > 0, "east is to the right");
cam = mul(view, [0, 10, 2, 1]);
ok(cam[1] < 0, "up is up (image y points down)");
// the same with the camera elsewhere
cam = mul(v.viewMatrix(R, [5, -2, 1.5]), [5, 8, 1.5, 1]);
ok(near(cam[2], 10) && near(cam[0], 0) && near(cam[1], 0), "translation");
// projection: on-axis point at the centre, inside the depth range
const P = v.projectionMatrix(500, 500, 1000, 800);
const clip = mul(P, [0, 0, 10, 1]);
ok(near(clip[0] / clip[3], 0) && near(clip[1] / clip[3], 0) && clip[2] / clip[3] > 0 && clip[2] / clip[3] < 1, "projection");
const right = mul(P, [2, 0, 10, 1]);
ok(near(right[0] / right[3], 0.2), "focal length in pixels");

// looking east after a quarter turn to the right; pitch keeps the camera's x axis
const east = v.yaw(R, -Math.PI / 2);
ok(near(east[2], 1) && near(east[5], 0, 1e-9), "yaw to the east");
const down = v.pitch(R, -0.3);
ok(down[8] < 0 && near(down[0], R[0]) && near(down[3], R[3]), "pitch down");
ok(near(v.headingRotation(90)[2], 1), "heading 90 looks east");

// depth order: nearest first
const pos = new Float32Array([0, 30, 0, 0, 5, 0, 0, 12, 0]);
ok(Array.from(v.depthOrder(pos, 3, view)).join() === "1,2,0", "near first");
// stepping along the walk follows capture order, whatever the camera list order
const cams = [{ idx: 7 }, { idx: 2 }, { idx: 4 }];
ok(v.stepCapture(cams, 1, 1) === 2 && v.stepCapture(cams, 2, 1) === 0 && v.stepCapture(cams, 0, 1) === 0, "step forward");
ok(v.stepCapture(cams, 1, -1) === 1, "first stays first");
ok(v.splatCount(new ArrayBuffer(32 * 5 + 7)) === 5, "splat count");
if (failed) process.exit(1);
console.log("ok");
