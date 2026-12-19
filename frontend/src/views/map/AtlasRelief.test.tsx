import { render } from "@testing-library/react";
import { vi } from "vitest";

vi.mock("@/lib/page", async (real) => ({
  ...(await real<typeof import("@/lib/page")>()),
  REPORT: { meta: { generated: 0, window_h: 24, region: {} }, nodes: [], edges: [], observers: [], coverage: { ok: true } },
}));
vi.mock("@/lib/engines/atlas", async (real) => ({
  ...(await real<typeof import("@/lib/engines/atlas")>()),
  webglAvailable: vi.fn(() => true),
  createAtlas: vi.fn(),
}));
vi.mock("@/lib/engines/relief", () => ({ createRelief: vi.fn(() => null) }));

import { createAtlas } from "@/lib/engines/atlas";
import { AtlasStage } from "./Atlas";
import { RouteProvider } from "@/app/route";

test("the plan map stops drawing while the relief stands in its place", () => {
  localStorage.setItem("mi-stage", "relief");
  const engine = { ready: Promise.resolve(), show: vi.fn(), hide: vi.fn(), setPaused: vi.fn(), destroy: vi.fn(), setTheme: vi.fn(), project: vi.fn(() => null) };
  vi.mocked(createAtlas).mockReturnValue(engine as never);
  render(<RouteProvider><AtlasStage /></RouteProvider>);
  expect(engine.hide).toHaveBeenCalled();
  expect(engine.show).not.toHaveBeenCalled();
});
