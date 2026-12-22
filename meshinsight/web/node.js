// "My node": asks for a one-time code, then watches the request until the radio's signed advert proves it.
// The request and its private token live in the address (#id.token, never sent to the server by the browser):
// the page can be reloaded or kept for later without storing anything.
(() => {
  const T = (s) => NODE_MESSAGES[s] || s;
  const API = "/api/v1/privacy/requests";
  const $ = (id) => document.getElementById(id);
  const when = (ts) => new Date(ts * 1000).toLocaleString(NODE_LANG + "-BE", { dateStyle: "long", timeStyle: "short" });
  const ERRORS = {
    400: "This is not a full public key: 64 characters, from 0 to 9 and a to f.",
    429: "Too many requests from your connection. Try again in a minute.",
    503: "The service does not answer right now. Try again later.",
  };
  const ASKED = {
    hide: "Request: hide the node.", show: "Request: show the node again.",
    export: "Request: export the data of the node.", erase: "Request: erase the node.",
  };
  let timer = 0;

  const show = (id) => { for (const part of ["nd-form", "nd-proof", "nd-done"]) $(part).hidden = part !== id; };
  const current = () => /^#([0-9a-f]{16})\.([\w-]{43})$/.exec(location.hash);

  async function call(path, token, body) {
    const headers = token ? { Authorization: "Bearer " + token } : {};
    if (body) headers["Content-Type"] = "application/json";
    const response = await fetch(API + path, { method: body ? "POST" : "GET", headers, cache: "no-store",
      body: body && JSON.stringify(body) });
    if (!response.ok) throw Object.assign(new Error(), { status: response.status });
    return response;
  }

  const failure = (error) => T(ERRORS[error.status] || (error.status ? "The request was refused." : "No connection to the site."));

  function result(r) {
    if (r.state === "cancelled") return T("This erasure was given up: the node was shown again.");
    if (r.action === "hide") return T("The node is hidden. It leaves the site within a minute or two.");
    if (r.action === "show") return T("The node is no longer hidden. It comes back with its next advert.");
    if (r.action === "export") return T("Your export is ready. You can download it from this address until {date}.").replace("{date}", when(r.expires));
    return r.state === "queued"
      ? T("The node is hidden. Its data can be deleted from {date}; until then, the action Show gives up the erasure.").replace("{date}", when(r.erase_after))
      : T("The node is erased.");
  }

  async function watch(focus) {
    clearTimeout(timer);
    const found = current();
    if (!found) { show("nd-form"); return; }
    const [, id, token] = found;
    let r;
    try {
      r = await (await call("/" + id, token)).json();
    } catch (error) {
      if (error.status === 404) {
        history.replaceState(null, "", location.pathname);
        show("nd-form");
        $("nd-error").textContent = T("This request has expired or was replaced. Ask for a new code.");
        return;
      }
      $("nd-state").textContent = failure(error);
      timer = setTimeout(watch, 30000);
      return;
    }
    if (r.state === "open") {
      const late = r.expires * 1000 < Date.now();
      $("nd-code").textContent = r.code;
      $("nd-cli").textContent = "set name " + r.code;
      $("nd-what").textContent = T(ASKED[r.action]);
      $("nd-state").textContent = T(late ? "This code has expired. Ask for a new one." : "Waiting for the advert…");
      $("nd-until").textContent = T("This code works until {date}. You can close this page and come back to the same address.").replace("{date}", when(r.expires));
      show("nd-proof");
      if (focus) $("nd-proof").focus();
      if (late) history.replaceState(null, "", location.pathname);
      else timer = setTimeout(watch, 10000);
      return;
    }
    const seen = $("nd-done").hidden && !$("nd-proof").hidden;
    $("nd-result").textContent = result(r);
    $("nd-download").hidden = r.action !== "export";
    show("nd-done");
    if (seen) $("nd-done").focus();
  }

  $("nd-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    $("nd-error").textContent = "";
    $("nd-go").disabled = true;
    try {
      const made = await (await call("", null, { key: $("nd-key").value.trim().toLowerCase(),
        action: new FormData($("nd-form")).get("action") })).json();
      history.replaceState(null, "", "#" + made.id + "." + made.token);
      await watch(true);
    } catch (error) {
      $("nd-error").textContent = failure(error);
    } finally {
      $("nd-go").disabled = false;
    }
  });

  $("nd-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("nd-code").textContent);
      $("nd-copy").textContent = T("Copied");
      setTimeout(() => { $("nd-copy").textContent = T("Copy the code"); }, 2000);
    } catch { getSelection().selectAllChildren($("nd-code")); }
  });

  $("nd-download").addEventListener("click", async () => {
    const [, id, token] = current();
    $("nd-download").disabled = true;
    try {
      const url = URL.createObjectURL(await (await call(`/${id}/export`, token)).blob());
      const link = Object.assign(document.createElement("a"), { href: url, download: "node.json" });
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
      $("nd-result").textContent = failure(error);
    } finally {
      $("nd-download").disabled = false;
    }
  });

  $("nd-again").addEventListener("click", () => {
    history.replaceState(null, "", location.pathname);
    show("nd-form");
    $("nd-key").focus();
  });
  addEventListener("hashchange", () => watch());
  watch();
})();
