// Every view of the dashboard: its label, icon and place in the navigation. Views not yet ported to
// React show <Pending> (phases 3–5 of docs/superpowers/specs/2026-12-19-frontend-react-design.md).
import { Home } from "@/views/home/Home";
import { MapView } from "@/views/map/MapView";
import { WardriveView } from "@/views/wardrive/Wardrive";
import { Repeaters } from "@/views/repeaters/Repeaters";
import { Observers } from "@/views/observers/Observers";
import { Packets } from "@/views/packets/Packets";
import { Quality } from "@/views/quality/Quality";
import { Traffic } from "@/views/traffic/Traffic";
import { Validation } from "@/views/validation/Validation";
import { Join } from "@/views/join/Join";
import { Heard } from "@/views/heard/Heard";
import { Help } from "@/views/help/Help";
import { Regions } from "@/views/regions/Regions";
import { Overview } from "@/views/overview/Overview";
import { Radio } from "@/views/radio/Radio";
import { Planner } from "@/views/planner/Planner";
import {
  Activity, ArrowLeftRight, Crosshair, Eye, House, LayoutGrid, LifeBuoy, Map as MapIcon, MapPin,
  Package, RadioTower, ShieldCheck, UserPlus, Waypoints, type LucideIcon,
} from "lucide-react";
import type { ViewId } from "./route";
import { Pending } from "./Pending";
import { tr } from "@/lib/i18n";

type View = { label: () => string; icon: LucideIcon };

// labels are read when drawn, once the page language is set
export const VIEWS: Record<ViewId, View> = {
  overview: { label: () => tr("Overview"), icon: House },
  regions: { label: () => tr("Regions"), icon: LayoutGrid },
  map: { label: () => tr("Map & topology"), icon: MapIcon },
  repeaters: { label: () => tr("Repeaters"), icon: RadioTower },
  join: { label: () => tr("Join"), icon: UserPlus },
  heard: { label: () => tr("Am I heard?"), icon: Waypoints },
  help: { label: () => tr("Help & method"), icon: LifeBuoy },
  wardrive: { label: () => tr("Wardriving"), icon: MapPin },
  packets: { label: () => tr("Packets"), icon: Package },
  traffic: { label: () => tr("Traffic & airtime"), icon: ArrowLeftRight },
  observers: { label: () => tr("Observers"), icon: Eye },
  radio: { label: () => tr("Radio & signal"), icon: Activity },
  validation: { label: () => tr("Model validation"), icon: ShieldCheck },
  planner: { label: () => tr("Planner"), icon: Crosshair },
  quality: { label: () => tr("Data quality"), icon: ShieldCheck },
};

// Simple mode: plain destinations, some under a shorter name
export const SIMPLE_NAV: { view: ViewId; label: () => string }[] = [
  { view: "overview", label: () => tr("Home") }, { view: "regions", label: () => tr("Regions") }, { view: "map", label: () => tr("Map") },
  { view: "repeaters", label: () => tr("Repeaters") }, { view: "join", label: () => tr("Join") }, { view: "wardrive", label: () => tr("Measure") },
  { view: "help", label: () => tr("Help") },
];
// the phone's bottom bar holds the first five
export const PHONE_BAR = SIMPLE_NAV.filter((n) => n.view !== "regions" && n.view !== "join");

export const EXPERT_FAMILIES: { label: () => string; views: ViewId[] }[] = [
  { label: () => tr("Network"), views: ["overview", "regions", "map", "repeaters"] },
  { label: () => tr("Traffic"), views: ["packets", "traffic", "observers"] },
  { label: () => tr("Models"), views: ["radio", "validation", "planner", "wardrive"] },
  { label: () => tr("Data"), views: ["quality", "help"] },
];

// One line per ported view; Simple "overview" is the home, an Expert "overview" entry is the Expert overview.
// (No lazy(): the page is a single file, splitting buys nothing.)
const PORTED: Partial<Record<ViewId, React.ComponentType>> = {
  map: MapView,
  wardrive: WardriveView,
  repeaters: Repeaters,
  traffic: Traffic,
  observers: Observers,
  quality: Quality,
  validation: Validation,
  packets: Packets,
  join: Join,
  heard: Heard,
  help: Help,
  regions: Regions,
  overview: Overview,
  radio: Radio,
  planner: Planner,
};

const pending = new Map<ViewId, React.ComponentType>();

/** The component drawing a view in a mode; stable per view so React never remounts it needlessly. */
export function viewComponent(view: ViewId, mode: "simple" | "expert"): React.ComponentType | null {
  if (view === "overview" && mode === "simple") return Home;
  const ported = PORTED[view];
  if (ported) return ported;
  if (!pending.has(view)) pending.set(view, () => <Pending view={view} />);
  return pending.get(view)!;
}
