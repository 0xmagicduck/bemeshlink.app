// Every view of the dashboard: its label, icon, place in the navigation and component.
import { Home } from "@/views/home/Home";
import { MapView } from "@/views/map/MapView";
import { WardriveView } from "@/views/wardrive/Wardrive";
import { Incidents } from "@/views/incidents/Incidents";
import { Repeaters } from "@/views/repeaters/Repeaters";
import { Observers } from "@/views/observers/Observers";
import { Packets } from "@/views/packets/Packets";
import { Quality } from "@/views/quality/Quality";
import { Traffic } from "@/views/traffic/Traffic";
import { Validation } from "@/views/validation/Validation";
import { Join } from "@/views/join/Join";
import { Ask } from "@/views/ask/Ask";
import { Heard } from "@/views/heard/Heard";
import { Help } from "@/views/help/Help";
import { Regions } from "@/views/regions/Regions";
import { Overview } from "@/views/overview/Overview";
import { Radio } from "@/views/radio/Radio";
import { Planner } from "@/views/planner/Planner";
import {
  Activity, ArrowLeftRight, CircleAlert, MessageCircleQuestionMark, Crosshair, Eye, House, LayoutGrid, LifeBuoy, Map as MapIcon, MapPin,
  Package, RadioTower, ShieldCheck, UserPlus, Waypoints, type LucideIcon,
} from "lucide-react";
import type { ViewId } from "./route";
import { tr } from "@/lib/i18n";
import { HAS_ASK, MERLE } from "@/lib/page";

type View = { label: () => string; icon: LucideIcon };

// labels are read when drawn, once the page language is set
export const VIEWS: Record<ViewId, View> = {
  overview: { label: () => tr("Overview"), icon: House },
  incidents: { label: () => tr("Incidents"), icon: CircleAlert },
  regions: { label: () => tr("Provinces"), icon: LayoutGrid },
  map: { label: () => tr("Map & topology"), icon: MapIcon },
  repeaters: { label: () => tr("Repeaters"), icon: RadioTower },
  join: { label: () => tr("Join"), icon: UserPlus },
  heard: { label: () => tr("Am I heard?"), icon: Waypoints },
  ask: { label: () => tr`Ask ${MERLE}`, icon: MessageCircleQuestionMark },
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
  { view: "overview", label: () => tr("Home") }, { view: "incidents", label: () => tr("Incidents") }, { view: "map", label: () => tr("Map") },
  { view: "repeaters", label: () => tr("Repeaters") }, { view: "regions", label: () => tr("Provinces") }, { view: "heard", label: () => tr("Am I heard?") },
  { view: "ask", label: () => tr`Ask ${MERLE}` }, { view: "join", label: () => tr("Join") }, { view: "wardrive", label: () => tr("Measure") },
  { view: "help", label: () => tr("Help") },
];
/** Whether a view exists here: regions need a national report, questions a server that answers them. */
export const present = (view: ViewId, hasAreas: boolean) => (view !== "regions" || hasAreas) && (view !== "ask" || HAS_ASK);
/** The phone's bottom bar, the same in both modes: these four and "More", whose sheet holds every other view. */
export const PHONE_BAR = SIMPLE_NAV.slice(0, 4);

export const EXPERT_FAMILIES: { label: () => string; views: ViewId[] }[] = [
  { label: () => tr("Network"), views: ["overview", "incidents", "map", "repeaters", "regions", "heard", "ask"] },
  { label: () => tr("Traffic"), views: ["packets", "traffic", "observers"] },
  { label: () => tr("Models"), views: ["radio", "validation", "planner", "wardrive"] },
  { label: () => tr("Data"), views: ["quality", "help"] },
];

/** Whether a view reads sections that follow the app in the page (render.py: FIRST_SECTIONS holds the others). */
export const waitsForSections = (view: ViewId, mode: "simple" | "expert") =>
  !(view === "map" || view === "incidents" || view === "heard" || view === "ask" || (view === "overview" && mode === "simple"));

// One line per view; Simple "overview" is the home, the "overview" entry is the Expert overview.
// (No lazy(): the page is a single file, splitting buys nothing.)
const VIEW_COMPONENTS: Record<ViewId, React.ComponentType> = {
  incidents: Incidents,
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
  ask: Ask,
  help: Help,
  regions: Regions,
  overview: Overview,
  radio: Radio,
  planner: Planner,
};

/** The component drawing a view in a mode; stable per view so React never remounts it needlessly. */
export function viewComponent(view: ViewId, mode: "simple" | "expert"): React.ComponentType | null {
  if (view === "overview" && mode === "simple") return Home;
  return VIEW_COMPONENTS[view] ?? null;
}
