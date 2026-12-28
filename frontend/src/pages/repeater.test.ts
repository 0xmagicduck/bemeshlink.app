import { readFileSync } from "node:fs";
import { fireEvent, waitFor } from "@testing-library/react";

// The page "My repeater" (meshinsight/web/repeater.*), in English, against answers of the service.
const web = (name: string) => readFileSync("../meshinsight/web/" + name, "utf8");
const KEY = "ab".repeat(32), OTHER = "cd".repeat(32), TOKEN = "t".repeat(43), REQUEST = "0123456789abcdef";
const $ = <E extends HTMLElement = HTMLElement>(id: string) => document.getElementById(id) as E;

test("find, prove and describe: what the site shows, what the radio gets, and a refusal that does not last", async () => {
  const asked: string[] = [];
  let hidden = true;
  vi.stubGlobal("fetch", vi.fn(async (path: string, options: RequestInit) => {
    const url = new URL(path, "http://x"), answer = (status: number, body: unknown) => new Response(JSON.stringify(body), { status });
    asked.push(path);
    if (url.pathname === "/api/v1/nodes") {
      const items = [{ pk: OTHER, name: "Toit", type: "repeater", region: true }, { pk: KEY, name: "Toit de Paris", type: "repeater", region: false }]
        .filter((n) => (n.pk === url.searchParams.get("q") || n.name.includes(url.searchParams.get("q")!)) && (n.region || url.searchParams.get("region") !== "true"));
      return answer(200, { data: { items, total: items.length } });
    }
    if (url.pathname.startsWith("/api/v1/privacy/requests/")) return answer(200, { key: KEY, action: "claim", state: "done" });
    if (hidden) return answer(403, {});
    const sheet = options.method === "POST" ? JSON.parse(options.body as string) : null;
    return answer(200, { key: url.pathname.split("/")[4], name: null, since: 1, state: "live", sheet });
  }));
  localStorage.setItem("rp-mine", JSON.stringify([{ key: OTHER, token: TOKEN, name: "Toit" }]));
  document.body.innerHTML = '<a class="pg-brand" href="/"></a>' + web("repeater.html");
  new Function("REPEATER_MESSAGES", "PAGE_LANG", web("repeater.js"))({}, "en");

  // refused, then clicked again: the address is the same, and it is asked again all the same
  const mine = () => $("rp-list").querySelector("a")!;
  fireEvent.click(mine());
  await waitFor(() => expect($("rp-note")).toHaveTextContent("This repeater is hidden"));
  hidden = false;
  fireEvent.click(mine());
  await waitFor(() => expect($("rp-own")).not.toHaveAttribute("hidden"));

  // by name, only what the site shows; the first one found takes the focus
  fireEvent.click(document.querySelector("#rp-own [data-other]")!);
  $<HTMLInputElement>("rp-q").value = "Toit";
  fireEvent.submit($("rp-search"));
  await waitFor(() => expect(document.activeElement).toHaveAttribute("value", OTHER));
  expect($("rp-found").querySelectorAll("input")).toHaveLength(1);

  // proven, but its name is not known here: "set name …" is not to be pasted
  location.hash = `#${REQUEST}.${TOKEN}`;
  await waitFor(() => expect($("rp-restore")).toHaveTextContent("set name …"));
  expect(document.querySelector('[data-copy="rp-restore"]')).toHaveAttribute("hidden");

  // described, though the site has no page for it
  const saved = async (words: string, seen: boolean) => {
    await waitFor(() => expect($("rp-own")).not.toHaveAttribute("hidden"));
    $<HTMLInputElement>("rp-gain").value = "2.15";
    fireEvent.submit($("rp-form"));
    await waitFor(() => expect($("rp-saved")).toHaveTextContent(words));
    expect($("rp-see").hidden).toBe(!seen);
  };
  // the 3D scanner is told too: its model waits for the site, not for a position
  const scanner = vi.fn();
  document.addEventListener("rp-own", (event) => scanner((event as CustomEvent).detail));
  fireEvent.click($("rp-next"));
  await saved("It will show once the site follows this repeater", false);
  expect(scanner).toHaveBeenLastCalledWith({ key: KEY, token: TOKEN, shown: false, placed: false });
  location.hash = "#key=" + OTHER;
  await waitFor(() => expect($("rp-since")).toHaveTextContent(OTHER.slice(0, 8)));
  await saved("Everyone can read it", true);
  expect(asked.some((path) => path.includes(TOKEN))).toBe(false);
});
