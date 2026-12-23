// The installable app and its alerts (old web/js/86-pwa.js): the service worker, the install prompt,
// mesh alerts (Web Push when the server offers it, else alerts.json polled while the page is open) and
// the repeaters a reader watches. Plain JS (no JSX, no TypeScript): tests/test_watch.py runs
// watchTransitions under Node. The page passes what it owns (tr, notice, the repeaters) to createPwa.

/**
 * Which watched repeaters are down right now, which just went down, which came back up, and which
 * outages stay seen (down, or uncertain since the outage notice). `states` maps a public key to
 * [status, gap_h] from alerts.json; `nodes` is the snapshot's Map of repeaters, used when the poll
 * does not know a key.
 */
export function watchTransitions(watch, seen, states, nodes) {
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

/**
 * Which mesh alerts to show now, and which ids stay seen (same rules as Push.publish in alerts.py): a
 * watched repeater has a notification of its own, and an outage already told stays seen until the
 * repeater is up again, even after it left the alerts.
 */
export function meshNotices(active, seen, watch, states) {
  const known = new Set(seen), ids = active.map((alert) => alert.id);
  const lasting = [...known].filter((id) => id.startsWith("down:") && !ids.includes(id) && states[id.slice(5)]?.[0] !== "up");
  return { fresh: active.filter((alert) => !known.has(alert.id) && !watch.includes(alert.pk)), seen: [...ids, ...lasting] };
}

/**
 * The app's alerts and install state. `app`: { tr, notice(text), nameOf(pk), nodes() (Map),
 * relayStory(node), brand, lang }. The returned handle is a small store: get() gives the current
 * state (a new object after each change), subscribe(fn) follows it.
 */
export function createPwa(app) {
  const { tr } = app;
  let state = { supported: false, alerts: false, enabled: false, install: false, busy: false, push: false,
    states: /** @type {Record<string, [string, number]>} */ ({}), watch: /** @type {string[]} */ ([]) };
  const listeners = new Set();
  const set = (patch) => { state = { ...state, ...patch }; for (const fn of listeners) fn(); };
  const settingsKey = "mi-alerts:" + new URL(".", location.href).pathname;
  const getSettings = () => {
    try { return JSON.parse(localStorage.getItem(settingsKey)) || {}; }
    catch { return {}; }
  };
  const saveSettings = (patch) => {
    try { localStorage.setItem(settingsKey, JSON.stringify({ ...getSettings(), ...patch })); }
    catch { /* private mode */ }
    if ("watch" in patch) set({ watch: getSettings().watch || [] });
  };
  const handle = {
    get: () => state,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    isWatched: (pk) => (getSettings().watch || []).includes(pk),
    // without a service worker (no HTTPS, old browser) nothing is offered: these stay no-ops
    install() {}, toggleAlerts() {}, toggleWatch: async (pk) => { void pk; }, loadStates: async () => {},
    pushSubscription: async () => /** @type {PushSubscriptionJSON | null} */ (null),
  };
  state.watch = getSettings().watch || [];
  if (!globalThis.isSecureContext || !("serviceWorker" in navigator)) return handle;

  const lang = app.lang;
  const registration = navigator.serviceWorker.register("sw.js");
  registration.catch(() => {});
  let installPrompt = null, enabled = false, remote = false, polling = false;
  const feedback = (text) => app.notice(text);
  // iPhone and iPad have no install prompt, and Web Push only reaches the installed app there
  const iosBrowser = (/iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1))
    && !navigator.standalone && !matchMedia("(display-mode: standalone)").matches;
  const iosHint = () => app.notice(tr("To install the app, tap Share, then Add to Home Screen. On iPhone and iPad, alerts only work in the installed app."));
  set({ supported: true });
  if (iosBrowser) {
    set({ install: true });
    if (!getSettings().iosHint) {
      saveSettings({ iosHint: true });
      iosHint();
    }
  }
  addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    installPrompt = event;
    set({ install: true });
  });
  addEventListener("appinstalled", () => set({ install: false }));
  handle.install = async () => {
    if (!installPrompt) return iosBrowser && iosHint();
    await installPrompt.prompt();
    installPrompt = null;
    set({ install: false });
  };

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
      const states = data.repeaters || {};
      set({ states });
      const { fresh, seen } = meshNotices(active, settings.seen || [], settings.watch || [], states);
      const reg = await registration;
      if (fresh.length && !initial && enabled) {
        await reg.showNotification(app.brand || "BeMeshLink", { body: [...fresh.slice(0, 3).map((a) => a[lang] || a.en),
          ...(fresh.length > 3 ? [tr`and ${fresh.length - 3} more`] : [])].join("\n"),
          tag: "mesh", icon: "app-192.png", data: { lang, view: fresh[0].view } });
      }
      // watched repeaters get their own notification, which opens that repeater
      const watched = watchTransitions(settings.watch || [], settings.seenWatch || [], states, app.nodes());
      if (!initial && enabled) {
        for (const pk of watched.fresh) {
          const n = app.nodes().get(pk) || {};
          const entry = states[pk];
          const story = app.relayStory({ ...n, status: entry ? entry[0] : n.status, gap_h: entry?.[1] ?? n.gap_h });
          await reg.showNotification(n.name || pk.slice(0, 8), { body: story,
            tag: "mesh-" + pk.slice(0, 16), icon: "app-192.png", data: { lang, view: "node", node: pk } });
        }
        for (const pk of watched.back) {
          await reg.showNotification(app.nameOf(pk), { body: tr`${app.nameOf(pk)} is back up.`,
            tag: "mesh-" + pk.slice(0, 16), icon: "app-192.png", data: { lang, view: "node", node: pk } });
        }
      }
      if (enabled) saveSettings({ enabled: true, seen, seenWatch: watched.seen });
    } catch {
      // A temporary disconnect is retried at the next poll.
    } finally {
      polling = false;
    }
  }

  async function changeSubscription(subscription, remove) {
    const response = await fetch("api/v1/push/subscriptions", { method: remove ? "DELETE" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...subscription.toJSON(), lang, watch: getSettings().watch || [] }) });
    if (!response.ok) throw new Error("push-registration-failed");
    if (remove && !getSettings().support) await subscription.unsubscribe();
  }

  // watched repeaters follow the subscription: the server pushes their outages too
  async function syncWatch() {
    if (!remote || !enabled) return;
    try {
      const reg = await registration;
      const sub = await reg.pushManager?.getSubscription();
      if (sub) await changeSubscription(sub, false);
    } catch {
      // the subscription is re-posted at the next load, which carries the watches
    }
  }

  registration.then(async (reg) => {
    if (!("Notification" in globalThis)) return;
    const sub = await reg.pushManager?.getSubscription();
    // the browser has one subscription for the whole site: one made for answers to a request (support) is not mesh alerts
    remote = Boolean(sub) && (Boolean(getSettings().enabled) || !getSettings().support);
    enabled = Notification.permission === "granted" && (remote || Boolean(getSettings().enabled));
    set({ alerts: true, enabled, push: Boolean(reg.pushManager) });
    if (remote) changeSubscription(sub, false).catch(() => {});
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
          await changeSubscription(subscription, false);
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
    set({ enabled });
    return true;
  }
  async function disableAlerts() {
    const reg = await registration;
    const existing = await reg.pushManager?.getSubscription();
    if (existing) {
      try { await changeSubscription(existing, true); }
      catch { await existing.unsubscribe(); }   // the server did not hear it: silence it here
    }
    enabled = remote = false;
    saveSettings({ enabled: false });
    feedback(tr("Mesh alerts disabled."));
    set({ enabled });
  }
  // for the answers to a request (views/support/Thread.tsx): the browser's subscription, without turning mesh alerts on
  handle.pushSubscription = async () => {
    try {
      const reg = await registration;
      if (!reg.pushManager || await Notification.requestPermission() !== "granted") return null;
      let sub = await reg.pushManager.getSubscription();
      if (!sub) {
        const reply = await fetch("api/v1/push", { cache: "no-store" });
        const config = reply.ok ? await reply.json() : {};
        if (!config.public_key) return null;
        sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: config.public_key });
      }
      saveSettings({ support: true, enabled });
      return sub.toJSON();
    } catch { return null; }
  };
  handle.toggleAlerts = async () => {
    set({ busy: true });
    try {
      if (enabled) await disableAlerts();
      else await enableAlerts();
    } catch {
      feedback(tr("Alerts are unavailable in this browser."));
    } finally {
      set({ busy: false });
    }
  };
  // watching a repeater from its sheet: one tap enables alerts if needed, then follows it
  handle.toggleWatch = async (pk) => {
    const settings = getSettings();
    const watch = settings.watch || [];
    if (watch.includes(pk)) {
      saveSettings({ watch: watch.filter((x) => x !== pk), seenWatch: (settings.seenWatch || []).filter((x) => x !== pk) });
      app.notice(tr`Outage alerts off for ${app.nameOf(pk)}.`);
      syncWatch();
      return;
    }
    try {
      if (!enabled && !(await enableAlerts())) {
        app.notice(tr("Allow notifications in your browser to enable mesh alerts."));
        return;
      }
    } catch {
      if (iosBrowser) iosHint();
      else app.notice(tr("Alerts are unavailable in this browser."));
      return;
    }
    saveSettings({ watch: [...(getSettings().watch || []), pk] });
    // a repeater that is already down counts as seen: only the next outage notifies
    if (!remote) await checkAlerts(true).catch(() => {});
    app.notice(app.isOut?.(pk) ? tr`You will be notified when ${app.nameOf(pk)} is back, then if it goes down again.` : tr`You will be notified if ${app.nameOf(pk)} goes down.`);
    syncWatch();
  };
  // "My alerts" shows each watched repeater's latest state: the poll's when it answers
  handle.loadStates = async () => {
    try {
      const response = await fetch("alerts.json", { cache: "no-store" });
      if (response.ok) set({ states: (await response.json()).repeaters || {} });
    } catch { /* offline: the page's own states stay shown */ }
  };
  return handle;
}
