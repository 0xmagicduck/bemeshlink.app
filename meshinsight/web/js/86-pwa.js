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
  // Which watched repeaters are down right now, and which just went down. Pure (states
  // maps a public key to [status, gap_h]) so the bundled logic stays testable.
  function watchTransitions(watch, seen, states, nodes) {
    const down = [];
    for (const pk of watch) {
      const entry = states[pk];
      const status = entry ? entry[0] : (nodes.get(pk) || {}).status;
      if (status === "down" || status === "likely-down") down.push(pk);
    }
    const known = new Set(seen);
    return { down, fresh: down.filter((pk) => !known.has(pk)) };
  }
  // set by pwa() once alerts can work: the repeater drawer talks through it
  let repeaterWatch = null;
  function pwa() {
    if (!isSecureContext || !("serviceWorker" in navigator)) return;
    const alertButton = $("#alerts"), installButton = $("#install"), status = $("#alert-status");
    const lang = french ? "fr" : "en", settingsKey = "mi-alerts:" + new URL(".", location.href).pathname;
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
    addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      installPrompt = event;
      installButton.hidden = false;
    });
    installButton.onclick = async () => {
      if (!installPrompt) return;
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
        const seen = new Set(settings.seen || []);
        const fresh = active.filter((alert) => !seen.has(alert.id));
        const reg = await registration;
        if (fresh.length && !initial && enabled) {
          await reg.showNotification((D.meta.region.brand || "BeMeshLink"), { body: fresh.map((a) => a[lang]).join("\n"),
            tag: "mesh", icon: "app-192.png", data: { lang, view: fresh[0].view } });
        }
        // watched repeaters get their own notification, which opens that repeater
        const states = data.repeaters || {};
        const watched = watchTransitions(settings.watch || [], settings.seenWatch || [], states, NODES);
        if (watched.fresh.length && !initial && enabled) {
          for (const pk of watched.fresh) {
            const n = NODES.get(pk) || {};
            const entry = states[pk];
            const story = relayStory({ ...n, status: entry ? entry[0] : n.status, gap_h: entry?.[1] ?? n.gap_h });
            await reg.showNotification(n.name || pk.slice(0, 8), { body: story,
              tag: "mesh-" + pk.slice(0, 16), icon: "app-192.png", data: { lang, view: "node", node: pk } });
          }
        }
        if (enabled) saveSettings({ enabled: true, seen: active.map((a) => a.id), seenWatch: watched.down });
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
      alertButton.hidden = false;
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
          notice(tr("Alerts are unavailable in this browser."));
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
  }
