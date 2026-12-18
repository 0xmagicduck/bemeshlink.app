  // ----------------------------------------------------------------- freshness
  // the page is a snapshot: say how old it is, in the reader's time zone, and warn when the
  // collector has stopped (a live analyzer will then show newer adverts and relays than this page)
  let freshTimer = null;
  function freshness() {
    let gen = D.meta.last_reception ?? (D.meta.counts.observations ? D.meta.generated : null);
    const el = $("#age"), ban = $("#stale"), t = $("#gen");
    if (gen !== null) {
      const date = new Date(gen * 1000);
      t.textContent = date.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
      t.dateTime = t.title = date.toISOString();
    } else {
      t.removeAttribute("datetime");
    }
    const tick = () => {
      const h = Math.max(0, (Date.now() / 1000 - gen) / 3600);
      const noData = !D.meta.counts.observations && gen === null;
      el.textContent = noData ? tr("No receptions") : h > 2 ? tr("Data delayed") : h > 0.75 ? tr("Awaiting new data") : tr("Data current");
      el.className = noData || h > 2 ? "age bad" : h > 0.75 ? "age warn" : "age";
      ban.hidden = !noData && h <= 2;
      if (!ban.hidden) ban.textContent = noData ? tr("The analysis window contains no receptions.") :
        tr`The latest reception is ${ago(h)} old. This dashboard reflects the mesh as it was then.`;
    };
    tick();
    if (freshTimer) clearInterval(freshTimer);
    freshTimer = setInterval(tick, 60000);
    // the live feed calls this for each packet it receives, so "last packet" stays current between analyses
    freshness.seen = (ts) => {
      if (!Number.isFinite(ts) || (gen !== null && ts <= gen)) return;
      gen = ts;
      // one blink of the status dot per newer reception (CSS: .age.seen)
      el.classList.remove("seen");
      void el.offsetWidth;
      el.classList.add("seen");
      const date = new Date(gen * 1000);
      t.textContent = date.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
      t.dateTime = t.title = date.toISOString();
      tick();
    };
  }
  // ------------------------------------------------------- watched repeaters
  // Which watched repeaters are down right now, which just went down, which came back up, and
  // which outages stay seen (down, or uncertain since the outage notice). Pure (states maps a
  // public key to [status, gap_h]) so the bundled logic stays testable.
  function watchTransitions(watch, seen, states, nodes) {
    const known = new Set(seen), down = [], back = [], seenNow = [];
    for (const pk of watch) {
      const entry = states[pk];
      const status = entry ? entry[0] : (nodes.get(pk) || {}).status;
      if (status === "down" || status === "likely-down") down.push(pk);
      else if (known.has(pk) && status === "up") back.push(pk);
      if (down.includes(pk) || (known.has(pk) && status !== "up")) seenNow.push(pk);
    }
    return { down, fresh: down.filter((pk) => !known.has(pk)), back, seen: seenNow };
  }
  // set by pwa() once alerts can work: the repeater drawer talks through it
  let repeaterWatch = null, lastStates = {};
  function pwa() {
    if (!isSecureContext || !("serviceWorker" in navigator)) return;
    const alertButton = $("#alerts"), installButton = $("#install"), status = $("#alert-status");
    const watchedButton = $("#watched-open"), watchedDialog = $("#watched");
    const lang = document.documentElement.lang, settingsKey = "mi-alerts:" + new URL(".", location.href).pathname;
    const registration = navigator.serviceWorker.register("sw.js");
    const feedback = (text) => { status.textContent = text; status.hidden = !text; };
    let installPrompt, enabled = false, remote = false, polling = false;
    const getSettings = () => {
      try { return JSON.parse(localStorage.getItem(settingsKey)) || {}; }
      catch { return {}; }
    };
    const saveSettings = (patch) => {
      try { localStorage.setItem(settingsKey, JSON.stringify({ ...getSettings(), ...patch })); }
      catch { /* private mode */ }
    };
    // iPhone and iPad have no install prompt, and Web Push only reaches the installed app there
    const iosBrowser = (/iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1))
      && !navigator.standalone && !matchMedia("(display-mode: standalone)").matches;
    const iosHint = () => notice(tr("To install the app, tap Share, then Add to Home Screen. On iPhone and iPad, alerts only work in the installed app."));
    if (iosBrowser) {
      installButton.hidden = false;
      if (!getSettings().iosHint) {
        saveSettings({ iosHint: true });
        iosHint();
      }
    }
    addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      installPrompt = event;
      installButton.hidden = false;
    });
    installButton.onclick = async () => {
      if (!installPrompt) return iosBrowser && iosHint();
      await installPrompt.prompt();
      installPrompt = null;
      installButton.hidden = true;
    };
    addEventListener("appinstalled", () => { installButton.hidden = true; });

    async function checkAlerts(initial = false) {
      if (polling || remote || !enabled || !navigator.onLine || Notification.permission !== "granted") return;
      polling = true;
      try {
        const response = await fetch("alerts.json", { cache: "no-store" });
        if (!response.ok) return;
        const data = await response.json();
        const active = !data.last_reception || Date.now() / 1000 - data.last_reception > data.stale_after
          ? [data.stale] : data.alerts;
        const settings = getSettings();
        lastStates = data.repeaters || {};
        const seen = new Set(settings.seen || []);
        const fresh = active.filter((alert) => !seen.has(alert.id));
        const reg = await registration;
        if (fresh.length && !initial && enabled) {
          await reg.showNotification((D.meta.region.brand || "BeMeshLink"), { body: fresh.map((a) => a[lang] || a.en).join("\n"),
            tag: "mesh", icon: "app-192.png", data: { lang, view: fresh[0].view } });
        }
        // watched repeaters get their own notification, which opens that repeater
        const states = data.repeaters || {};
        const watched = watchTransitions(settings.watch || [], settings.seenWatch || [], states, NODES);
        if (!initial && enabled) {
          for (const pk of watched.fresh) {
            const n = NODES.get(pk) || {};
            const entry = states[pk];
            const story = relayStory({ ...n, status: entry ? entry[0] : n.status, gap_h: entry?.[1] ?? n.gap_h });
            await reg.showNotification(n.name || pk.slice(0, 8), { body: story,
              tag: "mesh-" + pk.slice(0, 16), icon: "app-192.png", data: { lang, view: "node", node: pk } });
          }
          for (const pk of watched.back) {
            await reg.showNotification(nameOf(pk), { body: tr`${nameOf(pk)} is back up.`,
              tag: "mesh-" + pk.slice(0, 16), icon: "app-192.png", data: { lang, view: "node", node: pk } });
          }
        }
        if (enabled) saveSettings({ enabled: true, seen: active.map((a) => a.id), seenWatch: watched.seen });
      } catch {
        // A temporary disconnect is retried at the next poll.
      } finally {
        polling = false;
      }
    }

    async function changeSubscription(reg, subscription, remove) {
      const response = await fetch("api/v1/push/subscriptions", { method: remove ? "DELETE" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...subscription.toJSON(), lang, watch: getSettings().watch || [] }) });
      if (!response.ok) throw new Error("push-registration-failed");
      if (remove) await subscription.unsubscribe();
    }

    // watched repeaters follow the subscription: the server pushes their outages too
    async function syncWatch() {
      if (!remote || !enabled) return;
      try {
        const reg = await registration;
        const sub = await reg.pushManager?.getSubscription();
        if (sub) await changeSubscription(reg, sub, false);
      } catch {
        // the subscription is re-posted at the next load, which carries the watches
      }
    }

    registration.then(async (reg) => {
      if (!("Notification" in window)) return;
      const sub = await reg.pushManager?.getSubscription();
      remote = Boolean(sub);
      enabled = Notification.permission === "granted" && (remote || Boolean(getSettings().enabled));
      alertButton.hidden = watchedButton.hidden = false;
      alertButton.setAttribute("aria-pressed", enabled);
      if (remote) changeSubscription(reg, sub, false).catch(() => {});
      else if (enabled) checkAlerts();
      setInterval(checkAlerts, 60_000);
    }).catch(() => {});

    async function enableAlerts() {
      const reg = await registration;
      const existing = await reg.pushManager?.getSubscription();
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        feedback(tr("Allow notifications in your browser to enable mesh alerts."));
        return false;
      }
      if (reg.pushManager) {
        let subscription = existing;
        try {
          const reply = await fetch("api/v1/push", { cache: "no-store" });
          const config = reply.ok ? await reply.json() : {};
          if (config.public_key) {
            subscription ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: config.public_key });
            await changeSubscription(reg, subscription, false);
            remote = true;
          }
        } catch {
          if (subscription && !existing) await subscription.unsubscribe();
        }
      }
      enabled = true;
      saveSettings({ enabled: true });
      if (!remote) await checkAlerts(true);
      feedback(remote ? tr("Mesh alerts enabled, even when the app is closed.") :
        tr("Mesh alerts enabled while the dashboard is open."));
      alertButton.setAttribute("aria-pressed", enabled);
      return true;
    }
    async function disableAlerts() {
      const reg = await registration;
      const existing = await reg.pushManager?.getSubscription();
      if (existing) {
        try { await changeSubscription(reg, existing, true); }
        catch { await existing.unsubscribe(); }
      }
      enabled = remote = false;
      saveSettings({ enabled: false });
      feedback(tr("Mesh alerts disabled."));
      alertButton.setAttribute("aria-pressed", enabled);
    }
    alertButton.onclick = async () => {
      alertButton.disabled = true;
      try {
        if (enabled) await disableAlerts();
        else await enableAlerts();
      } catch {
        feedback(tr("Alerts are unavailable in this browser."));
      } finally {
        alertButton.disabled = false;
      }
    };
    // watching a repeater from its detail: one tap enables alerts if needed, then follows it
    const paintWatch = (button, on) => {
      if (!button) return;
      button.setAttribute("aria-pressed", String(on));
      button.textContent = on ? tr("Outage alerts on") : tr("Alert me if it goes down");
    };
    repeaterWatch = {
      isWatched: (pk) => (getSettings().watch || []).includes(pk),
      paint: paintWatch,
      async toggle(pk, button) {
        const settings = getSettings();
        const watch = settings.watch || [];
        if (watch.includes(pk)) {
          saveSettings({ watch: watch.filter((x) => x !== pk),
            seenWatch: (settings.seenWatch || []).filter((x) => x !== pk) });
          paintWatch(button, false);
          notice(tr`Outage alerts off for ${nameOf(pk)}.`);
          syncWatch();
          return;
        }
        try {
          if (!enabled && !(await enableAlerts())) {
            notice(tr("Allow notifications in your browser to enable mesh alerts."));
            return;
          }
        } catch {
          if (iosBrowser) iosHint();
          else notice(tr("Alerts are unavailable in this browser."));
          return;
        }
        saveSettings({ watch: [...(getSettings().watch || []), pk] });
        // a repeater that is already down counts as seen: only the next outage notifies
        if (!remote) await checkAlerts(true).catch(() => {});
        paintWatch(button, true);
        notice(tr`You will be notified if ${nameOf(pk)} goes down.`);
        syncWatch();
      },
    };
    // "My alerts": every watched repeater with its latest state, and a way to stop each watch
    function paintWatched() {
      const watch = getSettings().watch || [];
      $("#watched-empty").hidden = watch.length > 0;
      $("#watched-list").innerHTML = watch.map((pk) => {
        const state = lastStates[pk]?.[0] ?? NODES.get(pk)?.status;
        return `<li><a href="#node=${encodeURIComponent(pk)}">${esc(nameOf(pk))}</a>${state ? `<span>${pill(state)}</span>` : ""}
          <button class="btn" type="button" data-pk="${esc(pk)}" aria-label="${esc(tr`Stop alerts for ${nameOf(pk)}`)}">${esc(tr("Remove"))}</button></li>`;
      }).join("");
    }
    watchedButton.addEventListener("click", async () => {
      paintWatched();
      watchedDialog.showModal();
      try {
        const response = await fetch("alerts.json", { cache: "no-store" });
        if (response.ok) lastStates = (await response.json()).repeaters || {};
        if (watchedDialog.open) paintWatched();
      } catch { /* offline: the page's own states stay shown */ }
    });
    $("#watched-list").addEventListener("click", async (ev) => {
      if (ev.target.closest("a")) return watchedDialog.close();
      const button = ev.target.closest("button[data-pk]");
      if (!button) return;
      await repeaterWatch.toggle(button.dataset.pk, null);
      paintWatched();
      $("#watched-list button, #watched form > p button")?.focus();
    });
  }
