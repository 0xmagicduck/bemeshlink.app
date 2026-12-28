// URLs: #view?key=value… (filters, sort, layers) · #node=<public key> (a repeater over the current
// view). Old anchors (#overview, #repeaters, #signal, #method) keep working: links circulate.
// Two modes share the URLs: Simple (default) shows plain-language panels, Expert every model; a view
// that only exists in Expert switches to it, with a notice and a way back.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { HAS_ASK } from "@/lib/page";

export const VIEW_IDS = ["overview", "incidents", "regions", "map", "repeaters", "join", "heard", "ask", "help", "wardrive",
  "packets", "traffic", "observers", "radio", "validation", "planner", "quality"] as const;
export type ViewId = (typeof VIEW_IDS)[number];
export type Mode = "simple" | "expert";
export type Params = Record<string, string>;

export const EXPERT_ONLY = new Set<ViewId>(["validation", "packets", "traffic", "radio", "planner", "observers", "quality"]);
const ALIASES: Record<string, ViewId> = { signal: "radio", method: "help", home: "overview", relays: "repeaters" };
// what a view stands on: "map" floats its instruments over the atlas, any other view is a sheet over it
export const surfaceOf = (view: ViewId, mode: Mode) => (view === "overview" && mode === "simple") || view === "map" || view === "incidents" ? "map" : "sheet";

type Parsed = { view: ViewId; params: Params; anchor: string | null } | { node: string } | null;

export function parseHash(hash: string, hasAreas = true, hasAsk = HAS_ASK): Parsed {
  const decoded = (text: string) => { try { return decodeURIComponent(text); } catch { return text; /* a stray % in a shared link: read it as typed */ } };
  let raw = hash.replace(/^#/, "");
  if (/^node(=|%3D)/i.test(raw)) return { node: decoded(raw).slice(5) };
  if (!raw.includes("?") && /%3F/i.test(raw)) raw = decoded(raw);   // a link encoded whole by what shared it
  const [head, query = ""] = raw.split(/\?(.*)/s);
  const path = decoded(head);   // the query stays as it is: URLSearchParams decodes it
  // the skip link and an old link to a request (views/merle/panel.ts: takeLink) both leave the view where it is
  if (path === "content" || /^support($|=)/i.test(path)) return null;
  const named = (ALIASES[path] || path) as ViewId;
  const known = VIEW_IDS.includes(named) && (named !== "regions" || hasAreas) && (named !== "ask" || hasAsk);
  return { view: known ? named : "overview", params: Object.fromEntries(new URLSearchParams(query)), anchor: path === "method" || path === "signal" ? path : null };
}

export function hashFor(view: ViewId, params: Params = {}) {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v !== null && v !== undefined));
  return "#" + view + (q.toString() ? "?" + q : "");
}

const store = {
  get(key: string) { try { return localStorage.getItem("mi-" + key); } catch { return null; } },
  set(key: string, value: string) { try { localStorage.setItem("mi-" + key, value); } catch { /* private mode */ } },
};

type Route = {
  view: ViewId; params: Params; node: string | null; anchor: string | null; mode: Mode;
  notice: string | null;
  navigate(view: ViewId, params?: Params, replace?: boolean): void;
  setParams(patch: Record<string, string | number | boolean | null | undefined>): void;
  openNode(pk: string): void;
  leaveNode(): void;
  setMode(mode: Mode): void;
  dismissNotice(): void;
};

const RouteContext = createContext<Route | null>(null);

export function useRoute() {
  const route = useContext(RouteContext);
  if (!route) throw new Error("useRoute outside RouteProvider");
  return route;
}

function initial(hasAreas: boolean) {
  const parsed = parseHash(location.hash, hasAreas);
  return parsed && "view" in parsed ? parsed : { view: "overview" as ViewId, params: {}, anchor: null };
}

export function RouteProvider({ children, hasAreas = true }: { children: React.ReactNode; hasAreas?: boolean }) {
  const [state, setState] = useState(() => {
    const parsed = parseHash(location.hash, hasAreas);
    return { ...initial(hasAreas), node: parsed && "node" in parsed ? parsed.node : null };
  });
  const [mode, setModeState] = useState<Mode>(() => (document.documentElement.dataset.mode === "expert" ? "expert" : "simple"));
  const [notice, setNotice] = useState<string | null>(null);

  const applyMode = useCallback((next: Mode) => {
    document.documentElement.dataset.mode = next;
    store.set("mode", next);
    setModeState(next);
  }, []);

  // an Expert-only view opened in Simple mode turns Expert on and says so
  useEffect(() => {
    if (EXPERT_ONLY.has(state.view) && mode === "simple") {
      applyMode("expert");
      setNotice("expert-switched");
    }
  }, [state.view, mode, applyMode]);

  const shown = useRef(state.view);
  shown.current = state.view;
  useEffect(() => {
    // a link of the page to another view starts at its top, as navigate() does; Back and Forward keep the browser's place
    let clicked = false;
    const click = (ev: MouseEvent) => {
      if (ev.button || ev.metaKey || ev.ctrlKey || ev.shiftKey || !(ev.target instanceof Element) || !ev.target.closest('a[href^="#"]')) return;
      clicked = true;
      setTimeout(() => { clicked = false; }, 100);
    };
    const apply = () => {
      const parsed = parseHash(location.hash, hasAreas);
      if (!parsed) return;
      if ("node" in parsed) return setState((s) => ({ ...s, node: parsed.node }));
      if (clicked && parsed.view !== shown.current && !parsed.anchor) scrollTo(0, 0);
      clicked = false;
      setState({ ...parsed, node: null });
    };
    addEventListener("click", click, true);
    addEventListener("hashchange", apply);
    addEventListener("popstate", apply);
    return () => { removeEventListener("click", click, true); removeEventListener("hashchange", apply); removeEventListener("popstate", apply); };
  }, [hasAreas]);

  const value = useMemo<Route>(() => ({
    ...state, mode, notice,
    navigate(view, params = {}, replace = false) {
      history[replace ? "replaceState" : "pushState"](null, "", hashFor(view, params));
      scrollTo(0, 0);
      setState({ view, params, anchor: null, node: null });
    },
    setParams(patch) {
      const params = { ...state.params };
      for (const [k, v] of Object.entries(patch)) {
        if (v === "" || v === null || v === undefined || v === false) delete params[k];
        else params[k] = String(v);
      }
      if (!state.node) history.replaceState(history.state, "", hashFor(state.view, params));
      setState((s) => ({ ...s, params }));
    },
    openNode(pk) {
      if (!pk || state.node === pk) return;
      history[state.node ? "replaceState" : "pushState"]({ node: true }, "", "#node=" + encodeURIComponent(pk));
      setState((s) => ({ ...s, node: pk }));
    },
    leaveNode() {
      if (!state.node) return;
      // Back closes a detail this page opened; a shared #node= link has no page to go back to
      if (history.state?.node) history.back();
      history.replaceState(null, "", hashFor(state.view, state.params));
      setState((s) => ({ ...s, node: null }));
    },
    setMode(next) {
      if (next === mode) return;
      applyMode(next);
      setNotice(null);
      if (EXPERT_ONLY.has(state.view) && next === "simple") {
        history.replaceState(null, "", hashFor("overview"));
        setState({ view: "overview", params: {}, anchor: null, node: null });
      }
    },
    dismissNotice() { setNotice(null); },
  }), [state, mode, notice, applyMode]);

  return <RouteContext.Provider value={value}>{children}</RouteContext.Provider>;
}
