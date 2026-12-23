import { act, render, screen } from "@testing-library/react";
import { vi } from "vitest";

vi.mock("@/lib/engines/atlas", async (real) => ({ ...(await real<typeof import("@/lib/engines/atlas")>()), webglAvailable: vi.fn(() => false) }));
vi.mock("@/lib/engines/minimap", () => ({ createMiniMap: vi.fn() }));

import { webglAvailable } from "@/lib/engines/atlas";
import { createMiniMap } from "@/lib/engines/minimap";
import { useMiniMap, type MiniMapHandle } from "./MiniMap";

const region = { lat: 50.85, lon: 4.35, radius_km: 20 };
let seen: MiniMapHandle | null = null;
function Probe({ onFeature }: { onFeature?: (id: string) => void }) {
  const [box, map] = useMiniMap({ region, onFeature, className: "h-80" });
  seen = map;
  return box;
}

test("without WebGL the view says the map cannot be drawn", () => {
  render(<Probe />);
  expect(screen.getByRole("status")).toHaveTextContent("This browser cannot draw the map (WebGL is off).");
  expect(createMiniMap).not.toHaveBeenCalled();
});

test("the engine lives as long as the view, follows the theme and reaches the latest callback", async () => {
  vi.mocked(webglAvailable).mockReturnValue(true);
  const engine = { setTheme: vi.fn(), setDepth: vi.fn(), turn: vi.fn(), destroy: vi.fn() };
  vi.mocked(createMiniMap).mockReturnValue(engine as never);
  const first = vi.fn(), second = vi.fn();
  const { rerender, unmount } = render(<Probe onFeature={first} />);
  expect(seen).toBe(engine);
  rerender(<Probe onFeature={second} />);
  vi.mocked(createMiniMap).mock.calls[0][1].onFeature!("pk1");
  expect(second).toHaveBeenCalledWith("pk1");
  expect(first).not.toHaveBeenCalled();
  await act(async () => { document.documentElement.dataset.theme = "light"; await Promise.resolve(); });
  expect(engine.setTheme).toHaveBeenCalled();
  unmount();
  expect(engine.destroy).toHaveBeenCalled();
  expect(createMiniMap).toHaveBeenCalledTimes(1);
});
