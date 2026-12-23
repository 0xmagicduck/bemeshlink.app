// "My node": asks for a one-time code, then watches the request until the radio's signed advert proves it.
// The request and its private token live in the address (#id.token, never sent to the server by the browser):
// the page can be reloaded or kept for later without storing anything.
(() => {
  const T = (s) => NODE_MESSAGES[s] || s;
  const LOCALE = PAGE_LANG === "en" ? "en-GB" : PAGE_LANG + "-BE";
  const API = "/api/v1/privacy/requests";
  const $ = (id) => document.getElementById(id);
  const when = (ts) => new Date(ts * 1000).toLocaleString(LOCALE, { dateStyle: "long", timeStyle: "short" });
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

  // where the owner stands: a step before `now` is done, the ones after wait
  function steps(now) {
    [...$("nd-steps").children].forEach((step, i) => {
      step.dataset.step = i + 1 < now ? "done" : i + 1 === now ? "now" : "";
      if (i + 1 === now) step.setAttribute("aria-current", "step"); else step.removeAttribute("aria-current");
    });
  }

  function say(kind, text) {
    $("nd-state").dataset.kind = kind;
    if ($("nd-state").textContent !== text) $("nd-state").textContent = text;     // not read out again at every check
  }

  const show = (id) => { for (const part of ["nd-form", "nd-proof"]) $(part).hidden = part !== id; };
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
    const found = current(), key = /^#key=([0-9a-f]{64})$/i.exec(location.hash);
    if (key) {       // from the repeater's sheet: its key is already in the field
      $("nd-key").value = key[1].toLowerCase();
      history.replaceState(null, "", location.pathname);
    }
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
      if ($("nd-proof").hidden) $("nd-error").textContent = failure(error);       // opened from a kept address
      else say("error", failure(error));
      timer = setTimeout(watch, 30000);
      return;
    }
    const late = r.state === "open" && r.expires * 1000 < Date.now(), wasOpen = !$("nd-proof").hidden;
    $("nd-proof").toggleAttribute("data-open", r.state === "open" && !late);
    $("nd-steps").hidden = late;       // a code that works no more is not shown
    $("nd-again").classList.toggle("is-primary", late);
    $("nd-again").textContent = T(late ? "Ask for a new code" : "Make another request");
    $("nd-error").textContent = "";
    $("nd-what").textContent = T(ASKED[r.action]);
    $("nd-ready").hidden = r.action !== "export" || r.state === "open";
    if (r.state === "open") {
      $("nd-proof-h").textContent = T("Prove it with the radio");
      $("nd-code").textContent = r.code;
      $("nd-cli").textContent = "set name " + r.code + "\nadvert";
      steps(1);
      say(late ? "error" : "wait", T(late ? "This code has expired." : "Waiting for the advert…"));
      $("nd-heard").textContent = T("This page checks by itself. Last check: {time}.").replace("{time}", new Date().toLocaleTimeString(LOCALE));
      $("nd-until").textContent = late ? "" : T("This code works until {date}. You can close this page and come back to the same address.").replace("{date}", when(r.expires));
      show("nd-proof");
      if (focus) $("nd-proof").focus();
      if (late) history.replaceState(null, "", location.pathname);
      else timer = setTimeout(watch, 10000);
      return;
    }
    $("nd-proof-h").textContent = T("Your radio has proven it");
    say("done", result(r));
    steps(4);
    $("nd-heard").textContent = "";
    $("nd-until").textContent = "";
    show("nd-proof");
    if (wasOpen) $("nd-proof").focus();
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
      say("error", failure(error));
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
