/* Images shared by link: the page that sends one (images.html) and the page behind a link (image.html).
   The browser that sent an image holds the token that deletes it, in "bi-images". */
(function () {
  "use strict";
  const T = (s) => IM_MESSAGES[s] || s;
  const $ = (id) => document.getElementById(id);
  const API = "/api/v1/images", KEY = "bi-images", OWNER = "fb-owner";      // the owner's token is the one of the ideas board
  const MAX_BYTES = 15 * 1024 * 1024;       // images.py says the same
  const ERRORS = {
    401: T("Token refused."),
    404: T("This image is no longer there."),
    408: T("The image did not arrive whole. Check your network and try again."),
    409: T("We have already checked this image. If the problem remains, write to the address in the legal notice."),
    413: T("This image is over 15 MB."),
    415: T("This file cannot be cleaned: it is damaged, has too many pixels, or is not a JPEG, PNG or WebP image."),
    429: T("Too many images from this connection. Try again later, or delete one."),
  };
  const day = new Intl.DateTimeFormat(document.documentElement.lang, {dateStyle: "long", timeStyle: "short"});
  const until = (ts) => T("It is deleted on {when}.").replace("{when}", () => day.format(ts * 1000));

  function say(text, kind) {
    const state = $("im-state");
    if (kind) state.dataset.kind = kind; else delete state.dataset.kind;
    state.textContent = text;
  }

  async function call(path, options = {}) {
    let response;
    try {
      response = await fetch(path, {cache: "no-store", ...options});
    } catch (error) {
      throw new Error(T("No connection. Check your network and try again."));
    }
    if (!response.ok) throw Object.assign(new Error(ERRORS[response.status] || T("The service is unavailable. Try again in a moment.")), {status: response.status});
    return response;
  }
  const bearer = (token) => ({headers: {Authorization: "Bearer " + token}});

  let kept = [];
  function mine() {
    try {
      kept = JSON.parse(localStorage.getItem(KEY) || "[]");
    } catch (error) { /* storage is disabled: what this page knows */ }
    return kept.filter((image) => image.ends > Date.now());       // by this device's clock, wrong or not
  }
  /** Whether the browser really kept them. */
  function keep(images) {
    kept = images;
    try {
      if (images.length) localStorage.setItem(KEY, JSON.stringify(images)); else localStorage.removeItem(KEY);
      return true;
    } catch (error) { return false; }
  }

  /** Delete an image this browser sent; one that is already gone is a success too. */
  async function drop({id, token}) {
    try {
      await call(`${API}/${id}`, {method: "DELETE", ...bearer(token)});
    } catch (error) {
      if (error.status !== 404) throw error;
    }
    keep(mine().filter((image) => image.id !== id));
  }

  /* ---------------------------------------------------------------- the page that sends */
  function sender() {
    const form = $("im-form"), file = $("im-file"), preview = $("im-preview"), link = $("im-link");

    function list() {
      const images = mine();
      keep(images);
      $("im-mine").hidden = !images.length;
      $("im-list").replaceChildren(...images.map((image) => {
        const row = document.createElement("li"), open = document.createElement("a"), when = document.createElement("span"), button = document.createElement("button");
        open.href = "/i/" + image.id;
        open.textContent = image.name || T("Image");
        when.textContent = until(image.expires);
        button.type = "button";
        button.className = "pg-btn";
        button.textContent = T("Delete");
        button.setAttribute("aria-label", T("Delete {name}").replace("{name}", () => open.textContent));
        button.addEventListener("click", async () => {
          button.disabled = true;
          try {
            await drop(image);
            if (link.value.endsWith(image.id)) $("im-done").hidden = true;
            say(T("Image deleted."), "done");
            list();
          } catch (error) {
            button.disabled = false;
            say(error.message, "error");
          }
        });
        row.append(open, when, button);
        return row;
      }));
    }

    file.addEventListener("change", () => {
      URL.revokeObjectURL(preview.src);
      const chosen = file.files[0];
      preview.hidden = !chosen;
      if (chosen) preview.src = URL.createObjectURL(chosen);
      say(chosen && chosen.size > MAX_BYTES ? ERRORS[413] : "", "error");
    });
    preview.addEventListener("error", () => { preview.hidden = true; });

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const chosen = file.files[0];
      if (!chosen) return;
      if (chosen.size > MAX_BYTES) return say(ERRORS[413], "error");
      const seconds = Number(new FormData(form).get("keep"));
      $("im-send").disabled = file.disabled = true;
      say(T("Sending…"), "wait");
      try {
        const answer = await call(`${API}?keep=${seconds}`, {method: "POST", body: chosen});
        const {id, path, token, expires} = await answer.json();
        // its name stays in this browser: the server never receives it
        const safe = keep([{id, token, expires, ends: Date.now() + seconds * 1000, name: chosen.name}, ...mine()]);
        link.value = location.origin + path;
        $("im-until").textContent = until(expires);
        $("im-done").hidden = false;
        form.reset();
        preview.hidden = true;
        say(safe ? "" : T("This browser keeps no data. To delete the image early, do it before you leave this page."));
        list();
        $("im-done").focus();
      } catch (error) {
        say(error.message, "error");
      }
      $("im-send").disabled = file.disabled = false;
    });

    $("im-copy").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      link.select();
      try {
        await navigator.clipboard.writeText(link.value);
        button.textContent = T("Copied");
        setTimeout(() => { button.textContent = T("Copy the link"); }, 2000);
      } catch (error) { /* the link is selected: the keyboard copies it */ }
    });
    $("im-share").hidden = !navigator.share;
    $("im-share").addEventListener("click", () => navigator.share({url: link.value}).catch(() => {}));
    list();
  }

  /* ---------------------------------------------------------------- the page behind a link */
  function viewer(main) {
    const {id, state} = main.dataset, expires = Number(main.dataset.expires);
    const left = expires - Number(main.dataset.now), ends = Date.now() + left * 1000;       // this device's clock may be wrong
    const show = (next) => {
      main.dataset.state = next;
      if (next === "gone") $("im-picture").removeAttribute("src");
    };
    if (state === "gone") return;
    $("im-until").textContent = until(expires);
    // an open page ends with the image. In steps: a timer holds 24 days at most, and sleeps with the computer
    const watch = setInterval(() => { if (Date.now() >= ends) { clearInterval(watch); show("gone"); say(""); } }, 1000);

    const picture = $("im-picture"), failed = () => { $("im-failed").hidden = main.dataset.state !== "live"; };
    picture.addEventListener("error", failed);
    if (state === "live" && picture.complete && picture.src && !picture.naturalWidth) failed();

    let token = "";
    try { token = localStorage.getItem(OWNER) || ""; } catch (error) { /* asked below */ }
    // the owner deletes any image here: one put back may well be reported again, by mail
    const own = mine().find((image) => image.id === id) || (token && {id, token});
    $("im-delete").hidden = !own;
    const act = (work) => async (event) => {
      event.preventDefault();
      try {
        await work();
      } catch (error) {
        if (error.status === 404) show("gone");
        say(error.message, "error");
      }
    };
    $("im-delete").addEventListener("click", act(async () => {
      await drop(own);
      show("gone");
      say(T("Image deleted."), "done");
    }));
    $("im-report-form").addEventListener("submit", act(async () => {
      await call(`${API}/${id}/report`, {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({text: $("im-why").value, lang: PAGE_LANG})});
      show("reported");
      say(T("Thank you. The image is hidden, and we will check it."), "done");
    }));

    async function check() {
      const report = await (await call(`${API}/${id}`, bearer(token))).json();
      const image = await (await call(`/i/${id}/image`, bearer(token))).blob();
      try { localStorage.setItem(OWNER, token); } catch (error) { /* asked again next time */ }
      $("im-reason").textContent = report.report || T("No explanation was given.");
      $("im-hidden").src = URL.createObjectURL(image);
      $("im-owner").hidden = true;
      $("im-check").hidden = false;
      say("");
    }
    $("im-unlock").addEventListener("submit", act(async () => { token = $("im-token").value.trim(); await check(); }));
    $("im-restore").addEventListener("click", act(async () => {
      await call(`${API}/${id}/restore`, {method: "POST", ...bearer(token)});
      location.reload();
    }));
    $("im-remove").addEventListener("click", act(async () => {
      await call(`${API}/${id}`, {method: "DELETE", ...bearer(token)});
      show("gone");
      say(T("Image deleted."), "done");
    }));
    if (state === "reported" && token) check().catch(() => {});
  }

  const main = $("content");
  if ("state" in main.dataset) viewer(main); else sender();
})();
