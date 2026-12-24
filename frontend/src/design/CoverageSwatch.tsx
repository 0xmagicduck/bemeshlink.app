// One class of the coverage map (lib/engines/atlas.js: coverageClasses), in the very ink the maps paint it with.
export const CoverageSwatch = ({ ink, opacity }: { ink: string; opacity: number }) => (
  <i aria-hidden className="atlas-key-coverage" style={{ "--wash": `color-mix(in srgb, var(${ink}) ${100 * opacity}%, transparent)` } as React.CSSProperties} />
);
