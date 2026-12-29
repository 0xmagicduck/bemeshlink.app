// WebMCP (https://webmachinelearning.github.io/webmcp/): what an AI agent in the visitor's browser can ask this page. The
// answers come from the report the page already holds, so a position stays in this browser, as the coverage card says.
// Written for agents, in English like the MCP server's tools; the sentences of an answer follow the page's language.
import { REPORT, loadPart } from "@/lib/page";
import { reachAt, reachContext } from "@/lib/logic/models.js";
import { sentence, verdict as level } from "@/lib/outages";
import { areaName, availOf, byImportance, fell, holds, inService, isDeclared, plain, searchKey, stateOf, type Repeater } from "@/lib/relays";
import { nameOf } from "@/lib/report";
import { adviceText, outsideRegion, verdict, type Model, type Result } from "@/views/map/Reach";
import { VIEW_IDS, hashFor, type ViewId } from "./route";

type Input = Record<string, unknown>;
type Schema = { type: string; [key: string]: unknown };
export type Tool = { name: string; title: string; description: string; inputSchema: Schema; outputSchema: Schema; readOnly: boolean; execute(input: Input): Promise<object> };
type Registry = { registerTool(tool: object): Promise<void> | void };

const LIMIT = 20;
const time = (seconds: number | null | undefined) => (seconds ? new Date(seconds * 1000).toISOString() : null);
const generated = () => time(REPORT.meta.generated);
const object = (properties: object, required: string[] = []): Schema => ({ type: "object", properties, required });
const text = { type: "string" }, number = { type: "number" };
/** The sections after the app (page.ts) are in once the page is parsed. */
const parsed = () => new Promise<unknown>((done) => document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", done, { once: true }) : done(0));

const found = (n: Repeater) => ({
  public_key: n.pk, name: n.name, status: stateOf(n).status, state: stateOf(n).label, area: areaName(n.area, REPORT.areas) || null,
  availability_30_days: availOf(n, n.up30), silent_since: isDeclared(n) ? time(fell(n, REPORT.meta.generated)) : null,
  url: new URL("#node=" + n.pk, location.href).href,
});

export const TOOLS: Tool[] = [
  {
    name: "get_mesh_status", title: "Mesh status", readOnly: true,
    description: "Health of the MeshCore radio mesh this page shows: overall level and a summary of its repeaters and outages.",
    inputSchema: object({}), outputSchema: object({ generated: text, region: text, level: text, summary: text }),
    execute: async () => ({ generated: generated(), region: REPORT.meta.region.name, level: level(REPORT), summary: sentence(REPORT) }),
  },
  {
    name: "find_repeaters", title: "Find repeaters", readOnly: true,
    description: `Search the repeaters of the mesh, the most important first, ${LIMIT} at most. Set outages to true for those that are down now.`,
    inputSchema: object({
      query: { type: "string", description: "Words of its name, or the start of its public key. Leave out for all." },
      outages: { type: "boolean", description: "Only the repeaters whose outage is declared." },
    }),
    outputSchema: object({ generated: text, total: number, repeaters: { type: "array", items: { type: "object" } } }),
    async execute({ query, outages }) {
      const typed = String(query ?? "").trim();
      const all = byImportance((REPORT.nodes as Repeater[]).filter((n) => inService(n) && (outages !== true || isDeclared(n))
        && (!typed || (!!plain(typed) && holds(n.name, typed)) || n.pk.startsWith(searchKey(typed)))));
      return { generated: generated(), total: all.length, repeaters: all.slice(0, LIMIT).map(found) };
    },
  },
  {
    name: "check_reach", title: "Check reach at a point", readOnly: true,
    description: "Estimate whether a MeshCore radio at a point can reach the main mesh, and which repeaters would answer. A model's prediction, computed in this browser: the position is not sent.",
    inputSchema: object({
      lat: { type: "number", minimum: -90, maximum: 90, description: "Latitude in decimal degrees." },
      lon: { type: "number", minimum: -180, maximum: 180, description: "Longitude in decimal degrees." },
      device: { type: "string", enum: ["street", "window", "roof"], description: "Handheld outside (default), inside near a window, or antenna on the roof." },
    }, ["lat", "lon"]),
    outputSchema: object({ generated: text, probability: number, verdict: text, by_device: { type: "object" }, advice: text, outside_region: { type: "boolean", description: "Repeaters are less well known there: the estimate is rough." }, best_repeaters: { type: "array", items: { type: "object" } } }),
    async execute({ lat, lon, device = "street" }) {
      if (typeof lat !== "number" || typeof lon !== "number" || !(Math.abs(lat) <= 90 && Math.abs(lon) <= 180)) throw new Error("lat and lon must be coordinates in decimal degrees");
      await parsed();
      const { planner, coverage } = await loadPart("reach") ? REPORT : {} as typeof REPORT;
      const model = reachContext(planner, coverage) as Model | null;
      if (!model) throw new Error("The radio model is not available in this snapshot");
      if (!Object.hasOwn(model.devices, String(device))) throw new Error("device must be street, window or roof");
      const r = reachAt(model, lat, lon, String(device)) as Result;
      return { generated: generated(), probability: r.p, verdict: verdict(r.p), by_device: r.byDevice, advice: adviceText(r.advice),
        outside_region: outsideRegion(REPORT, [lat, lon], r.km),
        best_repeaters: r.best.map((b) => ({ public_key: b.pk, name: nameOf(b.pk), probability: b.p, km: b.km, direction: b.dir })) };
    },
  },
  {
    name: "open_view", title: "Open a view", readOnly: false,
    description: "Show the visitor a view of this dashboard, or the sheet of one repeater.",
    inputSchema: object({
      view: { type: "string", enum: [...VIEW_IDS] },
      public_key: { type: "string", description: "The repeater to show, from find_repeaters. It wins over view." },
    }),
    outputSchema: object({ url: text }),
    async execute({ view, public_key: pk }) {
      if (pk !== undefined && !REPORT.nodes.some((n) => n.pk === pk)) throw new Error("Unknown repeater: use a public_key from find_repeaters");
      if (pk === undefined && !VIEW_IDS.includes(view as ViewId)) throw new Error("view must be one of " + VIEW_IDS.join(", "));
      location.hash = pk === undefined ? hashFor(view as ViewId) : "#node=" + pk;
      if (pk === undefined) scrollTo(0, 0);   // as navigate() does: the router takes a bare hash change for Back or Forward
      return { url: location.href };
    },
  },
];

/** Offers the tools where the browser has the API: the current draft's window.toolManager, or the flat shape of the Chrome
 *  releases before it. A repeater's name was written by a stranger: every answer is marked untrusted. */
export async function offerTools() {
  const { toolManager } = window as { toolManager?: Registry }, { modelContext } = document as { modelContext?: Registry };
  await Promise.all(TOOLS.map(async ({ name, title, description, inputSchema, outputSchema, readOnly, execute }) => {
    try {
      if (toolManager) await toolManager.registerTool({ name, execute, naturalLanguageProperties: { title, description, inputSchema, outputSchema,
        annotations: { effectHint: readOnly ? "none" : "modifies", outputTrustHint: "untrusted" } } });
      else await modelContext?.registerTool({ name, title, description, inputSchema, annotations: { readOnlyHint: readOnly, untrustedContentHint: true },
        // there a rejection loses its message on the way to the agent
        execute: (input: Input) => execute(input).catch((error: Error) => ({ error: error.message })) });
    } catch (error) {   // a draft API: the page never depends on it
      console.warn(`WebMCP: ${name}:`, error);
    }
  }));
}
