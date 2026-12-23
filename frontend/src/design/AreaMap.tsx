// The areas of the country as one figure: a fill per area, its value printed on it, one control each.
// Equirectangular at Belgium's latitude; holes (Brussels in Flemish Brabant) are filled even-odd.
import { cn } from "./cn";

type Ring = [number, number][];
export type AreaShape = { code: string; name: string; outline: Ring[]; /** Printed on the area, and smaller under it. */ text: string; sub?: string; fill: string; ink: string; hatched?: boolean };

const K = Math.cos((50.5 * Math.PI) / 180);
const size = (r: Ring) => { let s = 0; for (let i = 0, j = r.length - 1; i < r.length; j = i++) s += r[j][1] * r[i][0] - r[i][1] * r[j][0]; return s / 2; };
// centroid of the largest ring: enough for Belgium's compact provinces
export function anchor(rings: Ring[]): [number, number] {
  const r = rings.reduce((a, b) => (Math.abs(size(b)) > Math.abs(size(a)) ? b : a)), A = size(r) * 6 || 1;
  let x = 0, y = 0;
  for (let i = 0, j = r.length - 1; i < r.length; j = i++) { const c = r[j][1] * r[i][0] - r[i][1] * r[j][0]; x += (r[j][1] + r[i][1]) * c; y += (r[j][0] + r[i][0]) * c; }
  return [y / A, x / A];
}

export function AreaMap({ label, areas: given, current, onPick, className }: { label: string; areas: AreaShape[]; current?: string; onPick(code: string): void; className?: string }) {
  // on a phone the smaller figure would be 7 px high: the table under the map has it
  const phone = typeof matchMedia === "function" && matchMedia("(max-width: 479px)").matches;
  const areas = phone ? given.map((a) => ({ ...a, sub: undefined })) : given;
  const pts = areas.flatMap((a) => a.outline.flat());
  if (!pts.length) return null;
  const xs = pts.map(([, lon]) => lon * K), ys = pts.map(([lat]) => -lat);
  const x0 = Math.min(...xs), y0 = Math.min(...ys), unit = 600 / (Math.max(...xs) - x0), H = (Math.max(...ys) - y0) * unit;
  const X = (lon: number) => (lon * K - x0) * unit, Y = (lat: number) => (-lat - y0) * unit;
  const smallest = areas.length > 2 ? areas.reduce((a, b) => (Math.abs(size(a.outline[0])) < Math.abs(size(b.outline[0])) ? a : b)).code : "";
  const small = areas.find((a) => a.code === smallest), near = small && anchor(small.outline);
  const w = (a: AreaShape) => 16 + 12 * a.text.length + (a.code === smallest && a.sub ? 9 * a.sub.length : 0);
  // the chosen area last, so its outline is drawn over its neighbours'
  const order = [...areas].sort((a, b) => Number(a.code === current) - Number(b.code === current));
  return (
    <svg viewBox={`-3 -3 606 ${H + 6}`} role="group" aria-label={label} className={cn("block w-full", className)}>
      <defs>
        <pattern id="area-hatch" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><path d="M0 0V7" stroke="var(--rule-2)" strokeWidth="2.5" /></pattern>
      </defs>
      {order.map((a) => {
        const d = a.outline.map((ring) => "M" + ring.map(([lat, lon]) => `${X(lon).toFixed(1)},${Y(lat).toFixed(1)}`).join("L") + "Z").join("");
        const chosen = a.code === current, pick = () => onPick(a.code);
        const line = { stroke: chosen ? "var(--ink)" : "var(--rule-2)", strokeWidth: chosen ? 4 : 1.5, strokeLinejoin: "round" as const };
        return (
          <g key={a.code} role="button" tabIndex={0} aria-label={a.name} aria-pressed={chosen} className="group cursor-pointer outline-none" onClick={pick}
            onKeyDown={(ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(); } }}>
            <title>{a.name}</title>
            <path d={d} fillRule="evenodd" fill={a.fill} {...line} className="group-hover:stroke-[var(--ink-2)] group-focus-visible:stroke-[var(--ink)] group-focus-visible:[stroke-width:5]" />
            {a.hatched && <path d={d} fillRule="evenodd" fill="url(#area-hatch)" className="pointer-events-none" />}
          </g>
        );
      })}
      <g aria-hidden className="pointer-events-none type-title [font-size:22px] tabular-nums" textAnchor="middle">
        {order.map((a) => {
          const [lat, lon] = anchor(a.outline);
          // the area around the smallest one has its centre on it: its figure moves aside, and up, where the area is wide
          const inner = near && a.code !== smallest && Math.hypot(X(lon) - X(near[1]), Y(lat) - Y(near[0])) < 50;
          const y = Y(lat) - (inner ? 16 : 0);
          const x = X(lon) + (inner ? 12 + w(a) / 2 : 0);
          // the smallest one (Brussels) has no room for its figure: a leader carries it out
          return a.code === smallest ? (
            <g key={a.code}>
              <path d={`M${x} ${y}V${-1 + 14}`} stroke="var(--ink)" strokeWidth={1.5} fill="none" />
              <circle cx={x} cy={y} r={3} fill="var(--ink)" />
              <rect x={x - w(a) / 2} y={-2} width={w(a)} height={28} rx={4} fill="var(--page)" stroke="var(--ink)" />
              <text x={x} y={19.5} fill="var(--ink)">{a.text}{a.sub && <tspan dx={6} className="[font-size:15px] font-medium">{a.sub}</tspan>}</text>
            </g>
          ) : (
            <g key={a.code}>
              {a.hatched && a.text !== "" && <rect x={x - w(a) / 2} y={y - 13} width={w(a)} height={26} rx={4} fill="var(--page)" />}
              <text x={x} y={y + (a.sub ? 2 : 8)} fill={a.hatched ? "var(--ink)" : a.ink}>{a.text}</text>
              {a.sub && <text x={x} y={y + 19} className="[font-size:15px] font-medium" fill={a.hatched ? "var(--ink)" : a.ink}>{a.sub}</text>}
            </g>
          );
        })}
      </g>
    </svg>
  );
}
