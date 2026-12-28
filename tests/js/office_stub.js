// Stands in for the 3D office (web/app/office.js) in the tests of the support page: same calls, flat drawing, and what it
// was asked in OFFICE.said. Loaded by tests/test_support_page.py.
var OFFICE = (() => {
  const said = [], SPOTS = { lotte: [0.2, 0.62], ines: [0.5, 0.7], nora: [0.8, 0.62], bram: [0.35, 0.42], victor: [0.65, 0.42], merle: [0.5, 0.25] };
  const open = (canvas, options) => {
    const ctx = canvas.getContext("2d");
    let at = "lotte", rolling = 0, width, height;
    const draw = () => {
      ctx.fillStyle = options.dark ? "#2a2622" : "#cfc8bd"; ctx.fillRect(0, 0, width, height);
      ctx.fillStyle = options.dark ? "#3a322a" : "#a98f6f"; ctx.fillRect(0, height * 0.45, width, height);
      for (const [id, [x, y]] of Object.entries(SPOTS)) { ctx.fillStyle = "#3b3f44"; ctx.fillRect(x * width - 34, y * height, 68, 30); if (id === at) { ctx.fillStyle = "#fdda24"; ctx.fillRect(x * width - 9, y * height + 6, 18, 12); } }
    };
    const move = (step) => { at = step.to || step.agent; draw(); };
    new ResizeObserver(() => { ({ width, height } = canvas.getBoundingClientRect()); canvas.width = width; canvas.height = height; draw(); }).observe(canvas);
    if (globalThis.BROKEN) options.onFail("shader");
    setTimeout(options.onReady, 50);
    OFFICE.fail = options.onFail;
    return {
      show: (steps) => { clearTimeout(rolling); said.push(["show", steps.map((s) => s.id)]); if (steps.length) move(steps.at(-1)); },
      play: (step) => { said.push(["play", step.id]); move(step); },
      replay: (steps, onStep, onEnd) => { said.push(["replay", steps.map((s) => s.id)]);
        const next = (i) => { if (i === steps.length) return onEnd(); onStep(steps[i]); move(steps[i]); rolling = setTimeout(next, 120, i + 1); }; next(0); },
      presence: (busy) => said.push(["presence", busy]), pause: (on) => said.push(["pause", on]), calm: (on) => said.push(["calm", on]), theme() {}, focus() {}, close() {},
      places: () => Object.fromEntries(Object.entries(SPOTS).map(([id, [x, y]]) => [id, { x: x * width, y: y * height - 8, visible: id !== OFFICE.behind }])),
    };
  };
  return { said, open };
})();
